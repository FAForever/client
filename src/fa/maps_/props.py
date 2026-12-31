import os
import re
import struct
from typing import NamedTuple

# blueprint path, then position, rotation matrix and three more floats
PROP_FLOATS = 15
BLUEPRINT_PATH = re.compile(rb"/[A-Za-z0-9_ ./-]+\.bp\x00")

type Vector = tuple[float, float, float]


class MapProp(NamedTuple):
    blueprint: str
    x: float
    z: float
    y: float = 0.0
    axes: tuple[Vector, Vector, Vector] = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    scale: Vector = (1.0, 1.0, 1.0)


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
            values = struct.unpack_from(f"<{PROP_FLOATS}f", data, end + 1)
            x, y, z = values[:3]
            axes = values[3:6], values[6:9], values[9:12]
            blueprint = data[pos:end].decode(errors="replace")
            props.append(MapProp(blueprint, x, z, y, axes, values[12:]))
            pos = end + 1 + PROP_FLOATS * 4
    except (ValueError, struct.error):
        return None
    # anything else than the end of the file means it wasn't the prop section
    return props if pos == len(data) else None


def prop_kind(blueprint: str) -> str:
    folder, name = blueprint.lower().split("/")[-2:]
    if "/trees/" in blueprint.lower() or folder == "logs":
        return "tree"
    if "rock" in folder or "rock" in name:
        return "rock"
    return "other"


def prop_name(blueprint: str) -> str:
    return os.path.basename(blueprint).lower().removesuffix(".bp").removesuffix("_prop")
