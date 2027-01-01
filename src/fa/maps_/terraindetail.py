import logging
import os
import time
from collections.abc import Callable
from concurrent.futures import Future
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from typing import NamedTuple

from PyQt6.QtCore import QByteArray
from PyQt6.QtCore import QObject
from PyQt6.QtCore import QSize
from PyQt6.QtCore import QTimer
from PyQt6.QtCore import pyqtProperty
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtGui import QImage
from PyQt6.QtGui import QVector2D
from PyQt6.QtGui import QVector3D
from PyQt6.QtQuick3D import QQuick3DGeometry
from PyQt6.QtQuick3D import QQuick3DTextureData
lazy import numpy as np

from src.fa.maps_.gamefiles import FA_ARCHIVES
from src.fa.maps_.gamefiles import GameFiles
from src.fa.maps_.gamefiles import game_archives
from src.fa.maps_.heightmap import Terrain
from src.fa.maps_.memory import RELEASE_DELAY
from src.fa.maps_.memory import release_freed_memory
from src.fa.maps_.preview import load_map_data
from src.fa.maps_.scmap import STRATA
from src.fa.maps_.scmap import Surface
from src.fa.maps_.scmap import read_surface
from src.fa.maps_.surfacebake import DecalBake
from src.fa.maps_.surfacebake import Detail
from src.fa.maps_.surfacebake import SurfaceLayers
from src.fa.maps_.surfacebake import TextureCache
from src.fa.maps_.surfacebake import bake_decals
from src.fa.maps_.surfacebake import bake_layers
from src.fa.maps_.surfacebake import bake_relief
from src.fa.maps_.surfacebake import bake_surface
from src.fa.maps_.surfacebake import sky_amount
from src.fa.maps_.terrainmesh import DECAL_VERTEX_FLOATS
from src.fa.maps_.terrainmesh import DecalGeometry
from src.fa.maps_.terrainmesh import MeshBytes
from src.fa.maps_.terrainmesh import TerrainGeometry
from src.fa.maps_.terrainmesh import mesh_bytes
from src.fa.maps_.terrainmesh import qbytes
from src.fa.maps_.terrainmesh import terrain_mesh

logger = logging.getLogger(__name__)

TEXTURE_SIZES = (1024, 2048, 4096)
DEFAULT_TEXTURE_SIZE = 2048
POLL_INTERVAL = 50
DETAIL_NAMES = {
    Detail.PREVIEW: "Preview image",
    Detail.RELIEF: "Relief",
    Detail.TEXTURES: "Textures",
    Detail.DECALS: "Textures and decals",
    Detail.GPU: "Full detail (GPU)",
}

bake_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="map-texture")


def array_image(array: np.ndarray) -> QImage:
    rows, cols = array.shape[:2]
    return QImage(array.data, cols, rows, cols * 4, QImage.Format.Format_RGBA8888).copy()


def image_array(image: QImage) -> np.ndarray:
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    data = image.constBits().asstring(image.sizeInBytes())
    return np.frombuffer(data, np.uint8).reshape(image.height(), image.width(), 4).copy()


class TextureBytes(NamedTuple):
    width: int
    height: int
    data: QByteArray
    transparent: bool
    format: QQuick3DTextureData.Format = QQuick3DTextureData.Format.RGBA8


def texture_bytes(array: np.ndarray) -> TextureBytes:
    rows, cols = array.shape[:2]
    array = array.astype(np.uint8, copy=False)
    return TextureBytes(cols, rows, qbytes(array), bool((array[..., 3] < 255).any()))


def normal_bytes(normals: np.ndarray) -> tuple[TextureBytes, TextureBytes]:
    rows, cols = normals.shape[1:]
    r8 = QQuick3DTextureData.Format.R8
    x, z = (TextureBytes(cols, rows, qbytes(plane), False, r8) for plane in normals)
    return x, z


def float_bytes(array: np.ndarray) -> TextureBytes:
    rows, cols = array.shape[:2]
    return TextureBytes(cols, rows, qbytes(array), False, QQuick3DTextureData.Format.RGBA32F)


class ArrayTexture(QQuick3DTextureData):
    def set(self, texture: TextureBytes) -> None:
        self.setFormat(texture.format)
        self.setSize(QSize(texture.width, texture.height))
        self.setHasTransparency(texture.transparent)
        self.setTextureData(texture.data)


class GpuBase(NamedTuple):
    strata: list[TextureBytes]
    masks: list[TextureBytes]
    mesh: MeshBytes
    normals: tuple[TextureBytes, TextureBytes]
    ramp: TextureBytes | None
    scales: list[float]
    sky: tuple[float, float, float]
    surface: Surface
    map_size: tuple[float, float]


def gpu_base(layers: SurfaceLayers) -> GpuBase:
    empty = np.zeros((1, 1, 4), np.uint8)
    ramp = None
    if layers.ramp is not None:
        ramp = texture_bytes(np.clip(layers.ramp[None] + 0.5, 0, 255))
    return GpuBase(
        [texture_bytes(empty if texture is None else texture) for texture in layers.strata],
        [texture_bytes(mask) for mask in layers.masks],
        mesh_bytes(layers.mesh.vertices, layers.mesh.indices),
        normal_bytes(layers.normals),
        ramp,
        list(layers.scales),
        layers.sky,
        layers.surface,
        layers.map_size,
    )


class GpuDecals(NamedTuple):
    normals: tuple[TextureBytes, TextureBytes]
    atlas: TextureBytes | None
    values: TextureBytes | None
    mesh: MeshBytes | None


def gpu_decals(bake: DecalBake) -> GpuDecals:
    if (decals := bake.decals) is None:
        return GpuDecals(normal_bytes(bake.normals), None, None, None)
    return GpuDecals(
        normal_bytes(bake.normals),
        texture_bytes(decals.atlas),
        float_bytes(decals.values),
        mesh_bytes(decals.vertices, decals.indices),
    )


class _BaseValues(NamedTuple):
    scales: list[float]
    sky: tuple[float, float, float]
    surface: Surface
    map_size: tuple[float, float]
    has_ramp: bool


def _empty_texture() -> TextureBytes:
    return texture_bytes(np.zeros((1, 1, 4), np.uint8))


def _empty_values() -> TextureBytes:
    return float_bytes(np.zeros((1, 1, 4), np.float32))


def _empty_base() -> GpuBase:
    empty = np.zeros((1, 1, 4), np.uint8)
    black, white = (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)
    surface = Surface("", 1.0, (0, 1, 0), black, white, black, [], [], (empty, empty))
    mesh = terrain_mesh(np.zeros((2, 2), np.float32), 2, lit=False)
    normals = np.full((2, 1, 1), 128, np.uint8)
    return gpu_base(
        SurfaceLayers(
            [None] * 10, [1.0] * 10, (empty, empty), mesh, normals, None, (0, 0, 0), surface,
            (1, 1),
        ),
    )


class GpuLayers(QObject):
    """
    Textures and values of the terrain material blending strata on the GPU. The same
    objects stay for the view's life, only their contents change: a new one might get a
    deleted one's address and be taken by Qt Quick 3D for it, as seen on Windows.
    """

    changed = pyqtSignal()
    decalsChanged = pyqtSignal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._strata = [ArrayTexture() for _ in range(STRATA)]
        self._masks = [ArrayTexture(), ArrayTexture()]
        empty = _empty_base()
        self._geometry = TerrainGeometry(empty.mesh, lit=False)
        self._normals = ArrayTexture(), ArrayTexture()
        self._ramp = ArrayTexture()
        self._decal_atlas = ArrayTexture()
        self._decal_values = ArrayTexture()
        self._decal_geometry = DecalGeometry()
        self._has_decals = False
        self.set_base(empty)

    def set_base(self, base: GpuBase | None) -> None:
        """Shows base, without decals until they are added, or nothing for None."""
        base = base or _empty_base()
        self._values = _BaseValues(
            base.scales, base.sky, base.surface, base.map_size, base.ramp is not None,
        )
        for texture, data in zip(self._strata, base.strata):
            texture.set(data)
        for texture, data in zip(self._masks, base.masks):
            texture.set(data)
        self._geometry.set_mesh(base.mesh)
        self._set_normals(base.normals)
        empty = _empty_texture()
        self._ramp.set(base.ramp or empty)
        self._decal_atlas.set(empty)
        self._decal_values.set(_empty_values())
        self._decal_geometry.set_mesh(
            mesh_bytes(np.zeros((0, DECAL_VERTEX_FLOATS), np.float32), np.zeros(0, np.uint32)),
        )
        self._has_decals = False
        self.changed.emit()
        self.decalsChanged.emit()

    def _set_normals(self, normals: tuple[TextureBytes, TextureBytes]) -> None:
        for texture, data in zip(self._normals, normals):
            texture.set(data)

    def add_decals(self, decals: GpuDecals) -> None:
        self._set_normals(decals.normals)
        if decals.atlas is not None and decals.values is not None and decals.mesh is not None:
            self._decal_atlas.set(decals.atlas)
            self._decal_values.set(decals.values)
            self._decal_geometry.set_mesh(decals.mesh)
            self._has_decals = True
            self.decalsChanged.emit()

    @pyqtProperty(list, constant=True)
    def strata(self) -> list[QQuick3DTextureData]:
        return self._strata

    @pyqtProperty(list, notify=changed)
    def scales(self) -> list[float]:
        return list(self._values.scales)

    @pyqtProperty(list, constant=True)
    def masks(self) -> list[QQuick3DTextureData]:
        return self._masks

    @pyqtProperty(QQuick3DGeometry, constant=True)
    def geometry(self) -> QQuick3DGeometry:
        return self._geometry

    @pyqtProperty(bool, notify=decalsChanged)
    def hasDecals(self) -> bool:
        return self._has_decals

    @pyqtProperty(QQuick3DGeometry, constant=True)
    def decalGeometry(self) -> QQuick3DGeometry:
        return self._decal_geometry

    @pyqtProperty(QQuick3DTextureData, constant=True)
    def decalAtlas(self) -> QQuick3DTextureData:
        return self._decal_atlas

    @pyqtProperty(QQuick3DTextureData, constant=True)
    def decalValues(self) -> QQuick3DTextureData:
        return self._decal_values

    @pyqtProperty(QQuick3DTextureData, constant=True)
    def normalX(self) -> QQuick3DTextureData:
        return self._normals[0]

    @pyqtProperty(QQuick3DTextureData, constant=True)
    def normalZ(self) -> QQuick3DTextureData:
        return self._normals[1]

    @pyqtProperty(QQuick3DTextureData, constant=True)
    def ramp(self) -> QQuick3DTextureData:
        return self._ramp

    @pyqtProperty(QVector2D, notify=changed)
    def mapSize(self) -> QVector2D:
        return QVector2D(*self._values.map_size)

    @pyqtProperty(bool, notify=changed)
    def hasWater(self) -> bool:
        return self._values.has_ramp

    @pyqtProperty(QVector2D, notify=changed)
    def waterLevels(self) -> QVector2D:
        water = self._values.surface.water
        return QVector2D(water.elevation, water.abyss_elevation) if water else QVector2D()

    @pyqtProperty(QVector3D, notify=changed)
    def surfaceColor(self) -> QVector3D:
        water = self._values.surface.water
        return QVector3D(*water.surface_color) if water is not None else QVector3D()

    @pyqtProperty(QVector2D, notify=changed)
    def colorLerp(self) -> QVector2D:
        water = self._values.surface.water
        return QVector2D(*water.color_lerp) if water is not None else QVector2D()

    @pyqtProperty(QVector3D, notify=changed)
    def skyColor(self) -> QVector3D:
        return QVector3D(*self._values.sky) / 255

    @pyqtProperty(float, notify=changed)
    def skyAmount(self) -> float:
        water = self._values.surface.water
        return sky_amount(water) if water is not None else 0.0

    @pyqtProperty(float, notify=changed)
    def lightingMultiplier(self) -> float:
        return self._values.surface.lighting_multiplier

    @pyqtProperty(QVector3D, notify=changed)
    def sunDirection(self) -> QVector3D:
        return QVector3D(*self._values.surface.sun_direction).normalized()

    @pyqtProperty(QVector3D, notify=changed)
    def sunColor(self) -> QVector3D:
        return QVector3D(*self._values.surface.sun_color)

    @pyqtProperty(QVector3D, notify=changed)
    def sunAmbience(self) -> QVector3D:
        return QVector3D(*self._values.surface.sun_ambience)

    @pyqtProperty(QVector3D, notify=changed)
    def shadowColor(self) -> QVector3D:
        return QVector3D(*self._values.surface.shadow_color)


class TerrainSource:
    """What the 3D view bakes its detailed terrain textures from."""

    def __init__(self, scmap: str, terrain: Terrain) -> None:
        self._scmap = scmap
        self._terrain = terrain
        self._archives = game_archives()
        try:
            self.preview = load_map_data(os.path.dirname(scmap)).image
        except Exception as e:
            logger.warning("Could not read map preview of %s: %s", scmap, e)
            self.preview = QImage()
        if self.preview.isNull():
            self.preview = QImage(1, 1, QImage.Format.Format_RGBA8888)
            self.preview.fill(QColor("gray"))
        self._plain = image_array(self.preview)
        self._surface: Surface | None = None
        self._textures: TextureCache = {}

    def surface(self) -> Surface:
        if self._surface is None:
            self._surface = read_surface(self._scmap)
        return self._surface

    @property
    def textures_available(self) -> bool:
        return any(archive.lower().endswith(FA_ARCHIVES) for archive in self._archives)

    def files(self) -> GameFiles:
        return GameFiles(os.path.dirname(self._scmap), self._archives)

    def bake(
        self,
        detail: Detail,
        size: int,
        cancelled: Callable[[], bool],
    ) -> np.ndarray | GpuBase | None:
        if detail == Detail.RELIEF:
            terrain = self._terrain
            return bake_relief(terrain.heights, terrain.sun_direction, self._plain, size)
        files = self.files()
        try:
            surface = self.surface()
            if detail == Detail.GPU:
                layers = bake_layers(
                    self._terrain.heights, surface, files, size, self._plain, cancelled,
                    self._textures,
                )
                return None if layers is None else gpu_base(layers)
            return bake_surface(
                self._terrain.heights, surface, files, size, detail == Detail.DECALS, self._plain,
                cancelled, self._textures,
            )
        finally:
            files.close()

    def bake_decals(self, size: int, cancelled: Callable[[], bool]) -> GpuDecals | None:
        files = self.files()
        try:
            surface = self.surface()
            decals = bake_decals(
                self._terrain.heights, surface, files, size, cancelled, self._textures,
            )
            return None if decals is None else gpu_decals(decals)
        finally:
            files.close()


def _describe(result: np.ndarray | GpuBase | GpuDecals) -> str:
    if isinstance(result, np.ndarray):
        mean = result[..., :3].reshape(-1, 3).mean(axis=0).round().tolist()
        return f"{result.shape[1]}x{result.shape[0]} image, average colour {mean}"
    normals = f"normals {result.normals[0].width}x{result.normals[0].height}"
    if isinstance(result, GpuDecals):
        if result.atlas is None or result.mesh is None:
            return f"{normals}, no colour decals"
        vertices = result.mesh.vertices.size() // (DECAL_VERTEX_FLOATS * 4)
        atlas = f"{result.atlas.width}x{result.atlas.height}"
        return f"{normals}, colour decals: {vertices} vertices, {atlas} atlas"
    vertices = result.mesh.vertices.size() // (3 * 4)
    strata = [f"{texture.width}x{texture.height}" for texture in result.strata]
    return (
        f"mesh of {vertices} vertices from {result.mesh.low} to {result.mesh.high}, {normals}, "
        f"strata {strata}"
    )


class DetailOptions(QObject):
    detailChanged = pyqtSignal()
    textureSizeChanged = pyqtSignal()
    bakingChanged = pyqtSignal()
    shownChanged = pyqtSignal()

    def __init__(
        self,
        source: TerrainSource,
        show: Callable[[QImage], None],
        detail: int,
        texture_size: int,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._source = source
        self._show = show
        self._shown = Detail.PREVIEW
        self._detail = Detail(detail) if detail in Detail else Detail.PREVIEW
        if not self._available(self._detail):
            self._detail = Detail.RELIEF
        self._texture_size = texture_size if texture_size in TEXTURE_SIZES else DEFAULT_TEXTURE_SIZE
        self._generation = 0
        self._future: Future | None = None
        self._apply: Callable[[Any], None] = self._apply_bake
        self._started = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_INTERVAL)
        self._timer.timeout.connect(self._check)
        self._layers = GpuLayers(self)
        if self._detail != Detail.PREVIEW:
            self._bake()

    def _available(self, detail: Detail) -> bool:
        return detail < Detail.TEXTURES or self._source.textures_available

    def _bake(self) -> None:
        self._generation += 1
        if self._detail == Detail.PREVIEW:
            self._finish()
            self._display(Detail.PREVIEW, self._source.preview)
            return
        detail, size = self._detail, self._texture_size
        self._submit(lambda cancelled: self._source.bake(detail, size, cancelled), self._apply_bake)

    def _submit(
        self,
        work: Callable[[Callable[[], bool]], Any],
        apply: Callable[[Any], None],
    ) -> None:
        generation = self._generation
        if self._future is not None:
            self._future.cancel()
        self._future = bake_executor.submit(work, lambda: generation != self._generation)
        self._apply = apply
        self._started = time.perf_counter()
        self._timer.start()
        self.bakingChanged.emit()

    def _finish(self) -> None:
        if self._future is not None:
            self._future.cancel()
        self._future = None
        self._timer.stop()
        self.bakingChanged.emit()

    def _check(self) -> None:
        if self._future is None or not self._future.done():
            return
        future, apply = self._future, self._apply
        self._finish()
        try:
            result = future.result()
        except Exception as e:
            logger.warning(
                "Could not make the %s map texture: %s", DETAIL_NAMES[self._detail], e,
                exc_info=True,
            )
            if apply == self._apply_bake:
                self._detail = self._shown
                self.detailChanged.emit()
            return
        if result is not None:
            part = "" if apply == self._apply_bake else " decals"
            logger.info(
                "Map %s%s at %d px made in %.1f s", DETAIL_NAMES[self._detail], part,
                self._texture_size, time.perf_counter() - self._started,
            )
            logger.debug("Map texture made: %s", _describe(result))
            apply(result)
            QTimer.singleShot(RELEASE_DELAY, release_freed_memory)

    def _apply_bake(self, result: np.ndarray | GpuBase) -> None:
        if not isinstance(result, GpuBase):
            self._display(self._detail, array_image(result))
            return
        self._display(self._detail, base=result)
        size = self._texture_size
        self._submit(
            lambda cancelled: self._source.bake_decals(size, cancelled), self._layers.add_decals,
        )

    def _display(
        self,
        detail: Detail,
        image: QImage | None = None,
        base: GpuBase | None = None,
    ) -> None:
        if image is not None:
            self._show(image)
        elif detail == Detail.GPU and Detail.PREVIEW < self._shown < Detail.GPU:
            self._show(self._source.preview)
        if base is not None or self._shown == Detail.GPU:
            self._layers.set_base(base)
        self._shown = detail
        self.shownChanged.emit()

    def cancel(self) -> None:
        self._generation += 1
        self._finish()

    @pyqtProperty(list, constant=True)
    def details(self) -> list[dict[str, int | str | bool]]:
        return [
            {"text": name, "value": int(detail), "enabled": self._available(detail)}
            for detail, name in DETAIL_NAMES.items()
        ]

    @pyqtProperty(int, notify=detailChanged)
    def detail(self) -> int:
        return int(self._detail)

    @detail.setter
    def detail(self, value: int) -> None:
        if value != self._detail and value in Detail and self._available(Detail(value)):
            self._detail = Detail(value)
            self.detailChanged.emit()
            self._bake()

    @pyqtProperty(list, constant=True)
    def textureSizes(self) -> list[int]:
        return list(TEXTURE_SIZES)

    @pyqtProperty(int, notify=textureSizeChanged)
    def textureSize(self) -> int:
        return self._texture_size

    @textureSize.setter
    def textureSize(self, value: int) -> None:
        if value != self._texture_size and value in TEXTURE_SIZES:
            self._texture_size = value
            self.textureSizeChanged.emit()
            if self._detail != Detail.PREVIEW:
                self._bake()

    @pyqtProperty(bool, notify=bakingChanged)
    def baking(self) -> bool:
        return self._future is not None

    @pyqtProperty(bool, notify=shownChanged)
    def gpuShown(self) -> bool:
        return self._shown == Detail.GPU

    @pyqtProperty(QObject, constant=True)
    def gpuLayers(self) -> GpuLayers:
        return self._layers

    @pyqtProperty(bool, notify=shownChanged)
    def gameLighting(self) -> bool:
        """Whether the shown texture already has the game's lighting."""
        return self._shown >= Detail.TEXTURES
