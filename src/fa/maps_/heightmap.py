import math
import os
import struct
from typing import BinaryIO
from typing import NamedTuple

lazy import numpy as np

SETTINGS_CHUNK_SIZE = 1 << 16
LIGHTING_FLOATS = 23
DEFAULT_SUN_DIRECTION = (0.0, 1.0, 0.0)


class Terrain(NamedTuple):
    heights: np.ndarray
    water_elevation: float | None
    # towards the sun, y is up
    sun_direction: tuple[float, float, float]


def read_heightmap(scmap: str) -> np.ndarray:
    """Return terrain heights in game units, shape (height + 1, width + 1)."""
    with open(scmap, "rb") as file:
        heights, _ = _read_heights(file)
    return heights


def read_terrain(scmap: str) -> Terrain:
    with open(scmap, "rb") as file:
        heights, version = _read_heights(file)
        if version < 56:
            return Terrain(heights, None, DEFAULT_SUN_DIRECTION)
        data = file.read(SETTINGS_CHUNK_SIZE)
    try:
        # skip an unknown byte, then terrain shader, background and sky cubemap paths
        pos = 1
        for _ in range(3):
            pos = data.index(b"\x00", pos) + 1
        cubemaps, = struct.unpack_from("<i", data, pos)
        pos += 4
        for _ in range(2 * cubemaps):
            pos = data.index(b"\x00", pos) + 1
        lighting = struct.unpack_from(f"<{LIGHTING_FLOATS}f", data, pos)
        pos += LIGHTING_FLOATS * 4
        has_water = data[pos]
        water_elevation, = struct.unpack_from("<f", data, pos + 1)
    except (ValueError, IndexError, struct.error) as e:
        raise ValueError(f"Invalid terrain settings in {scmap!r}") from e
    if has_water and not math.isfinite(water_elevation):
        raise ValueError(f"Invalid water elevation in {scmap!r}")
    sun_x, sun_y, sun_z = lighting[1:4]
    return Terrain(heights, water_elevation if has_water else None, (sun_x, sun_y, sun_z))


def _read_heights(file: BinaryIO) -> tuple[np.ndarray, int]:
    file.seek(30)
    dds_size, = struct.unpack("<i", file.read(4))
    file.seek(dds_size, os.SEEK_CUR)
    version, width, height, scale = struct.unpack("<iiif", file.read(16))
    size = (width + 1) * (height + 1) * 2
    remaining = os.fstat(file.fileno()).st_size - file.tell()
    if width <= 0 or height <= 0 or size > remaining or not 0 < scale <= 1:
        raise ValueError(f"Invalid heightmap in {file.name!r}")
    data = file.read(size)
    heights = np.frombuffer(data, "<u2").reshape(height + 1, width + 1) * np.float32(scale)
    return heights, version
