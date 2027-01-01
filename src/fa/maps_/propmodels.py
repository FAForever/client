import logging
import os
import posixpath
import re
import struct
import tempfile
from collections.abc import Callable
from concurrent.futures import Future
from typing import Any
from typing import NamedTuple

from PyQt6.QtCore import QObject
from PyQt6.QtCore import QTimer
from PyQt6.QtCore import QUrl
from PyQt6.QtCore import QVariant
from PyQt6.QtCore import pyqtProperty
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtCore import pyqtSlot
from PyQt6.QtGui import QVector3D
lazy import numpy as np

from src.fa.maps_.dds import decode_dds
from src.fa.maps_.gamefiles import GameFiles
from src.fa.maps_.memory import RELEASE_DELAY
from src.fa.maps_.memory import release_freed_memory
from src.fa.maps_.props import MapProp
from src.fa.maps_.props import prop_kind
from src.fa.maps_.props import prop_name
from src.fa.maps_.scmap import Surface
from src.fa.maps_.terraindetail import POLL_INTERVAL
from src.fa.maps_.terraindetail import ArrayTexture
from src.fa.maps_.terraindetail import TerrainSource
from src.fa.maps_.terraindetail import bake_executor
from src.fa.maps_.terraindetail import texture_bytes
from src.fa.maps_.terrainmesh import PropGeometry
from src.fa.maps_.terrainmesh import mesh_bytes

logger = logging.getLogger(__name__)

PROP_TEXTURE_SIZE = 512
DEFAULT_CUT_OFF = 1000.0
SCM_HEADER_SIZE = 48
SOLID = -1.0
CUT = 0x80 / 255
CARD = 0x23 / 255
CLUTTER = 0x70 / 255
BLENDED = ("vertexnormal", "tmeshnonormals")
ALPHA_REFS = {
    "normalmappedalpha": CUT,
    "tmeshalpha": CUT,
    "normalmappedalphanoshadow": CUT,
    "undulatingnormalmappedalpha": CUT,
    "bloatingnormalmappedalpha": CUT,
    "vertexnormal": CARD,
    "tmeshnonormals": CARD,
    "clutter": CLUTTER,
    "underwaterclutter": CLUTTER,
    "undulatingclutter": CLUTTER,
    "underwaterundulatingclutter": CLUTTER,
    **dict.fromkeys(
        (
            "normalmappedglow", "tmeshglow", "normalmappedterrain", "tmeshterrain", "unit",
            "simple", "team", "aeon", "aeonczar", "insect", "seraphim",
        ),
        SOLID,
    ),
}
LUA_TOKEN = re.compile(
    r"""
    (?P<space>\s+|--\[\[.*?\]\]|--[^\n]*|\#[^\n]*)
    |(?P<string>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')
    |(?P<number>-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)
    |(?P<name>[A-Za-z_]\w*)
    |(?P<symbol>[{}\[\]=,;])
    """,
    re.VERBOSE | re.DOTALL,
)
LUA_ESCAPES = {"n": "\n", "t": "\t"}

type LuaTable = dict[str | int, Any]


def _lua_tokens(text: str) -> list[tuple[str, str]]:
    tokens = []
    at = 0
    while at < len(text):
        if (match := LUA_TOKEN.match(text, at)) is None:
            raise ValueError(f"Unexpected {text[at]!r} at {at}")
        if match.lastgroup != "space":
            tokens.append((match.lastgroup, match.group()))
        at = match.end()
    tokens.append(("end", ""))
    return tokens


def _lua_value(tokens: list[tuple[str, str]], at: int) -> tuple[Any, int]:
    kind, text = tokens[at]
    if text == "{" and kind == "symbol":
        return _lua_table(tokens, at)
    if kind == "string":
        return re.sub(r"\\(.)", lambda m: LUA_ESCAPES.get(m[1], m[1]), text[1:-1]), at + 1
    if kind == "number":
        return float(text), at + 1
    if kind == "name":
        if text in ("true", "false", "nil"):
            return {"true": True, "false": False, "nil": None}[text], at + 1
        if tokens[at + 1] == ("symbol", "{") or tokens[at + 1][0] == "string":
            return _lua_value(tokens, at + 1)
        return text, at + 1
    raise ValueError(f"Unexpected {text!r}")


def _lua_table(tokens: list[tuple[str, str]], at: int) -> tuple[LuaTable, int]:
    table: LuaTable = {}
    position = 1
    at += 1
    while tokens[at] != ("symbol", "}"):
        kind, text = tokens[at]
        if kind == "name" and tokens[at + 1] == ("symbol", "="):
            table[text], at = _lua_value(tokens, at + 2)
        elif tokens[at] == ("symbol", "["):
            key, at = _lua_value(tokens, at + 1)
            if tokens[at] != ("symbol", "]") or tokens[at + 1] != ("symbol", "="):
                raise ValueError("Bad table key")
            if isinstance(key, float) and key.is_integer():
                key = int(key)
            table[key], at = _lua_value(tokens, at + 2)
        else:
            table[position], at = _lua_value(tokens, at)
            position += 1
        if tokens[at] in (("symbol", ","), ("symbol", ";")):
            at += 1
        elif tokens[at] != ("symbol", "}"):
            raise ValueError(f"Unexpected {tokens[at][1]!r}")
    return table, at + 1


def parse_lua_table(text: str) -> LuaTable:
    tokens = _lua_tokens(text)
    start = tokens.index(("symbol", "{"))
    return _lua_table(tokens, start)[0]


def _resolve(name: str, base: str) -> str:
    name = name.replace("\\", "/")
    if not name.startswith("/"):
        name = f"{posixpath.dirname(base)}/{name}"
    return posixpath.normpath(name)


def _number(value: Any, default: float) -> float:
    return value if isinstance(value, float) else default


class LodFiles(NamedTuple):
    mesh: str
    albedo: str
    shader: str
    cut_off: float


def _read_blueprint(files: GameFiles, path: str) -> LuaTable | None:
    if (data := files.read(path)) is None:
        logger.debug("Prop blueprint %s not found", path)
        return None
    try:
        return parse_lua_table(data.decode(errors="replace"))
    except ValueError as e:
        logger.warning("Could not read prop blueprint %s: %s", path, e)
        return None


def prop_lods(files: GameFiles, path: str) -> tuple[float, list[LodFiles]]:
    if (blueprint := _read_blueprint(files, path)) is None:
        return 1.0, []
    display = blueprint.get("Display")
    display = display if isinstance(display, dict) else {}
    scale = _number(display.get("UniformScale"), 1.0)
    mesh = display.get("Mesh")
    lods = mesh.get("LODs") if isinstance(mesh, dict) else None
    base = path
    if lods is None and isinstance(mesh_path := display.get("MeshBlueprint"), str):
        base = _resolve(mesh_path, path)
        lods = (_read_blueprint(files, base) or {}).get("LODs")
    if not isinstance(lods, dict):
        return scale, []
    family = base[:base.rfind("_")]

    def file(lod: LuaTable, field: str, ending: str) -> str:
        name = lod.get(field)
        return _resolve(name, base) if isinstance(name, str) and name else family + ending

    entries = [lods[key] for key in sorted(k for k in lods if isinstance(k, int))]
    return scale, [
        LodFiles(
            file(lod, "MeshName", f"_lod{index}.scm"),
            file(lod, "AlbedoName", "_albedo.dds"),
            str(lod.get("ShaderName", "")),
            _number(lod.get("LODCutoff"), DEFAULT_CUT_OFF),
        )
        for index, lod in enumerate(entry for entry in entries if isinstance(entry, dict))
    ]


def read_scm(data: bytes) -> tuple[np.ndarray, np.ndarray] | None:
    if len(data) < SCM_HEADER_SIZE or data[:4] != b"MODL":
        return None
    vertex_at, = struct.unpack_from("<I", data, 16)
    vertex_count, index_at, index_count = struct.unpack_from("<III", data, 24)
    vertex = np.dtype([
        ("position", "<f4", 3), ("normal", "<f4", 3), ("tangent", "<f4", 3),
        ("binormal", "<f4", 3), ("uv", "<f4", 2), ("uv1", "<f4", 2), ("bones", "u1", 4),
    ])
    if (
        not vertex_count or not index_count or index_count % 3
        or vertex_at + vertex_count * vertex.itemsize > len(data)
        or index_at + index_count * 2 > len(data)
    ):
        return None
    vertices = np.frombuffer(data, vertex, vertex_count, vertex_at)
    indices = np.frombuffer(data, "<u2", index_count, index_at)
    if indices.max() >= vertex_count:
        return None
    return (
        np.hstack((vertices["position"], vertices["normal"], vertices["uv"])),
        indices.astype(np.uint32),
    )


def euler_angles(rotations: np.ndarray) -> np.ndarray:
    pitch = np.arcsin(np.clip(-rotations[:, 1, 2], -1, 1))
    upright = np.abs(rotations[:, 1, 2]) < 1 - 1e-6
    yaw = np.where(
        upright,
        np.arctan2(rotations[:, 0, 2], rotations[:, 2, 2]),
        np.arctan2(-rotations[:, 2, 0], rotations[:, 0, 0]),
    )
    roll = np.where(upright, np.arctan2(rotations[:, 1, 0], rotations[:, 1, 1]), 0)
    return np.degrees(np.column_stack((pitch, yaw, roll)))


class PropLod(NamedTuple):
    vertices: np.ndarray
    indices: np.ndarray
    albedo: str
    alpha_ref: float
    blend: bool
    cut_off: float


class PropKind(NamedTuple):
    blueprint: str
    lods: list[PropLod]
    positions: np.ndarray
    rotations: np.ndarray
    scales: np.ndarray
    low: np.ndarray
    high: np.ndarray


class PropModels(NamedTuple):
    kinds: list[PropKind]
    textures: dict[str, np.ndarray]


def _instances(props: list[MapProp], scale: float) -> tuple[np.ndarray, ...]:
    positions = np.array([(prop.x, prop.y, prop.z) for prop in props], np.float32)
    rotations = np.array([prop.axes for prop in props], np.float32).transpose(0, 2, 1)
    lengths = np.linalg.norm(rotations, axis=1)
    rotations /= np.maximum(lengths, 1e-9)[:, None, :]
    scales = np.array([prop.scale for prop in props], np.float32) * lengths * scale
    mirrored = np.linalg.det(rotations) < 0
    rotations[mirrored, :, 0] *= -1
    scales[mirrored, 0] *= -1
    return positions, rotations, scales


def load_prop_models(
    props: list[MapProp],
    files: GameFiles,
    cancelled: Callable[[], bool] = lambda: False,
) -> PropModels | None:
    by_blueprint: dict[str, list[MapProp]] = {}
    for prop in props:
        by_blueprint.setdefault(prop.blueprint.lower(), []).append(prop)
    kinds, textures = [], {}
    for blueprint, members in by_blueprint.items():
        if cancelled():
            return None
        scale, lod_files = prop_lods(files, blueprint)
        lods = []
        for lod in lod_files:
            alpha_ref = ALPHA_REFS.get(lod.shader.lower())
            if alpha_ref is None or (data := files.read(lod.mesh)) is None:
                continue
            if (mesh := read_scm(data)) is None:
                logger.warning("Could not read prop mesh %s", lod.mesh)
                continue
            if lod.albedo not in textures:
                textures[lod.albedo] = _albedo(files, lod.albedo)
            blend = lod.shader.lower() in BLENDED
            lods.append(PropLod(*mesh, lod.albedo, alpha_ref, blend, lod.cut_off))
        if not lods:
            logger.debug("No model for prop %s", blueprint)
            continue
        points = np.concatenate([lod.vertices[:, :3] for lod in lods])
        kinds.append(
            PropKind(
                blueprint, lods, *_instances(members, scale), points.min(axis=0),
                points.max(axis=0),
            ),
        )
    return PropModels(kinds, textures)


def _albedo(files: GameFiles, path: str) -> np.ndarray:
    if (data := files.read(path)) is not None:
        try:
            return decode_dds(data, (PROP_TEXTURE_SIZE, PROP_TEXTURE_SIZE))
        except ValueError as e:
            logger.warning("Could not decode prop texture %s: %s", path, e)
    return np.full((1, 1, 4), 128, np.uint8)


def _write_instances(path: str, kind: PropKind) -> None:
    lines = ['<?xml version="1.0" encoding="UTF-8" ?>', "<InstanceTable>"]
    for position, angles, scale in zip(
        kind.positions.tolist(), euler_angles(kind.rotations).tolist(), kind.scales.tolist(),
    ):
        lines.append(
            '<Instance position="{:.3f} {:.3f} {:.3f}" eulerRotation="{:.3f} {:.3f} {:.3f}" '
            'scale="{:.5f} {:.5f} {:.5f}"/>'.format(*position, *angles, *scale),
        )
    lines.append("</InstanceTable>")
    with open(path, "w", encoding="utf-8") as file:
        file.write("\n".join(lines))


class PropModelLayer(QObject):
    readyChanged = pyqtSignal()

    def __init__(
        self, props: list[MapProp], source: TerrainSource, parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._models: list[dict[str, Any]] = []
        self._objects: list[QObject] = []
        self._surface: Surface | None = None
        self._picking: _Picking | None = None
        self._props = props
        self.without_models = props
        self._folder = tempfile.TemporaryDirectory(prefix="faf-props-")
        self.destroyed.connect(self._folder.cleanup)
        self._cancelled = False
        self._future: Future | None = bake_executor.submit(self._load, props, source)
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_INTERVAL)
        self._timer.timeout.connect(self._check)
        self._timer.start()

    def _load(
        self, props: list[MapProp], source: TerrainSource,
    ) -> tuple[PropModels | None, Surface]:
        files = source.files()
        try:
            return load_prop_models(props, files, lambda: self._cancelled), source.surface()
        finally:
            files.close()

    def cancel(self) -> None:
        self._cancelled = True
        if self._future is not None and self._future.cancel():
            self._future = None
            self._timer.stop()

    def _check(self) -> None:
        if self._future is None or not self._future.done():
            return
        self._timer.stop()
        future, self._future = self._future, None
        try:
            models, surface = future.result()
        except Exception as e:
            logger.warning("Could not load prop models: %s", e, exc_info=True)
            return
        if models is not None and models.kinds:
            self._show(models, surface)
        QTimer.singleShot(RELEASE_DELAY, release_freed_memory)

    def _show(self, models: PropModels, surface: Surface) -> None:
        self._surface = surface
        textures = {}
        for path, pixels in models.textures.items():
            textures[path] = ArrayTexture()
            textures[path].set(texture_bytes(pixels))
        self._objects += textures.values()
        for number, kind in enumerate(models.kinds):
            table = os.path.join(self._folder.name, f"{number}.xml")
            _write_instances(table, kind)
            nearest = 0.0
            for index, lod in enumerate(kind.lods):
                geometry = PropGeometry(mesh_bytes(lod.vertices, lod.indices))
                self._objects.append(geometry)
                last = index == len(kind.lods) - 1
                self._models.append({
                    "geometry": geometry,
                    "albedo": textures[lod.albedo],
                    "instances": QUrl.fromLocalFile(table),
                    "nearest": nearest,
                    "farthest": 1e9 if last else lod.cut_off,
                    "alphaRef": lod.alpha_ref,
                    "blend": lod.blend,
                })
                nearest = lod.cut_off
        self._picking = _Picking(models.kinds)
        modelled = {kind.blueprint for kind in models.kinds}
        self.without_models = [p for p in self._props if p.blueprint.lower() not in modelled]
        self.readyChanged.emit()

    @pyqtProperty(bool, notify=readyChanged)
    def ready(self) -> bool:
        return bool(self._models)

    @pyqtProperty(list, notify=readyChanged)
    def models(self) -> list[dict[str, Any]]:
        return self._models

    @pyqtProperty(float, notify=readyChanged)
    def lightingMultiplier(self) -> float:
        return self._surface.lighting_multiplier if self._surface else 1.0

    @pyqtProperty(QVector3D, notify=readyChanged)
    def sunDirection(self) -> QVector3D:
        if self._surface is None:
            return QVector3D()
        return QVector3D(*self._surface.sun_direction).normalized()

    @pyqtProperty(QVector3D, notify=readyChanged)
    def sunColor(self) -> QVector3D:
        return QVector3D(*self._surface.sun_color) if self._surface else QVector3D()

    @pyqtProperty(QVector3D, notify=readyChanged)
    def sunAmbience(self) -> QVector3D:
        return QVector3D(*self._surface.sun_ambience) if self._surface else QVector3D()

    @pyqtProperty(QVector3D, notify=readyChanged)
    def shadowColor(self) -> QVector3D:
        return QVector3D(*self._surface.shadow_color) if self._surface else QVector3D()

    @pyqtSlot(QVector3D, QVector3D, float, result=QVariant)
    def propAt(
        self, origin: QVector3D, through: QVector3D, height_scale: float,
    ) -> dict[str, float | str] | None:
        if self._picking is None:
            return None
        start = np.array((origin.x(), origin.y(), origin.z()))
        end = np.array((through.x(), through.y(), through.z()))
        return self._picking.hit(start, end - start, height_scale)


class _Picking:
    def __init__(self, kinds: list[PropKind]) -> None:
        self._centers = np.concatenate([kind.positions for kind in kinds]).astype(np.float64)
        rotations = np.concatenate([kind.rotations for kind in kinds]).astype(np.float64)
        scales = np.concatenate([kind.scales for kind in kinds]).astype(np.float64)
        self._inverse = rotations.transpose(0, 2, 1) / scales[:, :, None]
        counts = [len(kind.positions) for kind in kinds]
        self._low = np.repeat([kind.low for kind in kinds], counts, axis=0)
        self._high = np.repeat([kind.high for kind in kinds], counts, axis=0)
        self._blueprints = [kind.blueprint for kind in kinds for _ in kind.positions]

    def hit(
        self, start: np.ndarray, direction: np.ndarray, height_scale: float,
    ) -> dict[str, float | str] | None:
        centers = self._centers * (1, height_scale, 1)
        local_start = np.einsum("nij,nj->ni", self._inverse, start - centers)
        local_direction = np.einsum("nij,j->ni", self._inverse, direction)
        parallel = local_direction == 0
        inside = (local_start >= self._low) & (local_start <= self._high)
        with np.errstate(divide="ignore", invalid="ignore"):
            first = (self._low - local_start) / local_direction
            last = (self._high - local_start) / local_direction
        first = np.where(parallel, np.where(inside, -np.inf, np.inf), first)
        last = np.where(parallel, np.inf, last)
        near = np.minimum(first, last).max(axis=1)
        far = np.maximum(first, last).min(axis=1)
        hits = (near <= far) & (far >= 0)
        if not hits.any():
            return None
        distances = np.where(hits, np.maximum(near, 0), np.inf)
        nearest = int(distances.argmin())
        blueprint = self._blueprints[nearest]
        x, _, z = self._centers[nearest]
        return {
            "distance": float(distances[nearest] * np.linalg.norm(direction)),
            "x": float(x),
            "z": float(z),
            "text": f"{prop_kind(blueprint)}: {prop_name(blueprint)}",
        }
