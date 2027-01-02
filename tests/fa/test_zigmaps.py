import math

import numpy as np
import pytest

from src.fa.maps_ import dds
from src.fa.maps_ import surfacebake
from src.fa.maps_.native import zigmaps
from src.fa.maps_.scmap import Decal
from src.fa.maps_.scmap import Stratum
from src.fa.maps_.scmap import Surface
from src.fa.maps_.scmap import Water
from src.fa.maps_.surfacebake import bake_decals
from src.fa.maps_.surfacebake import bake_layers
from src.fa.maps_.surfacebake import bake_relief
from src.fa.maps_.surfacebake import bake_surface
from tests.fa.test_maptextures import MapFolder
from tests.fa.test_maptextures import argb
from tests.fa.test_maptextures import dds as dds_file

pytestmark = pytest.mark.skipif(zigmaps is None, reason="Zig map module not built")

SIZE = 128


def both(monkeypatch, make):
    """What make gives with numpy, then with Zig."""
    results = []
    for module in (None, zigmaps):
        monkeypatch.setattr(surfacebake, "zigmaps", module)
        monkeypatch.setattr(dds, "zigmaps", module)
        results.append(make())
    return results


def assert_close(numpy_pixels, zig_pixels):
    difference = np.abs(numpy_pixels.astype(int) - zig_pixels.astype(int))
    assert difference.max() <= 2
    assert (difference > 1).mean() < 0.001


@pytest.mark.parametrize("fourcc", [b"DXT1", b"DXT3", b"DXT5"])
def test_decode_bc_like_numpy(monkeypatch, fourcc):
    blocks = 16 * 8 // 16
    size = 8 if fourcc == b"DXT1" else 16
    body = np.random.default_rng(1).integers(0, 256, blocks * size, np.uint8).tobytes()
    data = dds_file(16, 8, [body], fourcc)
    numpy_pixels, zig_pixels = both(monkeypatch, lambda: dds.decode_dds(data))
    assert np.array_equal(numpy_pixels, zig_pixels)


@pytest.fixture
def busy_map(tmp_path):
    """Hills under water, all strata, decals of both kinds turned every way, and lighting."""
    random = np.random.default_rng(7)
    folder = MapFolder(tmp_path)

    def texture(name, size):
        return folder.texture(name, random.integers(0, 256, (size, size, 4), np.uint8))

    strata = [Stratum(texture(f"stratum{i}.dds", 16), 2.0 + i) for i in range(10)]
    strata[3] = Stratum("/env/missing.dds", 4.0)
    masks = tuple(random.integers(0, 256, (32, 32, 4), np.uint8) for _ in range(2))
    decals = [
        Decal(
            kind, [texture(f"decal{i}.dds", 32)], (6 + i % 5, 0, 4 + i % 3),
            (i * 7 % 60 - 4, 0, i * 11 % 60 - 4), (0, i * 0.7, 0), 200.0, 10.0,
        )
        for i in range(12)
        for kind in (1, 2)
    ]
    ramp = folder.texture("ramp.dds", random.integers(0, 256, (1, 8, 4), np.uint8))
    sky = dds_file(4, 4, [argb(face) for face in random.integers(0, 256, (6, 4, 4, 4))], mipmaps=1)
    (folder.dir / "env" / "sky.dds").write_bytes(sky)
    water = Water(15.0, 2.0, ramp, (0.1, 0.6, 1.2), (0.05, 0.2), 1.0, "/maps/test/env/sky.dds")
    surface = Surface(
        "TTerrainXP", 1.4, (0.4, 0.8, -0.3), (0.2, 0.25, 0.3), (1.1, 1.0, 0.9),
        (0.3, 0.2, 0.4), strata, decals, masks, water,
    )
    xs = np.linspace(0, 4 * math.pi, 65, dtype=np.float32)
    heights = 15 + 12 * np.sin(xs)[None, :] * np.cos(xs * 0.7)[:, None]
    return heights.astype(np.float32), surface, folder


def test_bake_surface_like_numpy(monkeypatch, busy_map):
    heights, surface, folder = busy_map
    fallback = np.zeros((4, 4, 4), np.uint8)
    numpy_pixels, zig_pixels = both(
        monkeypatch, lambda: bake_surface(heights, surface, folder.files, SIZE, True, fallback),
    )
    assert_close(numpy_pixels, zig_pixels)


def test_gpu_layers_like_numpy(monkeypatch, busy_map):
    heights, surface, folder = busy_map
    fallback = np.zeros((4, 4, 4), np.uint8)
    numpy_layers, zig_layers = both(
        monkeypatch, lambda: bake_layers(heights, surface, folder.files, SIZE, fallback),
    )
    assert_close(numpy_layers.normals, zig_layers.normals)
    numpy_bake, zig_bake = both(
        monkeypatch, lambda: bake_decals(heights, surface, folder.files, SIZE),
    )
    assert_close(numpy_bake.normals, zig_bake.normals)
    numpy_decals, zig_decals = numpy_bake.decals, zig_bake.decals
    assert np.array_equal(numpy_decals.atlas, zig_decals.atlas)
    assert np.array_equal(numpy_decals.indices, zig_decals.indices)
    assert np.allclose(numpy_decals.vertices, zig_decals.vertices, atol=1e-4)


def test_relief_like_numpy(monkeypatch, busy_map):
    heights, _, _ = busy_map
    preview = np.random.default_rng(3).integers(0, 256, (32, 32, 4), np.uint8)
    numpy_pixels, zig_pixels = both(
        monkeypatch, lambda: bake_relief(heights, (0.5, 0.7, 0.2), preview, SIZE),
    )
    assert_close(numpy_pixels, zig_pixels)
