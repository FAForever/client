import struct
from typing import NamedTuple

lazy import numpy as np

from src.fa.maps_.dds import decode_dds

LIGHTING_FLOATS = 23
WATER_FLOATS = 23
WAVE_TEXTURES = 4
WAVE_GENERATOR_FLOATS = 17
MINIMAP_COLORS = 6
STRATA = 10
STRATUM_NORMALS = 9
ALBEDO_DECAL = 1
NORMALS_DECAL = 2

type Vector = tuple[float, float, float]


class Decal(NamedTuple):
    kind: int
    textures: list[str]
    scale: Vector
    position: Vector
    rotation: Vector
    cut_off: float = 0.0
    near_cut_off: float = 0.0


class Stratum(NamedTuple):
    albedo: str
    scale: float


class Water(NamedTuple):
    elevation: float
    abyss_elevation: float
    # by depth from the surface (0) to the abyss (1), its alpha how much it covers the terrain
    ramp: str
    surface_color: Vector = (0.0, 0.7, 1.5)
    color_lerp: tuple[float, float] = (0.06, 0.12)
    sky_reflection: float = 1.0
    cubemap: str = ""


class Surface(NamedTuple):
    shader: str
    lighting_multiplier: float
    # towards the sun, y is up
    sun_direction: Vector
    sun_ambience: Vector
    sun_color: Vector
    shadow_color: Vector
    # the lower one, eight blended by the masks, then the upper one
    strata: list[Stratum]
    decals: list[Decal]
    # RGBA blend weights of strata 1-4 and 5-8
    masks: tuple[np.ndarray, np.ndarray]
    water: Water | None = None


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def unpack(self, fmt: str) -> tuple:
        values = struct.unpack_from(f"<{fmt}", self.data, self.pos)
        self.pos += struct.calcsize(f"<{fmt}")
        return values

    def int(self) -> int:
        return self.unpack("i")[0]

    def skip(self, size: int) -> None:
        if size < 0 or self.pos + size > len(self.data):
            raise ValueError("Unexpected end of map file")
        self.pos += size

    def string(self) -> str:
        end = self.data.index(b"\x00", self.pos)
        value = self.data[self.pos:end].decode(errors="replace")
        self.pos = end + 1
        return value

    def sized_string(self) -> str:
        size = self.int()
        self.skip(size)
        return self.data[self.pos - size:self.pos].decode(errors="replace")

    def blob(self) -> bytes:
        size = self.int()
        self.skip(size)
        return self.data[self.pos - size:self.pos]


def read_surface(scmap: str) -> Surface:
    with open(scmap, "rb") as file:
        data = file.read()
    try:
        return _read_surface(_Reader(data))
    except (ValueError, IndexError, struct.error) as e:
        raise ValueError(f"Invalid map surface in {scmap!r}: {e}") from e


def _read_surface(reader: _Reader) -> Surface:
    reader.skip(30)
    reader.skip(reader.int())
    version, width, height = reader.unpack("iii")
    if version < 56:
        raise ValueError(f"Unsupported map version {version}")
    reader.skip(4 + (width + 1) * (height + 1) * 2 + 1)
    shader = reader.string()
    reader.string()
    reader.string()
    for _ in range(2 * reader.int()):
        reader.string()
    lighting = reader.unpack(f"{LIGHTING_FLOATS}f")

    has_water, = reader.unpack("B")
    values = reader.unpack(f"{WATER_FLOATS}f")
    cubemap = reader.string()
    ramp = reader.string()
    water = None
    if has_water:
        water = Water(values[0], values[2], ramp, values[3:6], values[6:8], values[12], cubemap)
    reader.skip(WAVE_TEXTURES * 4)
    for _ in range(WAVE_TEXTURES):
        reader.skip(8)
        reader.string()
    for _ in range(reader.int()):
        reader.string()
        reader.string()
        reader.skip(WAVE_GENERATOR_FLOATS * 4)
    reader.skip(MINIMAP_COLORS * 4 + (4 if version > 56 else 0))

    strata = []
    for _ in range(STRATA):
        path = reader.string()
        strata.append(Stratum(path, reader.unpack("f")[0]))
    for _ in range(STRATUM_NORMALS):
        reader.string()
        reader.skip(4)
    reader.skip(8)

    decals = []
    for _ in range(reader.int()):
        _, kind, count = reader.unpack("iii")
        textures = [reader.sized_string() for _ in range(count)]
        values = reader.unpack("11f")
        reader.skip(4)
        decals.append(Decal(kind, textures, *(values[i:i + 3] for i in (0, 3, 6)), *values[9:]))
    for _ in range(reader.int()):
        reader.skip(4)
        reader.string()
        reader.skip(4 * reader.int())

    reader.skip(12)
    reader.blob()
    masks = decode_dds(reader.blob()), decode_dds(reader.blob())
    return Surface(
        shader,
        lighting[0],
        lighting[1:4],
        lighting[4:7],
        lighting[7:10],
        lighting[10:13],
        strata,
        decals,
        masks,
        water,
    )
