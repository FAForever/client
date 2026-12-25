import logging
import math
import os
from typing import NamedTuple

from PyQt6.QtCore import QObject
from PyQt6.QtCore import QSize
from PyQt6.QtCore import Qt
from PyQt6.QtCore import QUrl
from PyQt6.QtCore import pyqtProperty
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QImage
from PyQt6.QtGui import QQuaternion
from PyQt6.QtGui import QVector3D
from PyQt6.QtGui import QWindow
from PyQt6.QtQml import QQmlError
from PyQt6.QtQuick import QQuickView
from PyQt6.QtQuick3D import QQuick3DGeometry
from PyQt6.QtQuick3D import QQuick3DTextureData
lazy import numpy as np

from src import config
from src import util
from src.fa.maps_.heightmap import Terrain
from src.fa.maps_.previewdialog import FROM_WATER_SETTING

logger = logging.getLogger(__name__)

QML_FILE = os.path.join(util.COMMON_DIR, "fa", "map_viewer_3d.qml")
MAX_GRID_SIZE = 257
AXES_SETTING = "mapPreview/axes3d"
HEIGHT_SCALE_SETTING = "mapPreview/heightScale3d"
GRID_STEP_SETTING = "mapPreview/gridStep3d"
LATTICE_COLUMNS = 12
GRID_STEPS = (5, 10, 20, 25, 50, 100, 200)
MAX_LATTICE_COLUMNS = 24
MAX_AXIS_LABELS = 12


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
        image = image.convertToFormat(QImage.Format.Format_RGBA8888)
        self.setSize(QSize(image.width(), image.height()))
        self.setFormat(QQuick3DTextureData.Format.RGBA8)
        self.setHasTransparency(False)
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


def lattice_columns(terrain: Terrain, height_step: float, height_scale: float) -> float:
    return (max(terrain.heights.shape) - 1) / (height_step * height_scale)


def step_allowed(terrain: Terrain, height_step: float, height_scale: float) -> bool:
    return lattice_columns(terrain, height_step, height_scale) <= MAX_LATTICE_COLUMNS + 1e-9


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
    low, high = float(heights.min()), float(heights.max())
    if terrain.water_elevation is not None:
        low, high = min(low, terrain.water_elevation), max(high, terrain.water_elevation)
    if height_step is None:
        height_step = tick_step(max(width, length) / height_scale, LATTICE_COLUMNS)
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
    latticeChanged = pyqtSignal()

    def __init__(
        self,
        terrain: Terrain,
        show_axes: bool,
        height_scale: float,
        grid_step: float,
        from_water: bool = False,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._terrain = terrain
        self._show_axes = show_axes
        self._from_water = from_water and terrain.water_elevation is not None
        self._height_scale = height_scale
        self._grid_step = grid_step if grid_step in GRID_STEPS else 0
        self._fit_grid_step()
        self._geometry = LinesGeometry()
        self._lattice = self._build_lattice()

    def _fit_grid_step(self) -> None:
        if self._grid_step and not step_allowed(self._terrain, self._grid_step, self._height_scale):
            allowed = (
                step for step in GRID_STEPS
                if step > self._grid_step
                and step_allowed(self._terrain, step, self._height_scale)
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
        if value != self._grid_step and (
            value == 0 or step_allowed(self._terrain, value, self._height_scale)
        ):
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
                    "enabled": step_allowed(self._terrain, step, self._height_scale),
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
    ) -> None:
        super().__init__()
        self.setTransientParent(transient_parent)
        self.setFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowTitleHint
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
            config.Settings.get(HEIGHT_SCALE_SETTING, 2.0, type=float),
            config.Settings.get(GRID_STEP_SETTING, 0, type=float),
            config.Settings.get(FROM_WATER_SETTING, False, type=bool),
            # destroyed with the window, after the scene that binds to it
            self,
        )
        self.setInitialProperties({
            "terrainGeometry": self._geometry,
            "options": self.options,
            "terrainTexture": self._texture,
            "mapWidth": float(cols - 1),
            "mapHeight": float(rows - 1),
            "hasWater": terrain.water_elevation is not None,
            "waterElevation": terrain.water_elevation or 0.0,
            "lightRotation": light_rotation(terrain.sun_direction),
        })
        self.engine().warnings.connect(self.log_warnings)
        self.setSource(QUrl.fromLocalFile(QML_FILE))
        self.log_warnings(self.errors())
        self.closing.connect(self.save_settings)

    def log_warnings(self, warnings: list[QQmlError]) -> None:
        for warning in warnings:
            logger.warning("Map viewer QML: %s", warning.toString())

    def save_settings(self) -> None:
        config.Settings.set(AXES_SETTING, self.options.showAxes)
        config.Settings.set(HEIGHT_SCALE_SETTING, self.options.heightScale)
        config.Settings.set(GRID_STEP_SETTING, self.options.gridStep)
        config.Settings.set(FROM_WATER_SETTING, self.options.fromWater)

    def loaded(self) -> bool:
        return self.status() == QQuickView.Status.Ready
