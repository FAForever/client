import struct

import numpy as np
import pytest
from PyQt6.QtGui import QColor
from PyQt6.QtGui import QImage

from src.fa.maps_.heightmap import DEFAULT_SUN_DIRECTION
from src.fa.maps_.heightmap import read_heightmap
from src.fa.maps_.heightmap import read_terrain
from src.fa.maps_.preview import add_hillshade


def write_scmap(
        path,
        heights: np.ndarray,
        scale: float = 1 / 128,
        dds: bytes = b"dds",
        version: int = 56,
        settings: bytes = b"rest of the map",
) -> str:
    rows, cols = heights.shape
    with open(path, "wb") as file:
        file.write(bytes(30))
        file.write(struct.pack("<i", len(dds)) + dds)
        file.write(struct.pack("<iiif", version, cols - 1, rows - 1, scale))
        file.write(heights.astype("<u2").tobytes())
        file.write(settings)
    return str(path)


def terrain_settings(sun: tuple[float, float, float], water: float | None) -> bytes:
    paths = b"/shaders/terrain\x00/textures/background.dds\x00/textures/sky.dds\x00"
    cubemaps = struct.pack("<i", 2) + b"name1\x00path1\x00name2\x00path2\x00"
    lighting = struct.pack("<23f", 1.5, *sun, *range(19))
    water_settings = struct.pack("<?fff", water is not None, water or 0, 10, 5)
    return b"\x00" + paths + cubemaps + lighting + water_settings + b"rest of the map"


def test_read_heightmap(tmp_path):
    raw = np.arange(15, dtype=np.uint16).reshape(3, 5) * 128
    heights = read_heightmap(write_scmap(tmp_path / "map.scmap", raw))
    assert heights.dtype == np.float32
    np.testing.assert_array_equal(heights, np.arange(15).reshape(3, 5))


def test_read_heightmap_truncated(tmp_path):
    path = write_scmap(tmp_path / "map.scmap", np.zeros((5, 5)))
    with open(path, "r+b") as file:
        file.truncate(60)
    with pytest.raises(ValueError):
        read_heightmap(path)


@pytest.mark.parametrize("size", [32767, 2**31 - 1])
def test_read_heightmap_oversized_header(tmp_path, size):
    path = tmp_path / "map.scmap"
    path.write_bytes(bytes(30) + struct.pack("<iiiif", 0, 56, size, size, 1.0) + bytes(32))
    with pytest.raises(ValueError):
        read_heightmap(str(path))


@pytest.mark.parametrize("scale", [0.0, 2.0, float("inf"), float("nan")])
def test_read_heightmap_implausible_scale(tmp_path, scale):
    with pytest.raises(ValueError):
        read_heightmap(write_scmap(tmp_path / "map.scmap", np.zeros((5, 5)), scale=scale))


def test_read_terrain(tmp_path):
    settings = terrain_settings((0.6, 0.8, 0.0), 17.5)
    terrain = read_terrain(write_scmap(tmp_path / "map.scmap", np.zeros((5, 5)), settings=settings))
    assert terrain.heights.shape == (5, 5)
    assert terrain.water_elevation == 17.5
    assert terrain.sun_direction == pytest.approx((0.6, 0.8, 0.0))


def test_read_terrain_without_water(tmp_path):
    settings = terrain_settings((0.0, 1.0, 0.0), None)
    terrain = read_terrain(write_scmap(tmp_path / "map.scmap", np.zeros((5, 5)), settings=settings))
    assert terrain.water_elevation is None


def test_read_terrain_old_version(tmp_path):
    terrain = read_terrain(write_scmap(tmp_path / "map.scmap", np.zeros((5, 5)), version=53))
    assert terrain.water_elevation is None
    assert terrain.sun_direction == DEFAULT_SUN_DIRECTION


def test_read_terrain_truncated_settings(tmp_path):
    settings = terrain_settings((0.0, 1.0, 0.0), 10)[:100]
    with pytest.raises(ValueError):
        read_terrain(write_scmap(tmp_path / "map.scmap", np.zeros((5, 5)), settings=settings))


def test_read_terrain_infinite_water(tmp_path):
    settings = terrain_settings((0.0, 1.0, 0.0), float("inf"))
    with pytest.raises(ValueError):
        read_terrain(write_scmap(tmp_path / "map.scmap", np.zeros((5, 5)), settings=settings))


def gray_image(size: int) -> QImage:
    image = QImage(size, size, QImage.Format.Format_RGBA8888)
    image.fill(QColor(100, 100, 100))
    return image


def test_hillshade_keeps_flat_terrain(application):
    image = gray_image(16)
    add_hillshade(image, np.full((33, 33), 50, np.float32))
    assert abs(image.pixelColor(8, 8).red() - 100) <= 1


def test_hillshade_lights_north_west_slopes(application):
    # terrain rises to the east: its slope faces west, towards the light
    facing = gray_image(16)
    add_hillshade(facing, np.tile(np.arange(17, dtype=np.float32), (17, 1)))
    away = gray_image(16)
    add_hillshade(away, np.tile(np.arange(17, 0, -1, dtype=np.float32), (17, 1)))
    assert away.pixelColor(8, 8).red() < 95
    assert facing.pixelColor(8, 8).red() > 105


def test_hillshade_skips_null_image(application):
    image = QImage()
    add_hillshade(image, np.zeros((17, 17), np.float32))
    assert image.isNull()
