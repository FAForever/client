import re
import struct
from typing import NamedTuple

# blueprint path, then position, rotation matrix and three more floats
PROP_FLOATS = 15
BLUEPRINT_PATH = re.compile(rb"/[A-Za-z0-9_ ./-]+\.bp\x00")


class MapProp(NamedTuple):
    blueprint: str
    x: float
    z: float


def read_map_props(scmap: str) -> list[MapProp] | None:
    with open(scmap, "rb") as file:
        data = file.read()
    if (first := BLUEPRINT_PATH.search(data)) is None:
        return []
    pos = first.start() - 4
    count, = struct.unpack_from("<I", data, pos)
    pos += 4
    props = []
    try:
        for _ in range(count):
            end = data.index(b"\x00", pos)
            x, _, z = struct.unpack_from("<fff", data, end + 1)
            props.append(MapProp(data[pos:end].decode(errors="replace"), x, z))
            pos = end + 1 + PROP_FLOATS * 4
    except (ValueError, struct.error):
        return None
    # anything else than the end of the file means it wasn't the prop section
    return props if pos == len(data) else None
