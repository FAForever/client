import os
import struct

lazy import numpy as np


def read_heightmap(scmap: str) -> np.ndarray:
    """Return terrain heights in game units, shape (height + 1, width + 1)."""
    with open(scmap, "rb") as file:
        file.seek(30)
        dds_size, = struct.unpack("<i", file.read(4))
        # skip preview image and minor version
        file.seek(dds_size + 4, os.SEEK_CUR)
        width, height, scale = struct.unpack("<iif", file.read(12))
        count = (width + 1) * (height + 1)
        data = file.read(count * 2)
    if width <= 0 or height <= 0 or len(data) != count * 2:
        raise ValueError(f"Invalid heightmap in {scmap!r}")
    return np.frombuffer(data, "<u2").reshape(height + 1, width + 1) * np.float32(scale)
