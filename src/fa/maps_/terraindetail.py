import logging
import os
import struct
from collections.abc import Callable
from concurrent.futures import Future
from concurrent.futures import ThreadPoolExecutor

from PyQt6.QtCore import QObject
from PyQt6.QtCore import QRectF
from PyQt6.QtCore import QTimer
from PyQt6.QtCore import pyqtProperty
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QImage
from PyQt6.QtGui import QPainter
from PyQt6.QtGui import QPixmap
lazy import numpy as np

from src.fa.maps_.gamefiles import GameFiles
from src.fa.maps_.gamefiles import game_archives
from src.fa.maps_.heightmap import Terrain
from src.fa.maps_.preview import map_data_from_scmap
from src.fa.maps_.scmap import read_surface
from src.fa.maps_.surfacebake import Detail
from src.fa.maps_.surfacebake import bake_relief
from src.fa.maps_.surfacebake import bake_surface

logger = logging.getLogger(__name__)

TEXTURE_SIZES = (1024, 2048, 4096)
DEFAULT_TEXTURE_SIZE = 2048
POLL_INTERVAL = 50
DETAIL_NAMES = {
    Detail.PREVIEW: "Preview image",
    Detail.RELIEF: "Relief",
    Detail.TEXTURES: "Textures",
    Detail.DECALS: "Textures and decals",
}

_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="map-texture")


def image_array(image: QImage) -> np.ndarray:
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    data = image.constBits().asstring(image.sizeInBytes())
    return np.frombuffer(data, np.uint8).reshape(image.height(), image.width(), 4).copy()


class TerrainSource:
    """What the 3D view bakes its detailed terrain textures from."""

    def __init__(
            self,
            scmap: str,
            terrain: Terrain,
            preview: QImage,
            render: Callable[..., QPixmap],
    ) -> None:
        self._scmap = scmap
        self._terrain = terrain
        self.preview = preview
        self._render = render
        self._markers: QImage | None = None
        self._archives = game_archives()
        try:
            plain = map_data_from_scmap(scmap).image
        except (OSError, struct.error) as e:
            logger.warning("Could not read map preview of %s: %s", scmap, e)
            plain = preview
        self._plain = image_array(plain)

    @property
    def textures_available(self) -> bool:
        return bool(self._archives)

    def bake(self, detail: Detail, size: int, cancelled: Callable[[], bool]) -> np.ndarray | None:
        if detail == Detail.RELIEF:
            terrain = self._terrain
            return bake_relief(terrain.heights, terrain.sun_direction, self._plain, size)
        files = GameFiles(os.path.dirname(self._scmap), self._archives)
        try:
            surface = read_surface(self._scmap)
            return bake_surface(
                self._terrain.heights, surface, files, size, detail == Detail.DECALS, self._plain,
                cancelled,
            )
        finally:
            files.close()

    def image(self, array: np.ndarray) -> QImage:
        rows, cols = array.shape[:2]
        image = QImage(array.data, cols, rows, cols * 4, QImage.Format.Format_RGBA8888).copy()
        if self._markers is None:
            self._markers = self._render(markers_only=True).toImage()
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(QRectF(image.rect()), self._markers)
        painter.end()
        return image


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
            array = future.result()
        except Exception as e:
            logger.warning("Could not make the %s map texture: %s", DETAIL_NAMES[self._detail], e)
            self._detail = self._shown
            self.detailChanged.emit()
            return
        if array is not None:
            self._display(self._detail, self._source.image(array))

    def _display(self, detail: Detail, image: QImage) -> None:
        self._show(image)
        if detail != self._shown:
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
    def gameLighting(self) -> bool:
        """Whether the shown texture already has the game's lighting."""
        return self._shown >= Detail.TEXTURES
