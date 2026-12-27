import io
import logging
import os
import struct

from PyQt6.QtCore import QRectF
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QImage
from PyQt6.QtGui import QPainter
from PyQt6.QtGui import QPixmap
from PyQt6.QtGui import QScreen
lazy import numpy as np

from src.fa.maps_._preview import add_markers
from src.fa.maps_.map_utils import get_dds_file
from src.fa.maps_.map_utils import get_scmap_file
from src.fa.maps_.mapdata import MapData

logger = logging.getLogger(__name__)


def extract_dds(scmap: str, dest: str) -> bool:
    """
    magic = struct.unpack('i', scmap.read(4))[0]
    version_major = struct.unpack('i', scmap.read(4))[0]
    unk_edfe = struct.unpack('i', scmap.read(4))[0]
    unk_efbe = struct.unpack('i', scmap.read(4))[0]
    width = struct.unpack('f', scmap.read(4))[0]
    height = struct.unpack('f', scmap.read(4))[0]
    unk_32 = struct.unpack('i', scmap.read(4))[0]
    unk_16 = struct.unpack('h', scmap.read(2))[0]
    """
    with open(scmap, "rb") as mapfile, open(dest, "wb") as outfile:
        mapfile.seek(30)
        dds_size = int.from_bytes(mapfile.read(4), "little")
        outfile.write(mapfile.read(dds_size))
    return os.path.exists(dest)


def map_data_from_scmap(scmap: str) -> MapData:
    with open(scmap, "rb") as mapfile:
        mapfile.seek(16)
        width, = struct.unpack("f", mapfile.read(4))
        height, = struct.unpack("f", mapfile.read(4))
        mapfile.seek(34)
        image = image_from_dds_data(mapfile)
    return MapData(width, height, image)


def image_from_dds(sourcename: str) -> QImage:
    with open(sourcename, "rb") as file:
        return image_from_dds_data(file)


def image_from_dds_data(reader: io.BufferedReader) -> QImage:
    header = reader.read(128)
    height = int.from_bytes(header[12:16], "little")
    width = int.from_bytes(header[16:20], "little")
    body_size = height * width * 4
    img = bytearray(body_size)
    reader.readinto(img)
    return QImage(
        bytes(img),
        width,
        height,
        QImage.Format.Format_RGBA8888,
    ).rgbSwapped()


def create_large_preview(
        mapdir: str,
        armies: dict[str, dict[str, str | float]] | None = None,
        *,
        scale: int = 1,
        relief: np.ndarray | None = None,
        markers_only: bool = False,
) -> QPixmap:
    scmap = get_scmap_file(mapdir)
    assert scmap is not None
    try:
        mapdata = map_data_from_scmap(scmap).scale_image_by(scale)
    except struct.error as e:
        logger.warning("Could not extract map data from .scmap file: %s", e)
        dds_file = get_dds_file(mapdir)
        assert dds_file is not None
        image = image_from_dds(dds_file)
        mapdata = MapData(image.width(), image.height(), image).scale_image_by(scale)
    except Exception as e:
        logger.warning("Could not extract map data %s", e)
        return QPixmap()
    if markers_only:
        image = QImage(mapdata.image.size(), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        mapdata = mapdata._replace(image=image)
    elif relief is not None:
        try:
            add_hillshade(mapdata.image, relief)
        except ValueError as e:
            logger.warning("Could not add hillshade to map preview: %s", e)
    add_markers(mapdir, mapdata, armies, scale=scale)
    return QPixmap(mapdata.image)


def create_largest_preview(
        screen: QScreen | None,
        mapdir: str,
        armies: dict | None = None,
        *,
        relief: np.ndarray | None = None,
        markers_only: bool = False,
) -> QPixmap:
    scale = largest_preview_scale(screen)
    return create_large_preview(
        mapdir, armies=armies, scale=scale, relief=relief, markers_only=markers_only,
    )


def largest_preview_scale(screen: QScreen | None) -> int:
    if screen is None:
        return 2
    size = screen.availableSize()
    return min(size.height() // 256, 4)


def add_hillshade(image: QImage, heights: np.ndarray) -> None:
    if image.isNull():
        return
    step = max(1, heights.shape[1] // image.width())
    dy, dx = np.gradient(heights[::step, ::step], step)
    # unit vector towards the light: north-west, 45 degrees above the horizon
    lx, ly, lz = -0.5, -0.5, 0.5 ** 0.5
    # flat terrain gives 0, so it stays neutral gray, which overlay mode leaves untouched
    shade = (lz - lx * dx - ly * dy) / np.sqrt(dx * dx + dy * dy + 1) - lz
    gray = np.ascontiguousarray(np.clip(128 + 255 * shade, 0, 255), dtype=np.uint8)
    h, w = gray.shape
    shade_image = QImage(gray.data, w, h, w, QImage.Format.Format_Grayscale8)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Overlay)
    painter.drawImage(QRectF(image.rect()), shade_image)
    painter.end()
