import json
import logging
import math
import os
from functools import lru_cache
from typing import NamedTuple

from PyQt6.QtCore import QObject
from PyQt6.QtCore import QPointF
from PyQt6.QtCore import QSize
from PyQt6.QtCore import Qt
from PyQt6.QtCore import QUrl
from PyQt6.QtCore import pyqtProperty
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtCore import pyqtSlot
from PyQt6.QtGui import QColor
from PyQt6.QtGui import QImage
from PyQt6.QtGui import QPainter
from PyQt6.QtGui import QPixmap
from PyQt6.QtGui import QQuaternion
from PyQt6.QtGui import QVector3D
from PyQt6.QtGui import QWindow
from PyQt6.QtQml import QQmlError
from PyQt6.QtQuick import QQuickImageProvider
from PyQt6.QtQuick import QQuickView
from PyQt6.QtQuick3D import QQuick3DGeometry
from PyQt6.QtQuick3D import QQuick3DTextureData
lazy import numpy as np

from src import config
from src import util
from src.fa.maps_.heightmap import Terrain
from src.fa.maps_.previewdialog import FROM_WATER_SETTING
from src.fa.maps_.props import MapProp
from src.fa.maps_.terraindetail import DEFAULT_TEXTURE_SIZE
from src.fa.maps_.terraindetail import DetailOptions
from src.fa.maps_.terraindetail import TerrainSource
from src.fa.maps_.wrecks import Wreck
from src.replays.replaydetails.pixmaps import units_pixmaps

logger = logging.getLogger(__name__)

QML_FILE = os.path.join(util.COMMON_DIR, "fa", "map_viewer_3d.qml")
MAX_GRID_SIZE = 257
AXES_SETTING = "mapPreview/axes3d"
HEIGHT_SCALE_SETTING = "mapPreview/heightScale3d"
GRID_STEP_SETTING = "mapPreview/gridStep3d"
PROPS_SETTING = "mapPreview/props3d"
WRECKS_SETTING = "mapPreview/wrecks3d"
DETAIL_SETTING = "mapPreview/detail3d"
TEXTURE_SIZE_SETTING = "mapPreview/textureSize3d"
PROP_COLORS = {"rock": (0.36, 0.80, 0.36), "tree": (0.90, 0.78, 0.29), "other": (0.62, 0.62, 0.62)}
PROP_FACE_SHADES = (1.0, 0.8, 0.65, 0.85)
LATTICE_COLUMNS = 12
GRID_STEPS = (5, 10, 20, 25, 50, 100, 200)
MAX_LATTICE_COLUMNS = 24
MAX_LATTICE_LEVELS = 256
MAX_AXIS_LABELS = 12
RESOURCE_ICON_SIZE = 20
ARMY_ICON_SIZE = 24
# the part of the spawn icon painted in its army's color
ARMY_ICON_GRAY = QColor(115, 115, 115)


class TerrainGeometry(QQuick3DGeometry):
    def __init__(self, heights: np.ndarray) -> None:
        super().__init__()
        cells = max(heights.shape) - 1
        step = 1 << max(0, math.ceil(math.log2(cells / (MAX_GRID_SIZE - 1))))
        heights = heights[::step, ::step]
        rows, cols = heights.shape
        z, x = np.mgrid[0:rows, 0:cols].astype(np.float32)
        dz, dx = np.gradient(heights, step)
        normals = np.dstack((-dx, np.ones_like(heights), -dz))
        normals /= np.linalg.norm(normals, axis=2, keepdims=True)
        vertices = np.dstack((
            x * step, heights, z * step,
            normals,
            x / (cols - 1), z / (rows - 1),
        )).astype(np.float32)

        index = np.arange(rows * cols, dtype=np.uint32).reshape(rows, cols)
        top_left, top_right = index[:-1, :-1], index[:-1, 1:]
        bottom_left, bottom_right = index[1:, :-1], index[1:, 1:]
        triangles = np.stack(
            (top_left, bottom_left, top_right, top_right, bottom_left, bottom_right),
            axis=-1,
        )

        attribute = QQuick3DGeometry.Attribute
        f32 = attribute.ComponentType.F32Type
        self.setPrimitiveType(QQuick3DGeometry.PrimitiveType.Triangles)
        self.setStride(vertices.shape[2] * 4)
        self.addAttribute(attribute.Semantic.PositionSemantic, 0, f32)
        self.addAttribute(attribute.Semantic.NormalSemantic, 12, f32)
        self.addAttribute(attribute.Semantic.TexCoord0Semantic, 24, f32)
        self.addAttribute(attribute.Semantic.IndexSemantic, 0, attribute.ComponentType.U32Type)
        self.setVertexData(vertices.tobytes())
        self.setIndexData(triangles.tobytes())
        self.setBounds(
            QVector3D(0, float(heights.min()), 0),
            QVector3D((cols - 1) * step, float(heights.max()), (rows - 1) * step),
        )


class ImageTexture(QQuick3DTextureData):
    def __init__(self, image: QImage) -> None:
        super().__init__()
        self.setFormat(QQuick3DTextureData.Format.RGBA8)
        self.setHasTransparency(False)
        self.set_image(image)

    def set_image(self, image: QImage) -> None:
        image = image.convertToFormat(QImage.Format.Format_RGBA8888)
        self.setSize(QSize(image.width(), image.height()))
        self.setTextureData(image.constBits().asstring(image.sizeInBytes()))


class LinesGeometry(QQuick3DGeometry):
    def __init__(self) -> None:
        super().__init__()
        attribute = QQuick3DGeometry.Attribute
        self.setPrimitiveType(QQuick3DGeometry.PrimitiveType.Lines)
        self.setStride(12)
        self.addAttribute(attribute.Semantic.PositionSemantic, 0, attribute.ComponentType.F32Type)

    def set_segments(self, segments: np.ndarray) -> None:
        vertices = segments.astype(np.float32).reshape(-1, 3)
        self.setVertexData(vertices.tobytes())
        self.setBounds(QVector3D(*vertices.min(axis=0)), QVector3D(*vertices.max(axis=0)))
        self.update()


class ColoredTrianglesGeometry(QQuick3DGeometry):
    def __init__(self, vertices: np.ndarray, colors: np.ndarray) -> None:
        super().__init__()
        positions = vertices.astype(np.float32).reshape(-1, 3)
        data = np.hstack((positions, colors.astype(np.float32).reshape(-1, 4)))
        attribute = QQuick3DGeometry.Attribute
        f32 = attribute.ComponentType.F32Type
        self.setPrimitiveType(QQuick3DGeometry.PrimitiveType.Triangles)
        self.setStride(data.shape[1] * 4)
        self.addAttribute(attribute.Semantic.PositionSemantic, 0, f32)
        self.addAttribute(attribute.Semantic.ColorSemantic, 12, f32)
        self.setVertexData(data.tobytes())
        self.setBounds(QVector3D(*positions.min(axis=0)), QVector3D(*positions.max(axis=0)))


def prop_kind(blueprint: str) -> str:
    folder, name = blueprint.lower().split("/")[-2:]
    if "/trees/" in blueprint.lower() or folder == "logs":
        return "tree"
    if "rock" in folder or "rock" in name:
        return "rock"
    return "other"


def prop_name(blueprint: str) -> str:
    return os.path.basename(blueprint).lower().removesuffix(".bp").removesuffix("_prop")


class PropMarkers(QObject):
    """A small pyramid on the terrain for every prop of the map."""

    def __init__(
        self, props: list[MapProp], heights: np.ndarray, parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._props = props
        self._radius = (max(heights.shape) - 1) / 400
        xs = np.array([prop.x for prop in props], np.float32)
        zs = np.array([prop.z for prop in props], np.float32)
        rows, cols = heights.shape
        ys = heights[
            np.clip(np.rint(zs), 0, rows - 1).astype(int),
            np.clip(np.rint(xs), 0, cols - 1).astype(int),
        ]
        self._positions = np.column_stack((xs, zs))

        s = self._radius
        apex = np.column_stack((xs, ys + 2.5 * s, zs))
        offsets = ((-s, -s), (s, -s), (s, s), (-s, s))
        corners = [np.column_stack((xs + dx, ys, zs + dz)) for dx, dz in offsets]
        faces = [np.stack((apex, corners[i], corners[(i + 1) % 4]), axis=1) for i in range(4)]
        vertices = np.stack(faces, axis=1)
        base = np.array([PROP_COLORS[prop_kind(prop.blueprint)] for prop in props], np.float32)
        base **= 2.2
        shaded = base[:, None, :] * np.array(PROP_FACE_SHADES, np.float32)[None, :, None]
        colors = np.concatenate((shaded, np.ones((*shaded.shape[:2], 1), np.float32)), axis=2)
        colors = np.repeat(colors[:, :, None, :], 3, axis=2)
        self._geometry = ColoredTrianglesGeometry(vertices, colors)

    @pyqtProperty(QQuick3DGeometry, constant=True)
    def geometry(self) -> QQuick3DGeometry:
        return self._geometry

    @pyqtSlot(float, float, result=str)
    def nameAt(self, x: float, z: float) -> str:
        distances = ((self._positions - (x, z)) ** 2).sum(axis=1)
        nearest = int(distances.argmin())
        if distances[nearest] > (2 * self._radius) ** 2:
            return ""
        blueprint = self._props[nearest].blueprint
        return f"{prop_kind(blueprint)}: {prop_name(blueprint)}"


@lru_cache(1)
def unit_names() -> dict[str, str]:
    with open(os.path.join(util.COMMON_DIR, "unitdb", "unitdb.json")) as file:
        return json.load(file)


class UnitIconProvider(QQuickImageProvider):
    def __init__(self) -> None:
        super().__init__(QQuickImageProvider.ImageType.Pixmap)

    def requestPixmap(self, id: str | None, requestedSize: QSize) -> tuple[QPixmap, QSize]:
        pixmap = units_pixmaps().get(id or "", QPixmap())
        return pixmap, pixmap.size()


class MapIconProvider(QQuickImageProvider):
    """Resource and spawn icons, "army/rrggbb" being a spawn in that color."""

    def __init__(self) -> None:
        super().__init__(QQuickImageProvider.ImageType.Pixmap)

    def requestPixmap(self, id: str | None, requestedSize: QSize) -> tuple[QPixmap, QSize]:
        kind, _, color = (id or "").partition("/")
        pixmap = util.THEME.pixmap(f"vaults/map_icons/{kind}.png")
        if color:
            pixmap = QPixmap(pixmap)
            mask = pixmap.createMaskFromColor(ARMY_ICON_GRAY, Qt.MaskMode.MaskOutColor)
            painter = QPainter(pixmap)
            painter.setPen(QColor(f"#{color}"))
            painter.drawPixmap(0, 0, QPixmap(mask))
            painter.end()
        return pixmap, pixmap.size()


def height_at(heights: np.ndarray, x: float, z: float) -> float:
    rows, cols = heights.shape
    return float(heights[min(max(round(z), 0), rows - 1), min(max(round(x), 0), cols - 1)])


def map_markers(
        positions: dict[str, dict[str, QPointF]],
        armies: dict[str, dict] | None,
        heights: np.ndarray,
) -> list[dict[str, float | str]]:
    """Resource markers, then spawns, those of armies in the game only if armies are given."""
    markers = []

    def add(point: QPointF, icon: str, size: int, text: str, label: str = "") -> None:
        x, z = point.x(), point.y()
        markers.append({
            "x": x, "y": height_at(heights, x, z), "z": z, "icon": f"image://mapicons/{icon}",
            "size": size, "text": f"x {x:.0f}   z {z:.0f}   {text}", "label": label,
        })

    for kind, name in (("hydro", "hydrocarbon"), ("mass", "mass")):
        for point in positions.get(kind, {}).values():
            add(point, kind, RESOURCE_ICON_SIZE, name)
    for army_name, point in positions.get("army", {}).items():
        if armies is None:
            add(point, "army", ARMY_ICON_SIZE, army_name)
        elif (army := armies.get(army_name.upper())) is not None:
            player = str(army.get("PlayerName", ""))
            color = str(army.get("hexcolor", "#ffffff")).lstrip("#")
            add(point, f"army/{color}", ARMY_ICON_SIZE, f"{army_name}: {player}", player)
    return markers


def wreck_markers(wrecks: list[Wreck], heights: np.ndarray) -> list[dict[str, float | str | bool]]:
    markers = []
    for wreck in wrecks:
        height = height_at(heights, wreck.x, wreck.z)
        name = unit_names().get(wreck.blueprint, wreck.blueprint)
        text = f"x {wreck.x:.0f}   z {wreck.z:.0f}   wreck: {name}"
        if wreck.optional:
            text += "   (only with some lobby options)"
        icon = f"image://units/{wreck.blueprint}" if wreck.blueprint in units_pixmaps() else ""
        markers.append({
            "x": wreck.x, "y": height, "z": wreck.z,
            "icon": icon, "text": text, "optional": wreck.optional,
        })
    return markers


def tick_step(span: float, count: int) -> float:
    raw = span / count
    magnitude = 10 ** math.floor(math.log10(raw))
    return next(m * magnitude for m in (1, 2, 2.5, 5, 10) if m * magnitude >= raw)


def ticks(low: float, high: float, step: float) -> list[float]:
    first, last = math.ceil(low / step - 1e-9), math.floor(high / step + 1e-9)
    return [i * step for i in range(first, last + 1)]


class Lattice(NamedTuple):
    segments: np.ndarray
    labels: list[dict[str, float | str]]
    bottom: float
    top: float


def height_range(terrain: Terrain) -> tuple[float, float]:
    low, high = float(terrain.heights.min()), float(terrain.heights.max())
    if terrain.water_elevation is not None:
        low, high = min(low, terrain.water_elevation), max(high, terrain.water_elevation)
    return low, high


def every_nth(values: list[float], count: int) -> list[float]:
    return values[::math.ceil(len(values) / count)]


def lattice(
    terrain: Terrain,
    height_scale: float,
    height_step: float | None = None,
    origin: float = 0,
) -> Lattice:
    # levels are counted from `origin`, which always lies on one of them
    heights = terrain.heights
    width, length = heights.shape[1] - 1, heights.shape[0] - 1
    low, high = height_range(terrain)
    if height_step is None:
        height_step = tick_step(max(width, length) / height_scale, LATTICE_COLUMNS)
    if high - low > height_step * MAX_LATTICE_LEVELS:
        height_step = tick_step(high - low, MAX_LATTICE_LEVELS)
    distance_step = height_step * height_scale
    relative_bottom = math.floor((low - origin) / height_step) * height_step
    relative_top = max(
        math.ceil((high - origin) / height_step) * height_step,
        relative_bottom + height_step,
    )
    bottom, top = origin + relative_bottom, origin + relative_top

    xs, zs = ticks(0, width, distance_step), ticks(0, length, distance_step)
    levels = [origin + y for y in ticks(relative_bottom, relative_top, height_step)]
    edge_xs, edge_zs = sorted({*xs, width}), sorted({*zs, length})
    segments = []
    for y in levels:
        segments += [((x, y, 0), (x, y, length)) for x in edge_xs]
        segments += [((0, y, z), (width, y, z)) for z in edge_zs]
    for x in edge_xs:
        segments += [((x, bottom, z), (x, top, z)) for z in edge_zs]

    pad = max(width, length) * 0.04
    labels = [
        *({"x": x, "y": bottom, "z": length + pad, "text": f"{x:g}"}
          for x in every_nth(xs, MAX_AXIS_LABELS)),
        *({"x": width + pad, "y": bottom, "z": z, "text": f"{z:g}"}
          for z in every_nth(zs, MAX_AXIS_LABELS)),
        *({"x": -pad, "y": y, "z": length, "text": f"{y - origin:g}"}
          for y in every_nth(levels, MAX_AXIS_LABELS)),
    ]
    return Lattice(np.array(segments), labels, bottom, top)


class ViewerOptions(QObject):
    showAxesChanged = pyqtSignal()
    heightScaleChanged = pyqtSignal()
    gridStepChanged = pyqtSignal()
    fromWaterChanged = pyqtSignal()
    showPropsChanged = pyqtSignal()
    showWrecksChanged = pyqtSignal()
    latticeChanged = pyqtSignal()

    def __init__(
        self,
        terrain: Terrain,
        show_axes: bool,
        height_scale: float,
        grid_step: float,
        from_water: bool = False,
        show_props: bool = True,
        show_wrecks: bool = True,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._terrain = terrain
        self._show_axes = show_axes
        self._show_props = show_props
        self._show_wrecks = show_wrecks
        self._from_water = from_water and terrain.water_elevation is not None
        self._height_scale = height_scale
        low, high = height_range(terrain)
        self._height_span = high - low
        self._grid_step = grid_step if grid_step in GRID_STEPS else 0
        self._fit_grid_step()
        self._geometry = LinesGeometry()
        self._lattice = self._build_lattice()

    def _step_allowed(self, step: float) -> bool:
        columns = (max(self._terrain.heights.shape) - 1) / (step * self._height_scale)
        return (
            columns <= MAX_LATTICE_COLUMNS + 1e-9
            and self._height_span <= step * MAX_LATTICE_LEVELS
        )

    def _fit_grid_step(self) -> None:
        if self._grid_step and not self._step_allowed(self._grid_step):
            allowed = (
                step for step in GRID_STEPS
                if step > self._grid_step and self._step_allowed(step)
            )
            self._grid_step = next(allowed, 0)

    def _build_lattice(self) -> Lattice:
        result = lattice(
            self._terrain, self._height_scale, self._grid_step or None, self.heightOrigin,
        )
        self._geometry.set_segments(result.segments)
        return result

    def _rebuild(self) -> None:
        self._lattice = self._build_lattice()
        self.latticeChanged.emit()

    @pyqtProperty(bool, notify=showAxesChanged)
    def showAxes(self) -> bool:
        return self._show_axes

    @showAxes.setter
    def showAxes(self, value: bool) -> None:
        if value != self._show_axes:
            self._show_axes = value
            self.showAxesChanged.emit()

    @pyqtProperty(float, notify=heightScaleChanged)
    def heightScale(self) -> float:
        return self._height_scale

    @heightScale.setter
    def heightScale(self, value: float) -> None:
        if value != self._height_scale:
            self._height_scale = value
            grid_step = self._grid_step
            self._fit_grid_step()
            self._rebuild()
            self.heightScaleChanged.emit()
            if grid_step != self._grid_step:
                self.gridStepChanged.emit()

    @pyqtProperty(bool, notify=showPropsChanged)
    def showProps(self) -> bool:
        return self._show_props

    @showProps.setter
    def showProps(self, value: bool) -> None:
        if value != self._show_props:
            self._show_props = value
            self.showPropsChanged.emit()

    @pyqtProperty(bool, notify=showWrecksChanged)
    def showWrecks(self) -> bool:
        return self._show_wrecks

    @showWrecks.setter
    def showWrecks(self, value: bool) -> None:
        if value != self._show_wrecks:
            self._show_wrecks = value
            self.showWrecksChanged.emit()

    @pyqtProperty(bool, notify=fromWaterChanged)
    def fromWater(self) -> bool:
        return self._from_water

    @fromWater.setter
    def fromWater(self, value: bool) -> None:
        if value != self._from_water and self._terrain.water_elevation is not None:
            self._from_water = value
            self._rebuild()
            self.fromWaterChanged.emit()

    @pyqtProperty(float, notify=fromWaterChanged)
    def heightOrigin(self) -> float:
        return self._terrain.water_elevation if self._from_water else 0.0

    @pyqtProperty(float, notify=gridStepChanged)
    def gridStep(self) -> float:
        return self._grid_step

    @gridStep.setter
    def gridStep(self, value: float) -> None:
        if value != self._grid_step and (value == 0 or self._step_allowed(value)):
            self._grid_step = value
            self._rebuild()
            self.gridStepChanged.emit()

    @pyqtProperty(list, notify=heightScaleChanged)
    def gridSteps(self) -> list[dict[str, float | str | bool]]:
        return [
            {"text": "Auto", "value": 0, "enabled": True},
            *(
                {
                    "text": f"{step:g}",
                    "value": step,
                    "enabled": self._step_allowed(step),
                }
                for step in GRID_STEPS
            ),
        ]

    @pyqtProperty(QQuick3DGeometry, constant=True)
    def latticeGeometry(self) -> QQuick3DGeometry:
        return self._geometry

    @pyqtProperty(list, notify=latticeChanged)
    def latticeLabels(self) -> list[dict[str, float | str]]:
        return self._lattice.labels

    @pyqtProperty(float, notify=latticeChanged)
    def latticeBottom(self) -> float:
        return self._lattice.bottom

    @pyqtProperty(float, notify=latticeChanged)
    def latticeTop(self) -> float:
        return self._lattice.top


def light_rotation(sun_direction: tuple[float, float, float]) -> QQuaternion:
    return QQuaternion.rotationTo(QVector3D(0, 0, -1), -QVector3D(*sun_direction).normalized())


class MapViewer3D(QQuickView):
    def __init__(
            self,
            terrain: Terrain,
            texture: QImage,
            transient_parent: QWindow | None = None,
            props: list[MapProp] | None = None,
            wrecks: list[Wreck] | None = None,
            source: TerrainSource | None = None,
            markers: list[dict[str, float | str]] | None = None,
    ) -> None:
        super().__init__()
        if transient_parent is not None:
            self.setTransientParent(transient_parent)
            self.setFlags(
                Qt.WindowType.Dialog
                | Qt.WindowType.WindowTitleHint
                | Qt.WindowType.WindowCloseButtonHint,
            )
        else:
            self.setFlags(
                Qt.WindowType.Window
                | Qt.WindowType.WindowTitleHint
                | Qt.WindowType.WindowMinMaxButtonsHint
                | Qt.WindowType.WindowCloseButtonHint,
            )
        self.setTitle("Map Preview 3D")
        self.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
        self.resize(1200, 900)

        rows, cols = terrain.heights.shape
        self._geometry = TerrainGeometry(terrain.heights)
        self._texture = ImageTexture(texture)
        self.options = ViewerOptions(
            terrain,
            config.Settings.get(AXES_SETTING, True, type=bool),
            config.Settings.get(HEIGHT_SCALE_SETTING, 1.0, type=float),
            config.Settings.get(GRID_STEP_SETTING, 0, type=float),
            config.Settings.get(FROM_WATER_SETTING, False, type=bool),
            config.Settings.get(PROPS_SETTING, True, type=bool),
            config.Settings.get(WRECKS_SETTING, True, type=bool),
            self,
        )
        self.props = PropMarkers(props, terrain.heights, self) if props else None
        self.detail = None
        if source is not None:
            self.detail = DetailOptions(
                source,
                self._texture.set_image,
                config.Settings.get(DETAIL_SETTING, 0, type=int),
                config.Settings.get(TEXTURE_SIZE_SETTING, DEFAULT_TEXTURE_SIZE, type=int),
                self,
            )
        initial_properties = {
            "terrainGeometry": self._geometry,
            "options": self.options,
            "wrecks": wreck_markers(wrecks or [], terrain.heights),
            "markers": markers or [],
            "terrainTexture": self._texture,
            "mapWidth": float(cols - 1),
            "mapHeight": float(rows - 1),
            "hasWater": terrain.water_elevation is not None,
            "waterElevation": terrain.water_elevation or 0.0,
            "lightRotation": light_rotation(terrain.sun_direction),
        }
        if self.props is not None:
            initial_properties["props"] = self.props
        if self.detail is not None:
            initial_properties["detail"] = self.detail
        self.setInitialProperties(initial_properties)
        self._icon_provider = UnitIconProvider()
        self.engine().addImageProvider("units", self._icon_provider)
        self._map_icon_provider = MapIconProvider()
        self.engine().addImageProvider("mapicons", self._map_icon_provider)
        self.engine().warnings.connect(self.log_warnings)
        self.setSource(QUrl.fromLocalFile(QML_FILE))
        self.log_warnings(self.errors())
        self.closing.connect(self.save_settings)
        if self.detail is not None:
            self.closing.connect(self.detail.cancel)

    def log_warnings(self, warnings: list[QQmlError]) -> None:
        for warning in warnings:
            logger.warning("Map viewer QML: %s", warning.toString())

    def save_settings(self) -> None:
        config.Settings.set(AXES_SETTING, self.options.showAxes)
        config.Settings.set(HEIGHT_SCALE_SETTING, self.options.heightScale)
        config.Settings.set(GRID_STEP_SETTING, self.options.gridStep)
        config.Settings.set(FROM_WATER_SETTING, self.options.fromWater)
        config.Settings.set(PROPS_SETTING, self.options.showProps)
        config.Settings.set(WRECKS_SETTING, self.options.showWrecks)
        if self.detail is not None:
            config.Settings.set(DETAIL_SETTING, self.detail.detail)
            config.Settings.set(TEXTURE_SIZE_SETTING, self.detail.textureSize)

    def loaded(self) -> bool:
        return self.status() == QQuickView.Status.Ready
