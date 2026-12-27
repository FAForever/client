import logging
import os
from collections.abc import Callable
from concurrent.futures import Future
from concurrent.futures import ThreadPoolExecutor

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

from src.fa.maps_.gamefiles import GameFiles
from src.fa.maps_.gamefiles import game_archives
from src.fa.maps_.heightmap import Terrain
from src.fa.maps_.preview import load_map_data
from src.fa.maps_.scmap import Surface
from src.fa.maps_.scmap import read_surface
from src.fa.maps_.surfacebake import Detail
from src.fa.maps_.surfacebake import SurfaceLayers
from src.fa.maps_.surfacebake import bake_layers
from src.fa.maps_.surfacebake import bake_relief
from src.fa.maps_.surfacebake import bake_surface
from src.fa.maps_.surfacebake import sky_amount
from src.fa.maps_.terrainmesh import DECAL_VERTEX_FLOATS
from src.fa.maps_.terrainmesh import DecalGeometry
from src.fa.maps_.terrainmesh import TerrainGeometry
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

_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="map-texture")


def array_image(array: np.ndarray) -> QImage:
    rows, cols = array.shape[:2]
    return QImage(array.data, cols, rows, cols * 4, QImage.Format.Format_RGBA8888).copy()


def image_array(image: QImage) -> np.ndarray:
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    data = image.constBits().asstring(image.sizeInBytes())
    return np.frombuffer(data, np.uint8).reshape(image.height(), image.width(), 4).copy()


class ArrayTexture(QQuick3DTextureData):
    def __init__(self, array: np.ndarray) -> None:
        super().__init__()
        rows, cols = array.shape[:2]
        self.setSize(QSize(cols, rows))
        self.setFormat(QQuick3DTextureData.Format.RGBA8)
        self.setHasTransparency(bool((array[..., 3] < 255).any()))
        self.setTextureData(np.ascontiguousarray(array, np.uint8).tobytes())


class GpuLayers(QObject):
    """Textures and values of the terrain material blending strata on the GPU."""

    def __init__(self, layers: SurfaceLayers | None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        empty = np.zeros((1, 1, 4), np.uint8)
        if layers is None:
            black, white = (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)
            surface = Surface("", 1.0, (0, 1, 0), black, white, black, [], [], (empty, empty))
            mesh = terrain_mesh(np.zeros((2, 2), np.float32), 2)
            layers = SurfaceLayers(
                [None] * 10, [1.0] * 10, (empty, empty), mesh, None, empty, None, (0, 0, 0),
                surface, (1, 1),
            )
        self._strata = [ArrayTexture(empty if strip is None else strip) for strip in layers.strata]
        self._masks = [ArrayTexture(mask) for mask in layers.masks]
        self._geometry = TerrainGeometry(layers.mesh)
        decals = layers.decals
        self._decal_atlas = ArrayTexture(empty if decals is None else decals.atlas)
        self._decal_geometry = DecalGeometry(
            np.zeros((0, DECAL_VERTEX_FLOATS), np.float32) if decals is None else decals.vertices,
            np.zeros(0, np.uint32) if decals is None else decals.indices,
        )
        self._normals = ArrayTexture(layers.normals)
        ramp = empty if layers.ramp is None else np.clip(layers.ramp[None] + 0.5, 0, 255)
        self._ramp = ArrayTexture(ramp.astype(np.uint8))
        self._layers = layers

    @pyqtProperty(list, constant=True)
    def strata(self) -> list[QQuick3DTextureData]:
        return self._strata

    @pyqtProperty(list, constant=True)
    def scales(self) -> list[float]:
        return list(self._layers.scales)

    @pyqtProperty(list, constant=True)
    def masks(self) -> list[QQuick3DTextureData]:
        return self._masks

    @pyqtProperty(QQuick3DGeometry, constant=True)
    def geometry(self) -> QQuick3DGeometry:
        return self._geometry

    @pyqtProperty(bool, constant=True)
    def hasDecals(self) -> bool:
        return self._layers.decals is not None

    @pyqtProperty(QQuick3DGeometry, constant=True)
    def decalGeometry(self) -> QQuick3DGeometry:
        return self._decal_geometry

    @pyqtProperty(QQuick3DTextureData, constant=True)
    def decalAtlas(self) -> QQuick3DTextureData:
        return self._decal_atlas

    @pyqtProperty(QQuick3DTextureData, constant=True)
    def normals(self) -> QQuick3DTextureData:
        return self._normals

    @pyqtProperty(QQuick3DTextureData, constant=True)
    def ramp(self) -> QQuick3DTextureData:
        return self._ramp

    @pyqtProperty(QVector2D, constant=True)
    def mapSize(self) -> QVector2D:
        return QVector2D(*self._layers.map_size)

    @pyqtProperty(bool, constant=True)
    def hasWater(self) -> bool:
        return self._layers.ramp is not None

    @pyqtProperty(QVector3D, constant=True)
    def surfaceColor(self) -> QVector3D:
        water = self._layers.surface.water
        return QVector3D(*water.surface_color) if water is not None else QVector3D()

    @pyqtProperty(QVector2D, constant=True)
    def colorLerp(self) -> QVector2D:
        water = self._layers.surface.water
        return QVector2D(*water.color_lerp) if water is not None else QVector2D()

    @pyqtProperty(QVector3D, constant=True)
    def skyColor(self) -> QVector3D:
        return QVector3D(*self._layers.sky) / 255

    @pyqtProperty(float, constant=True)
    def skyAmount(self) -> float:
        water = self._layers.surface.water
        return sky_amount(water) if water is not None else 0.0

    @pyqtProperty(float, constant=True)
    def lightingMultiplier(self) -> float:
        return self._layers.surface.lighting_multiplier

    @pyqtProperty(QVector3D, constant=True)
    def sunDirection(self) -> QVector3D:
        return QVector3D(*self._layers.surface.sun_direction).normalized()

    @pyqtProperty(QVector3D, constant=True)
    def sunColor(self) -> QVector3D:
        return QVector3D(*self._layers.surface.sun_color)

    @pyqtProperty(QVector3D, constant=True)
    def sunAmbience(self) -> QVector3D:
        return QVector3D(*self._layers.surface.sun_ambience)

    @pyqtProperty(QVector3D, constant=True)
    def shadowColor(self) -> QVector3D:
        return QVector3D(*self._layers.surface.shadow_color)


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
            self.preview = QImage(1, 1, QImage.Format.Format_RGBA8888)
            self.preview.fill(QColor("gray"))
        self._plain = image_array(self.preview)

    @property
    def textures_available(self) -> bool:
        return bool(self._archives)

    def bake(
            self,
            detail: Detail,
            size: int,
            cancelled: Callable[[], bool],
    ) -> np.ndarray | SurfaceLayers | None:
        if detail == Detail.RELIEF:
            terrain = self._terrain
            return bake_relief(terrain.heights, terrain.sun_direction, self._plain, size)
        files = GameFiles(os.path.dirname(self._scmap), self._archives)
        try:
            surface = read_surface(self._scmap)
            if detail == Detail.GPU:
                return bake_layers(
                    self._terrain.heights, surface, files, size, self._plain, cancelled,
                )
            return bake_surface(
                self._terrain.heights, surface, files, size, detail == Detail.DECALS, self._plain,
                cancelled,
            )
        finally:
            files.close()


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
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_INTERVAL)
        self._timer.timeout.connect(self._check)
        self._layers = GpuLayers(None, self)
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
        generation = self._generation
        self._future = _executor.submit(
            self._source.bake, self._detail, self._texture_size,
            lambda: generation != self._generation,
        )
        self._timer.start()
        self.bakingChanged.emit()

    def _finish(self) -> None:
        self._future = None
        self._timer.stop()
        self.bakingChanged.emit()

    def _check(self) -> None:
        if self._future is None or not self._future.done():
            return
        future = self._future
        self._finish()
        try:
            result = future.result()
        except Exception as e:
            logger.warning("Could not make the %s map texture: %s", DETAIL_NAMES[self._detail], e)
            self._detail = self._shown
            self.detailChanged.emit()
            return
        if isinstance(result, SurfaceLayers):
            self._display(self._detail, layers=GpuLayers(result, self))
        elif result is not None:
            self._display(self._detail, array_image(result))

    def _display(
            self,
            detail: Detail,
            image: QImage | None = None,
            layers: GpuLayers | None = None,
    ) -> None:
        if image is not None:
            self._show(image)
        old = self._layers
        self._layers = layers or GpuLayers(None, self)
        self._shown = detail
        self.shownChanged.emit()
        old.deleteLater()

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

    @pyqtProperty(QObject, notify=shownChanged)
    def gpuLayers(self) -> GpuLayers:
        return self._layers

    @pyqtProperty(bool, notify=shownChanged)
    def gameLighting(self) -> bool:
        """Whether the shown texture already has the game's lighting."""
        return self._shown >= Detail.TEXTURES
