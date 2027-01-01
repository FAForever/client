import gc
import math
import struct
import threading
import weakref
import zipfile
from collections.abc import Callable

import numpy as np
import pytest
from PyQt6.QtCore import QCoreApplication
from PyQt6.QtCore import QEvent
from PyQt6.QtGui import QColor
from PyQt6.QtGui import QImage

from src import config
from src.fa.maps_ import surfacebake
from src.fa.maps_.dds import decode_dds
from src.fa.maps_.gamefiles import GameFiles
from src.fa.maps_.heightmap import Terrain
from src.fa.maps_.native import zigmaps
from src.fa.maps_.scmap import Decal
from src.fa.maps_.scmap import Stratum
from src.fa.maps_.scmap import Surface
from src.fa.maps_.scmap import Water
from src.fa.maps_.scmap import read_surface
from src.fa.maps_.surfacebake import DECALS_PER_ROW
from src.fa.maps_.surfacebake import DecalLayer
from src.fa.maps_.surfacebake import Detail
from src.fa.maps_.surfacebake import bake_decals
from src.fa.maps_.surfacebake import bake_layers
from src.fa.maps_.surfacebake import bake_relief
from src.fa.maps_.surfacebake import bake_surface
from src.fa.maps_.surfacebake import texture_shape
from src.fa.maps_.terraindetail import DetailOptions
from src.fa.maps_.terraindetail import GpuLayers
from src.fa.maps_.terraindetail import TerrainSource
from src.fa.maps_.terraindetail import bake_executor
from src.fa.maps_.terraindetail import gpu_base
from src.fa.maps_.terraindetail import gpu_decals
from src.fa.maps_.terraindetail import image_array
from src.fa.maps_.viewer3d import DETAIL_SETTING
from src.fa.maps_.viewer3d import MapViewer3D

RED = (255, 0, 0, 255)
BLUE = (0, 0, 255, 255)
ARGB_MASKS = (0xFF0000, 0xFF00, 0xFF, 0xFF000000)


@pytest.fixture(autouse=True, params=["numpy", "zig"])
def native(request, monkeypatch):
    if request.param == "zig" and zigmaps is None:
        pytest.skip("Zig map module not built")
    module = zigmaps if request.param == "zig" else None
    monkeypatch.setattr(surfacebake, "zigmaps", module)
    monkeypatch.setattr("src.fa.maps_.dds.zigmaps", module)


def dds(
    width: int, height: int, levels: list[bytes], fourcc: bytes = b"", mipmaps: int = 0,
) -> bytes:
    header = bytearray(128)
    header[:4] = b"DDS "
    struct.pack_into("<IIII", header, 4, 124, 0, height, width)
    struct.pack_into("<I", header, 28, mipmaps or len(levels))
    struct.pack_into("<II", header, 76, 32, 0x4 if fourcc else 0x41)
    header[84:88] = fourcc or bytes(4)
    struct.pack_into("<5I", header, 88, 32, *ARGB_MASKS)
    return bytes(header) + b"".join(levels)


def argb(pixels: np.ndarray) -> bytes:
    return np.ascontiguousarray(pixels[..., [2, 1, 0, 3]]).astype(np.uint8).tobytes()


def rgba_dds(pixels: np.ndarray) -> bytes:
    return dds(pixels.shape[1], pixels.shape[0], [argb(pixels)])


def solid(color: tuple[int, ...], size: int = 4) -> np.ndarray:
    return np.tile(np.array(color, np.uint8), (size, size, 1))


def indices(bits: int, count: int = 16) -> int:
    return sum((k % (1 << bits)) << (bits * k) for k in range(count))


def test_decode_bc1():
    block = struct.pack("<HHI", 0xF800, 0x001F, indices(2))
    image = decode_dds(dds(4, 4, [block], b"DXT1"))
    assert image.shape == (4, 4, 4)
    assert image[0].tolist() == [list(RED), list(BLUE), [170, 0, 85, 255], [85, 0, 170, 255]]


def test_decode_bc1_with_transparency():
    block = struct.pack("<HHI", 0x001F, 0xF800, indices(2))
    image = decode_dds(dds(4, 4, [block], b"DXT1"))
    assert image[0, 2].tolist() == [127, 0, 127, 255]
    assert image[0, 3].tolist() == [0, 0, 0, 0]


@pytest.mark.parametrize(
    ("a0", "a1", "expected"), [
        (255, 0, [255, 0, 218, 182, 145, 109, 72, 36]),
        (0, 255, [0, 255, 51, 102, 153, 204, 0, 255]),
    ],
)
def test_decode_bc3_alpha(a0, a1, expected):
    alpha = bytes([a0, a1]) + indices(3).to_bytes(6, "little")
    color = struct.pack("<HHI", 0x001F, 0xF800, 0xFFFFFFFF)
    image = decode_dds(dds(4, 4, [alpha + color], b"DXT5"))
    assert image[0:2, :, 3].ravel().tolist() == expected
    # unlike DXT1 blocks with these colors, never transparent
    assert image[0, 0, :3].tolist() == [170, 0, 85]


def test_decode_bc2_alpha():
    alpha = bytes([0x10, 0x32] + [0xFF] * 6)
    color = struct.pack("<HHI", 0xF800, 0x001F, 0)
    image = decode_dds(dds(4, 4, [alpha + color], b"DXT3"))
    assert image[0, :, 3].tolist() == [0, 17, 34, 51]


def test_decode_uncompressed():
    pixels = np.array([[RED, BLUE], [(1, 2, 3, 4), (5, 6, 7, 8)]], np.uint8)
    np.testing.assert_array_equal(decode_dds(rgba_dds(pixels)), pixels)


def test_decode_picks_mipmap_level():
    levels = [argb(solid((i, 0, 0, 255), 8 >> i)) for i in range(4)]
    data = dds(8, 8, levels)
    assert decode_dds(data).shape == (8, 8, 4)
    assert decode_dds(data, (3, 3))[0, 0, 0] == 1
    assert decode_dds(data, (1, 1))[0, 0, 0] == 3
    # missing levels are not read
    assert decode_dds(data[:-4], (1, 1))[0, 0, 0] == 2


def test_decode_keeps_to_a_pixel_budget(monkeypatch):
    monkeypatch.setattr("src.fa.maps_.dds.MAX_PIXELS", 16)
    levels = [argb(solid((i, 0, 0, 255), 8 >> i)) for i in range(4)]
    assert decode_dds(dds(8, 8, levels))[0, 0, 0] == 1
    with pytest.raises(ValueError):
        decode_dds(dds(8, 8, levels[:1]))


def test_decode_ignores_impossible_mipmap_counts():
    block = struct.pack("<HHI", 0xF800, 0x001F, indices(2))
    assert decode_dds(dds(4, 4, [block], b"DXT1", mipmaps=2**31), (1, 1)).shape == (4, 4, 4)


@pytest.mark.parametrize("data", [b"", b"DDS " + bytes(124), dds(4, 4, [bytes(8)], b"ATI2")])
def test_decode_invalid(data):
    with pytest.raises(ValueError):
        decode_dds(data)


def cstr(text: str) -> bytes:
    return text.encode() + b"\x00"


def scmap_bytes(
    version: int,
    strata: list[tuple[str, float]],
    decals: list[Decal],
    masks: tuple[np.ndarray, np.ndarray],
    water: bool = True,
) -> bytes:
    # multiplier, sun direction, ambience, sun color, shadow color, specular, bloom and fog
    colors = (0.1, 0.2, 0.3, 1.1, 1.2, 1.3, 0.4, 0.5, 0.6)
    lighting = struct.pack("<23f", 1.5, 0, 1, 0, *colors, *range(10))
    data = bytes(30) + struct.pack("<i", 3) + b"dds"
    data += struct.pack("<iiif", version, 2, 2, 1 / 128) + bytes(9 * 2) + b"\x00"
    data += cstr("TTerrainXP") + cstr("/background.dds") + cstr("/sky.dds")
    data += struct.pack("<i", 1) + cstr("name") + cstr("/cube.dds")
    data += lighting + bytes([water]) + struct.pack("<23f", 17.5, 15, 2.5, *range(20))
    data += cstr("/water.dds") + cstr("/ramp.dds")
    data += struct.pack("<4f", 1, 2, 3, 4)
    data += b"".join(struct.pack("<2f", 0, 0) + cstr(f"/wave{i}.dds") for i in range(4))
    data += struct.pack("<i", 1) + cstr("/gen.dds") + cstr("/genramp.dds")
    data += struct.pack("<17f", *range(17))
    data += struct.pack("<6i", *range(6)) + (struct.pack("<f", 0) if version > 56 else b"")
    data += b"".join(cstr(path) + struct.pack("<f", scale) for path, scale in strata)
    data += b"".join(cstr(f"/normal{i}.dds") + struct.pack("<f", 4) for i in range(9))
    data += struct.pack("<ii", 0, 0)
    data += struct.pack("<i", len(decals))
    for i, decal in enumerate(decals):
        data += struct.pack("<iii", i, decal.kind, len(decal.textures))
        data += b"".join(struct.pack("<i", len(path)) + path.encode() for path in decal.textures)
        data += struct.pack("<9f", *decal.scale, *decal.position, *decal.rotation)
        data += struct.pack("<ffi", decal.cut_off, decal.near_cut_off, -1)
    data += struct.pack("<ii", 1, 7) + cstr("group") + struct.pack("<3i", 2, 0, 1)
    normal_map = rgba_dds(solid((0, 128, 0, 128), 2))
    data += struct.pack("<iii", 2, 2, 1) + struct.pack("<i", len(normal_map)) + normal_map
    for mask in masks:
        mask_dds = rgba_dds(mask)
        data += struct.pack("<i", len(mask_dds)) + mask_dds
    return data + b"water maps, terrain types and props"


STRATA = [("/env/lower.dds", 4.0), *((f"/env/layer{i}.dds", float(i)) for i in range(1, 10))]
DECALS = [
    Decal(1, ["/env/decal.dds", ""], (8.0, 8.0, 4.0), (1.0, 2.0, 3.0), (0.0, 1.5, 0.0), 300.0),
    Decal(2, ["/env/normals.dds"], (2.0, 2.0, 2.0), (5.0, 6.0, 7.0), (0.0, 0.0, 0.0)),
]


@pytest.mark.parametrize(("version", "water"), [(56, True), (60, True), (60, False)])
def test_read_surface(tmp_path, version, water):
    masks = solid((1, 2, 3, 4), 2), solid((5, 6, 7, 8), 2)
    path = tmp_path / "map.scmap"
    path.write_bytes(scmap_bytes(version, STRATA, DECALS, masks, water))
    surface = read_surface(str(path))
    assert surface.shader == "TTerrainXP"
    assert surface.lighting_multiplier == 1.5
    assert surface.sun_direction == (0, 1, 0)
    assert surface.sun_ambience == pytest.approx((0.1, 0.2, 0.3))
    assert surface.sun_color == pytest.approx((1.1, 1.2, 1.3))
    assert surface.shadow_color == pytest.approx((0.4, 0.5, 0.6))
    assert surface.strata == [Stratum(*stratum) for stratum in STRATA]
    assert [decal.textures for decal in surface.decals] == [decal.textures for decal in DECALS]
    assert surface.decals[0].rotation == pytest.approx(DECALS[0].rotation)
    assert (surface.decals[0].cut_off, surface.decals[0].near_cut_off) == (300.0, 0.0)
    np.testing.assert_array_equal(surface.masks[0], masks[0])
    np.testing.assert_array_equal(surface.masks[1], masks[1])
    expected = Water(17.5, 2.5, "/ramp.dds", (0, 1, 2), (3, 4), 9, "/water.dds")
    assert surface.water == (expected if water else None)


def test_read_surface_truncated(tmp_path):
    path = tmp_path / "map.scmap"
    path.write_bytes(scmap_bytes(60, STRATA, DECALS, (solid(RED, 2), solid(RED, 2)))[:400])
    with pytest.raises(ValueError):
        read_surface(str(path))


def test_game_files(tmp_path):
    mapdir = tmp_path / "maps" / "Test.v0001"
    (mapdir / "env").mkdir(parents=True)
    (mapdir / "env" / "Own.DDS").write_bytes(b"own")
    (tmp_path / "maps" / "other" / "env").mkdir(parents=True)
    (tmp_path / "maps" / "other" / "env" / "shared.dds").write_bytes(b"other map")
    archives = []
    for name, content in (("faf.nx2", b"faf"), ("env.scd", b"fa")):
        archives.append(str(tmp_path / name))
        with zipfile.ZipFile(archives[-1], "w") as archive:
            archive.writestr("env/Layers/Grass.dds", content)
            archive.writestr(f"env/{name}.dds", content)
    files = GameFiles(str(mapdir), archives)
    assert files.read("/maps/test.v0001/env/own.dds") == b"own"
    assert files.read("/maps/other/env/shared.dds") == b"other map"
    assert files.read("/ENV/layers/grass.dds") == b"faf"
    assert files.read("\\env\\env.scd.dds") == b"fa"
    assert files.read("/env/missing.dds") is None
    assert files.read("") is None
    files.close()


def test_game_files_see_archive_updates(tmp_path):
    archive = tmp_path / "env.nx2"
    with zipfile.ZipFile(archive, "w") as file:
        file.writestr("env/a.dds", b"a")
    assert GameFiles("", [str(archive)]).read("/env/b.dds") is None
    with zipfile.ZipFile(archive, "a") as file:
        file.writestr("env/b.dds", b"b")
    assert GameFiles("", [str(archive)]).read("/env/b.dds") == b"b"


def test_game_files_find_other_maps_by_any_case(tmp_path):
    own = tmp_path / "maps" / "mine"
    own.mkdir(parents=True)
    other = tmp_path / "maps" / "Other.V0001" / "env"
    other.mkdir(parents=True)
    (other / "Shared.DDS").write_bytes(b"x")
    files = GameFiles(str(own), [])
    assert files.read("/maps/other.v0001/env/shared.dds") == b"x"
    assert files.read("/maps/missing.v0001/env/shared.dds") is None


@pytest.mark.parametrize(("size", "shape"), [(16, (8, 16)), (1024, (512, 1024))])
def test_texture_shape(size, shape):
    assert texture_shape(np.zeros((5, 9)), size) == shape


def test_relief_of_flat_terrain_keeps_preview():
    preview = solid((80, 120, 160, 255), 4)
    out = bake_relief(np.zeros((9, 9), np.float32), (0.5, 0.5, 0.0), preview, 16)
    assert out.shape == (16, 16, 4)
    assert (out == (80, 120, 160, 255)).all()


def test_relief_lights_slopes_facing_the_sun():
    # a ridge along z: the side towards +x faces the sun
    heights = np.tile(np.array([0, 2, 4, 6, 8, 6, 4, 2, 0], np.float32), (9, 1))
    out = bake_relief(heights, (1.0, 1.0, 0.0), solid((100, 100, 100, 255), 1), 16)
    assert out[8, 2, 0] < out[8, 13, 0]


class MapFolder:
    def __init__(self, tmp_path) -> None:
        self.dir = tmp_path / "maps" / "test"
        (self.dir / "env").mkdir(parents=True)
        self.files = GameFiles(str(self.dir), [])

    def texture(self, name: str, pixels: np.ndarray) -> str:
        (self.dir / "env" / name).write_bytes(rgba_dds(pixels))
        return f"/maps/test/env/{name}"


def unlit_surface(strata: list[Stratum], masks=None, decals=(), shader="TTerrainXP") -> Surface:
    """Lit only by ambience 1, so the result is the albedo."""
    masks = masks or (np.zeros((2, 2, 4), np.uint8),) * 2
    strata = strata + [Stratum("", 4.0)] * (10 - len(strata))
    black = (0, 0, 0)
    return Surface(shader, 1.0, (0, 1, 0), (1, 1, 1), black, black, strata, list(decals), masks)


FLAT = np.zeros((9, 9), np.float32)
GRAY = (100, 100, 100, 255)


@pytest.mark.parametrize(("shader", "second_mask"), [("TTerrainXP", True), ("TTerrain", False)])
def test_bake_blends_strata_by_masks(tmp_path, shader, second_mask):
    folder = MapFolder(tmp_path)
    lower = Stratum(folder.texture("lower.dds", solid(GRAY)), 4.0)
    red = Stratum(folder.texture("red.dds", solid(RED)), 4.0)
    blue = Stratum(folder.texture("blue.dds", solid(BLUE)), 4.0)
    low = np.zeros((2, 2, 4), np.uint8)
    low[:, 0, 0] = 255
    low[:, 1, 0] = 128
    high = np.zeros((2, 2, 4), np.uint8)
    high[1, 1, 0] = 255
    surface = unlit_surface([lower, red, *[Stratum("", 4.0)] * 3, blue], (low, high), shader=shader)
    out = bake_surface(FLAT, surface, folder.files, 16, False, solid(BLUE))
    assert out[0, 0].tolist() == list(RED)
    # masks count from their middle, with either shader
    assert int(out[0, 15, 0]) == pytest.approx(100, abs=2)
    # the older one blends only the first four strata
    assert (out[15, 15, 2] == 255) == second_mask


def test_bake_uses_fallback_for_missing_lower_stratum(tmp_path):
    folder = MapFolder(tmp_path)
    surface = unlit_surface([Stratum("/env/missing.dds", 4)])
    assert (bake_surface(FLAT, surface, folder.files, 16, False, solid(BLUE)) == BLUE).all()


def test_bake_upper_stratum_blends_by_alpha(tmp_path):
    folder = MapFolder(tmp_path)
    lower = Stratum(folder.texture("lower.dds", solid(GRAY)), 4.0)
    upper = Stratum(folder.texture("upper.dds", solid((200, 200, 200, 128))), 4.0)
    surface = unlit_surface([lower] + [Stratum("", 4.0)] * 8 + [upper])
    out = bake_surface(FLAT, surface, folder.files, 16, False, solid(BLUE))
    assert int(out[5, 5, 0]) == pytest.approx(150, abs=1)


@pytest.mark.parametrize(
    ("scale", "position", "rotation", "inside"), [
        ((2.0, 0.0, 2.0), (2.0, 0.0, 2.0), 0.0, (slice(4, 8), slice(4, 8))),
        # turned a quarter about its corner: its x runs towards +z, its z towards -x
        ((2.0, 0.0, 1.0), (4.0, 0.0, 4.0), math.pi / 2, (slice(8, 12), slice(6, 8))),
    ],
)
def test_bake_albedo_decal(tmp_path, scale, position, rotation, inside):
    folder = MapFolder(tmp_path)
    lower = Stratum(folder.texture("lower.dds", solid(GRAY)), 4.0)
    decal = Decal(1, [folder.texture("decal.dds", solid(RED))], scale, position, (0, rotation, 0))
    surface = unlit_surface([lower], decals=[decal])
    out = bake_surface(FLAT, surface, folder.files, 16, True, solid(BLUE))
    expected = np.zeros((16, 16), bool)
    expected[inside] = True
    np.testing.assert_array_equal(out[:, :, 0] == 255, expected)
    assert (bake_surface(FLAT, surface, folder.files, 16, False, solid(BLUE)) == GRAY).all()


@pytest.mark.parametrize(("rotation", "brighter"), [(0.0, True), (math.pi, False)])
def test_bake_normals_decal(tmp_path, rotation, brighter):
    folder = MapFolder(tmp_path)
    lower = Stratum(folder.texture("lower.dds", solid(GRAY)), 4.0)
    # tilted towards +x: x in alpha, z in green, fully replacing the terrain's normal
    normals = folder.texture("normals.dds", solid((255, 128, 0, 204)))
    position = (4.0, 0.0, 4.0) if rotation == 0 else (6.0, 0.0, 6.0)
    decal = Decal(2, [normals], (2.0, 0.0, 2.0), position, (0, rotation, 0))
    surface = unlit_surface([lower], decals=[decal])._replace(
        sun_direction=(1, 1, 0), sun_ambience=(0, 0, 0), sun_color=(1, 1, 1),
    )
    out = bake_surface(FLAT, surface, folder.files, 16, True, solid(BLUE))
    outside, inside = out[0, 0, 0], out[10, 10, 0]
    assert int(outside) == pytest.approx(100 * 0.5 ** 0.5, abs=1)
    assert (inside > outside) == brighter


def test_relief_of_a_map_smaller_than_its_preview():
    preview = solid(GRAY, 256)
    out = bake_relief(np.zeros((129, 129), np.float32), (0, 1, 0), preview, 512)
    assert (out[..., :3] == GRAY[:3]).all()


def test_bake_stratum_repeating_far_beyond_the_map(tmp_path):
    folder = MapFolder(tmp_path)
    lower = Stratum(folder.texture("lower.dds", solid(RED)), 1e6)
    out = bake_surface(FLAT, unlit_surface([lower]), folder.files, 16, False, solid(BLUE))
    assert (out[..., :3] == RED[:3]).all()


def test_bake_with_a_one_texel_water_ramp(tmp_path):
    folder = MapFolder(tmp_path)
    lower = Stratum(folder.texture("lower.dds", solid(GRAY)), 4.0)
    ramp = folder.texture("ramp.dds", np.array([[(0, 0, 255, 255)]], np.uint8))
    water = Water(10.0, 0.0, ramp, color_lerp=(0, 0), sky_reflection=0)
    surface = unlit_surface([lower])._replace(water=water)
    out = bake_surface(FLAT, surface, folder.files, 16, False, solid(BLUE))
    assert (out[..., :3] == BLUE[:3]).all()


def test_bake_layers_stretch_the_fallback_over_a_wide_map(tmp_path):
    fallback = np.concatenate((solid(BLUE, 4)[:2], solid(RED, 4)[:2]))
    heights = np.zeros((9, 17), np.float32)
    layers = bake_layers(heights, unlit_surface([]), MapFolder(tmp_path).files, 16, fallback)
    assert layers.scales[0] == 16
    assert layers.strata[0][:, 0].tolist() == [list(BLUE), list(RED), list(RED), list(RED)]


def test_bake_covers_terrain_under_water(tmp_path):
    folder = MapFolder(tmp_path)
    lower = Stratum(folder.texture("lower.dds", solid(GRAY)), 4.0)
    # clear at the surface, opaque blue at the abyss
    ramp = np.array([[(0, 0, 255, 0), (0, 0, 255, 255)]], np.uint8)
    # without the surface's own color or reflections
    water = Water(10.0, 0.0, folder.texture("ramp.dds", ramp), color_lerp=(0, 0), sky_reflection=0)
    heights = np.tile(np.linspace(0, 16, 9, dtype=np.float32), (9, 1))
    surface = unlit_surface([lower])._replace(water=water)
    out = bake_surface(heights, surface, folder.files, 16, False, solid(BLUE))
    # nearly at the abyss
    assert out[8, 0, 2] > 240 and out[8, 0, 0] < 10
    assert out[8, 15].tolist() == list(GRAY)
    assert 100 > out[8, 5, 0] > 0


def test_bake_layers_for_the_gpu(tmp_path):
    folder = MapFolder(tmp_path)
    red = Stratum(folder.texture("red.dds", solid(RED, 8)), 4.0)
    masks = solid((10, 20, 30, 40), 2), solid((50, 60, 70, 80), 2)
    water = Water(-1.0, -10.0, "/missing/ramp.dds")
    surface = unlit_surface([Stratum("/env/missing.dds", 4.0), red], masks)._replace(water=water)
    decal = Decal(
        1, [folder.texture("decal.dds", solid((255, 0, 0, 128)))], (2, 0, 2), (0, 0, 0),
        (0, 0, 0), 300.0, 0.0,
    )
    surface = surface._replace(decals=[decal])
    layers = bake_layers(FLAT, surface, folder.files, 16, solid(BLUE))
    # the fallback stretches over the map
    assert layers.strata[0] is not None and (layers.strata[0] == BLUE).all()
    assert layers.scales[:2] == [8.0, 4.0]
    assert (layers.strata[1] == RED).all() and layers.strata[1].shape == (8, 8, 4)
    assert layers.strata[2] is None
    # the weights of missing strata are cleared
    assert layers.masks[0][0, 0].tolist() == [10, 0, 0, 0]
    assert layers.masks[1][0, 0].tolist() == [0, 0, 0, 0]
    assert layers.normals[:, 8, 8].tolist() == [128, 128]
    assert layers.mesh.step == 1 and layers.mesh.vertices.shape == (81, 3)
    assert layers.ramp is not None and len(layers.ramp) == 2
    assert layers.map_size == (8.0, 8.0)
    # decals come later
    decals = bake_decals(FLAT, surface, folder.files, 16).decals
    assert (decals.atlas[..., 0] == 255).all() and (decals.atlas[..., 3] == 128).all()
    assert decals.vertices.shape == (9, 5) and len(decals.indices) == 2 * 2 * 6
    assert decals.vertices[-1].tolist() == [2, 0, 2, 0, 0]
    side = len(decals.atlas)
    inset = [0.5 / side, 0.5 / side, 1 - 1 / side, 1 - 1 / side]
    assert decals.values.shape == (1, DECALS_PER_ROW * 3, 4)
    assert decals.values[0, :3].ravel().tolist() == pytest.approx(
        [0, 0, 2, 2, 1, 0, *inset, 300, 0],
    )


def decal_place(layer: DecalLayer, vertex: np.ndarray) -> tuple[float, float]:
    x, _, z, index, _ = vertex
    row, column = divmod(round(index), layer.values.shape[1] // 3)
    x0, z0, width, depth, cos, sin = layer.values[row, column * 3:column * 3 + 2].ravel()[:6]
    dx, dz = x - x0, z - z0
    return (dx * cos - dz * sin) / width, (dx * sin + dz * cos) / depth


def test_gpu_decals_turn_like_baked_ones(tmp_path):
    folder = MapFolder(tmp_path)
    texture = folder.texture("decal.dds", solid(RED))
    decal = Decal(1, [texture], (2, 0, 1), (4, 0, 4), (0, math.pi / 2, 0))
    surface = unlit_surface([])._replace(decals=[decal])
    layer = bake_decals(FLAT, surface, folder.files, 16).decals
    at = {(round(v[0]), round(v[2])): decal_place(layer, v) for v in layer.vertices}
    assert at[(4, 4)] == pytest.approx((0, 0), abs=1e-6)
    assert at[(4, 6)] == pytest.approx((1, 0), abs=1e-6)
    assert at[(3, 4)] == pytest.approx((0, 1), abs=1e-6)


def test_gpu_layers_water_levels(application, tmp_path):
    folder = MapFolder(tmp_path)
    surface = unlit_surface([])._replace(water=Water(8.0, 2.0, ""), shader="TTerrain")
    baked = bake_layers(FLAT, surface, folder.files, 16, solid(BLUE))
    assert (baked.masks[1] == 0).all()
    layers = GpuLayers()
    layers.set_base(gpu_base(baked))
    assert (layers.waterLevels.x(), layers.waterLevels.y()) == (8.0, 2.0)


def test_bake_adds_water_surface_color_and_sky(tmp_path):
    folder = MapFolder(tmp_path)
    lower = Stratum(folder.texture("lower.dds", solid(GRAY)), 4.0)
    clear = folder.texture("ramp.dds", np.zeros((1, 2, 4), np.uint8))
    cube = np.zeros((6, 4, 4, 4), np.uint8)
    cube[2] = (200, 0, 0, 255)
    sky = dds(4, 4, [argb(face) for face in cube], mipmaps=1)
    (folder.dir / "env" / "sky.dds").write_bytes(sky)
    surface = Water(10.0, 0.0, clear, (0, 1, 0), (0.5, 0.5), 2.5, "/maps/test/env/sky.dds")
    out = bake_surface(
        FLAT, unlit_surface([lower])._replace(water=surface), folder.files, 16,
        False, solid(BLUE),
    )
    # half the surface's green, then a fifth of the sky's red from above
    assert out[8, 8, :3].tolist() == pytest.approx([80, 142, 40], abs=1)


def test_bake_can_be_cancelled(tmp_path):
    folder = MapFolder(tmp_path)
    surface = unlit_surface([])
    assert bake_surface(FLAT, surface, folder.files, 16, False, solid(BLUE), lambda: True) is None


class FakeSource:
    def __init__(self, textures: bool = True) -> None:
        self.textures_available = textures
        self.preview = QImage(4, 4, QImage.Format.Format_RGBA8888)
        self.preview.fill(QColor("green"))
        self.baked: list[tuple[Detail, int]] = []
        self.error: Exception | None = None

    def bake(self, detail, size, cancelled):
        self.baked.append((detail, size))
        if self.error is not None:
            raise self.error
        return solid((int(detail), 0, 0, 255), 8)

    def bake_decals(self, size, cancelled):
        return None


def gpu_source(surface: Surface, folder: MapFolder) -> FakeSource:
    source = FakeSource()
    layers = bake_layers(FLAT, surface, folder.files, 16, solid(BLUE))
    source.bake = lambda detail, size, cancelled: gpu_base(layers)
    source.bake_decals = lambda size, cancelled: gpu_decals(
        bake_decals(FLAT, surface, folder.files, size),
    )
    return source


def red_decal(folder: MapFolder) -> Decal:
    return Decal(1, [folder.texture("decal.dds", solid(RED))], (4, 0, 4), (2, 0, 2), (0, 0, 0), 300)


@pytest.fixture
def shown():
    return []


def test_detail_options_bake_and_show(application, qtbot, shown):
    source = FakeSource()
    options = DetailOptions(source, shown.append, Detail.TEXTURES, 4096)
    assert options.baking
    qtbot.waitUntil(lambda: not options.baking)
    assert source.baked == [(Detail.TEXTURES, 4096)]
    assert shown[-1].pixelColor(0, 0).red() == Detail.TEXTURES
    assert options.gameLighting
    options.textureSize = 1024
    qtbot.waitUntil(lambda: not options.baking)
    assert source.baked[-1] == (Detail.TEXTURES, 1024)
    options.detail = Detail.PREVIEW
    assert not options.baking
    assert shown[-1] is source.preview
    assert not options.gameLighting
    assert len(source.baked) == 2


def test_detail_options_show_gpu_layers(application, qtbot, shown, tmp_path):
    folder = MapFolder(tmp_path)
    source = gpu_source(unlit_surface([])._replace(decals=[red_decal(folder)]), folder)
    options = DetailOptions(source, shown.append, Detail.GPU, 2048)
    # the terrain first, then its decals
    qtbot.waitUntil(lambda: options.gpuShown)
    assert options.gameLighting
    assert len(options.gpuLayers.strata) == 10
    assert options.gpuLayers.mapSize.x() == 8
    qtbot.waitUntil(lambda: not options.baking)
    assert options.gpuLayers.hasDecals
    assert not shown
    options.detail = Detail.PREVIEW
    assert not options.gpuShown
    assert options.gpuLayers.mapSize.x() == 1


def test_detail_options_drop_the_texture_for_gpu_layers(application, qtbot, shown, tmp_path):
    source = gpu_source(unlit_surface([]), MapFolder(tmp_path))
    gpu_bake = source.bake
    source.bake = lambda detail, size, cancelled: (
        gpu_bake(detail, size, cancelled) if detail == Detail.GPU else solid(RED, 8)
    )
    options = DetailOptions(source, shown.append, Detail.TEXTURES, 2048)
    qtbot.waitUntil(lambda: not options.baking)
    assert shown[-1].width() == 8
    options.detail = Detail.GPU
    qtbot.waitUntil(lambda: options.gpuShown)
    assert shown[-1] is source.preview


def test_detail_options_cancel_queued_bakes(application, qtbot, shown):
    release = threading.Event()
    bake_executor.submit(release.wait)
    source = FakeSource()
    options = DetailOptions(source, shown.append, Detail.TEXTURES, 1024)
    options.textureSize = 2048
    options.textureSize = 4096
    release.set()
    qtbot.waitUntil(lambda: not options.baking)
    assert source.baked == [(Detail.TEXTURES, 4096)]


def test_detail_options_release_memory_after_a_bake(application, qtbot, shown, mocker):
    release = mocker.patch("src.fa.maps_.terraindetail.release_freed_memory")
    options = DetailOptions(FakeSource(), shown.append, Detail.TEXTURES, 2048)
    qtbot.waitUntil(lambda: not options.baking)
    qtbot.waitUntil(lambda: release.called)


def test_detail_options_without_game_files(application, shown):
    options = DetailOptions(FakeSource(textures=False), shown.append, Detail.DECALS, 123)
    assert options.detail == Detail.RELIEF
    assert options.textureSize == 2048
    assert [entry["enabled"] for entry in options.details] == [True, True, False, False, False]
    options.detail = Detail.TEXTURES
    assert options.detail == Detail.RELIEF
    options.cancel()


def test_detail_options_failed_bake_reverts(application, qtbot, shown, caplog):
    source = FakeSource()
    source.error = ValueError("broken")
    options = DetailOptions(source, shown.append, Detail.PREVIEW, 2048)
    options.detail = Detail.RELIEF
    qtbot.waitUntil(lambda: not options.baking)
    assert options.detail == Detail.PREVIEW
    assert not shown
    assert "broken" in caplog.text


def test_viewer_renders_gpu_detail(application, qtbot, qtlog, mocker, tmp_path):
    def setting(key, default=None, type=str):
        return Detail.GPU if key == DETAIL_SETTING else default

    mocker.patch.object(config.Settings, "get", side_effect=setting)
    mocker.patch.object(config.Settings, "set")
    folder = MapFolder(tmp_path)
    lower = Stratum(folder.texture("lower.dds", solid(GRAY)), 4.0)
    surface = unlit_surface([lower])._replace(water=Water(1.0, 0.0, ""), decals=[red_decal(folder)])
    source = gpu_source(surface, folder)
    viewer = MapViewer3D(Terrain(FLAT, 1.0, (0, 1, 0)), source.preview, None, None, None, source)
    qtbot.waitUntil(lambda: viewer.detail.gpuShown and not viewer.detail.baking)
    assert viewer.detail.gpuLayers.hasDecals
    viewer.show()
    assert not viewer.grabWindow().isNull()
    assert not [record.message for record in qtlog.records]
    viewer.close()
    viewer.deleteLater()


def test_viewer_shows_terrain_after_gpu_detail(application, qtbot, mocker, tmp_path):
    def setting(key, default=None, type=str):
        return Detail.GPU if key == DETAIL_SETTING else default

    mocker.patch.object(config.Settings, "get", side_effect=setting)
    mocker.patch.object(config.Settings, "set")
    z, x = np.mgrid[0:257, 0:257]
    heights = (40 * np.sin(x / 20) * np.cos(z / 30)).astype(np.float32)
    terrain = Terrain(heights, 0.0, (0, 1, 0))
    source = map_source(MapFolder(tmp_path), mocker, terrain)
    viewer = MapViewer3D(terrain, source.preview, None, None, None, source)
    viewer.show()
    qtbot.waitUntil(lambda: viewer.detail.gpuShown and not viewer.detail.baking, timeout=20000)
    qtbot.wait(1000)
    viewer.detail.detail = Detail.TEXTURES
    qtbot.waitUntil(lambda: not viewer.detail.gpuShown and not viewer.detail.baking, timeout=20000)
    qtbot.wait(1000)
    image = image_array(viewer.grabWindow()).astype(int)
    background = np.abs(image[..., :3] - 30).sum(axis=2) < 12
    assert background.mean() < 0.85
    viewer.close()
    viewer.deleteLater()


def test_new_texture_size_fills_the_same_texture(application, qtbot, mocker):
    def setting(key, default=None, type=str):
        return Detail.TEXTURES if key == DETAIL_SETTING else default

    mocker.patch.object(config.Settings, "get", side_effect=setting)
    mocker.patch.object(config.Settings, "set")
    source = FakeSource()
    source.bake = lambda detail, size, cancelled: solid((200, 0, 0, 255), size // 256)
    viewer = MapViewer3D(Terrain(FLAT, 1.0, (0, 1, 0)), source.preview, None, None, None, source)
    qtbot.waitUntil(lambda: not viewer.detail.baking)
    texture = viewer.rootObject().property("terrainTexture")
    assert texture.size().width() == 8
    viewer.detail.textureSize = 1024
    qtbot.waitUntil(lambda: not viewer.detail.baking)
    assert viewer.rootObject().property("terrainTexture") is texture
    assert texture.size().width() == 4
    viewer.deleteLater()


def test_gpu_layers_keep_their_objects(application, tmp_path):
    folder = MapFolder(tmp_path)
    surface = unlit_surface([])._replace(decals=[red_decal(folder)])
    layers = GpuLayers()
    objects = [*layers.strata, *layers.masks, layers.geometry, layers.normalX, layers.normalZ]
    objects += [layers.ramp, layers.decalAtlas, layers.decalValues, layers.decalGeometry]
    changed = []
    layers.decalsChanged.connect(lambda: changed.append(True))
    layers.set_base(gpu_base(bake_layers(FLAT, surface, folder.files, 16, solid(BLUE))))
    assert not layers.hasDecals and layers.mapSize.x() == 8
    layers.add_decals(gpu_decals(bake_decals(FLAT, surface, folder.files, 16)))
    assert changed and layers.hasDecals
    assert layers.decalAtlas.size().width() > 1
    assert layers.decalValues.size().width() == DECALS_PER_ROW * 3
    after = [*layers.strata, *layers.masks, layers.geometry, layers.normalX, layers.normalZ]
    after += [layers.ramp, layers.decalAtlas, layers.decalValues, layers.decalGeometry]
    assert all(new is old for new, old in zip(after, objects))
    layers.set_base(None)
    assert not layers.hasDecals and layers.mapSize.x() == 1


def map_source(folder: MapFolder, mocker, terrain: Terrain | None = None) -> TerrainSource:
    archive = folder.dir.parent / "env.scd"
    zipfile.ZipFile(archive, "w").close()
    mocker.patch("src.fa.maps_.terraindetail.game_archives", return_value=[str(archive)])
    strata = [(folder.texture("lower.dds", solid(GRAY)), 4.0)] + [("", 4.0)] * 9
    scmap = folder.dir / "test.scmap"
    scmap.write_bytes(scmap_bytes(60, strata, [red_decal(folder)], (solid(RED, 2),) * 2, False))
    return TerrainSource(str(scmap), terrain or Terrain(FLAT, 1.0, (0, 1, 0)))


@pytest.mark.parametrize(
    ("archives", "available"),
    [([], False), (["/faf/env.nx2"], False), (["/faf/env.nx2", "/game/env.SCD"], True)],
)
def test_terrain_source_needs_the_games_archives(tmp_path, mocker, archives, available):
    folder = MapFolder(tmp_path)
    map_source(folder, mocker)
    mocker.patch("src.fa.maps_.terraindetail.game_archives", return_value=archives)
    source = TerrainSource(str(folder.dir / "test.scmap"), Terrain(FLAT, None, (0, 1, 0)))
    assert source.textures_available == available


def test_terrain_source_decodes_each_texture_once(tmp_path, mocker):
    source = map_source(MapFolder(tmp_path), mocker)
    decode = mocker.patch.object(surfacebake, "decode_dds", wraps=surfacebake.decode_dds)
    source.bake(Detail.DECALS, 16, lambda: False)
    assert decode.call_count == 2
    source.bake(Detail.TEXTURES, 16, lambda: False)
    assert decode.call_count == 2


def shown_at(options: DetailOptions, detail: Detail) -> Callable[[], bool]:
    return lambda: options.detail == detail and not options.baking


def test_closed_view_frees_its_textures(application, qtbot, mocker, tmp_path):
    def setting(key, default=None, type=str):
        return Detail.DECALS if key == DETAIL_SETTING else default

    mocker.patch.object(config.Settings, "get", side_effect=setting)
    mocker.patch.object(config.Settings, "set")
    release = mocker.patch("src.fa.maps_.viewer3d.release_freed_memory")
    source = map_source(MapFolder(tmp_path), mocker)
    viewer = MapViewer3D(Terrain(FLAT, 1.0, (0, 1, 0)), source.preview, None, None, None, source)
    qtbot.waitUntil(shown_at(viewer.detail, Detail.DECALS))
    alive = weakref.ref(source)
    del source
    viewer.close()
    viewer.deleteLater()
    del viewer
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    gc.collect()
    assert alive() is None
    qtbot.waitUntil(lambda: release.called)
