import logging
import math
from collections.abc import Callable
from collections.abc import Sequence
from enum import IntEnum
from typing import NamedTuple

lazy import numpy as np

from src.fa.maps_.dds import decode_dds
from src.fa.maps_.gamefiles import GameFiles
from src.fa.maps_.native import zigmaps
from src.fa.maps_.scmap import ALBEDO_DECAL
from src.fa.maps_.scmap import NORMALS_DECAL
from src.fa.maps_.scmap import Decal
from src.fa.maps_.scmap import Surface
from src.fa.maps_.scmap import Water
from src.fa.maps_.terrainmesh import DECAL_VERTEX_FLOATS
from src.fa.maps_.terrainmesh import FINE_GRID_SIZE
from src.fa.maps_.terrainmesh import TerrainMesh
from src.fa.maps_.terrainmesh import grid_step
from src.fa.maps_.terrainmesh import grid_triangles
from src.fa.maps_.terrainmesh import terrain_mesh

logger = logging.getLogger(__name__)

CHUNK_ROWS = 256
# how much of the relief shading stays in shadow, so dividing by it stays sane
RELIEF_AMBIENT = 0.35
MIN_NORMAL_UP = 0.2
# RGBA from the water surface to the abyss, if the map's ramp texture is missing
FALLBACK_WATER_RAMP = ((0, 255, 255, 0), (0, 0, 24, 255))
WATER_RAMP_WIDTH = 1024
FALLBACK_SKY = (80, 100, 150)
CUBEMAP_UP = 2
SKY_FRESNEL = 0.08
# the largest mipmap level of strata given to the GPU
GPU_STRATUM_SIZE = 1024
DECAL_TILE_SIZE = 512
MIN_DECAL_TILE_SIZE = 64
MAX_DECAL_ATLAS_SIZE = 4096
DECAL_FLOATS = 12
DECALS_PER_ROW = 512


class Detail(IntEnum):
    PREVIEW = 0
    RELIEF = 1
    TEXTURES = 2
    DECALS = 3
    GPU = 4


class _Axis(NamedTuple):
    low: np.ndarray
    high: np.ndarray
    weight: np.ndarray

    def part(self, index: slice) -> _Axis:
        return _Axis(self.low[index], self.high[index], self.weight[index])


def texture_shape(heights: np.ndarray, size: int) -> tuple[int, int]:
    rows, cols = heights.shape[0] - 1, heights.shape[1] - 1
    scale = size / max(rows, cols)
    return max(1, round(rows * scale)), max(1, round(cols * scale))


def _axis(count_out: int, count_in: int, centered: bool) -> _Axis:
    """Where count_out pixels across the map sample an array of count_in values across it."""
    position = (np.arange(count_out) + 0.5) / count_out
    source = position * count_in - 0.5 if centered else position * (count_in - 1)
    source = np.clip(source, 0, count_in - 1)
    low = np.floor(source).astype(np.intp)
    return _Axis(low, np.minimum(low + 1, count_in - 1), (source - low).astype(np.float32))


def _resample(array: np.ndarray, rows: _Axis, cols: _Axis) -> np.ndarray:
    top = array[rows.low].astype(np.float32)
    mixed = top + (array[rows.high] - top) * rows.weight[:, None, None]
    left = mixed[:, cols.low]
    return left + (mixed[:, cols.high] - left) * cols.weight[None, :, None]


def _slopes(heights: np.ndarray) -> np.ndarray:
    """Normals as (x, z) for a y of 1 at heightmap corners."""
    dz, dx = np.gradient(heights)
    return np.dstack((-dx, -dz)).astype(np.float32)


def _shade(slopes: np.ndarray, sun: tuple[float, float, float]) -> np.ndarray:
    x, y, z = sun
    length = math.sqrt(x * x + y * y + z * z) or 1.0
    dot = (slopes[..., 0] * x + y + slopes[..., 1] * z) / length
    return np.maximum(dot / np.sqrt(1 + (slopes ** 2).sum(axis=2)), 0)


def _box_downsample(array: np.ndarray, rows: int, cols: int) -> np.ndarray:
    row_edges = np.linspace(0, array.shape[0], rows + 1).astype(np.intp)
    col_edges = np.linspace(0, array.shape[1], cols + 1).astype(np.intp)
    summed = np.add.reduceat(np.add.reduceat(array, row_edges[:-1], axis=0), col_edges[:-1], axis=1)
    counts = np.outer(np.diff(row_edges), np.diff(col_edges))[..., None]
    return summed / counts


def bake_relief(
    heights: np.ndarray,
    sun: tuple[float, float, float],
    preview: np.ndarray,
    size: int,
) -> np.ndarray:
    """The preview with the relief its resolution misses, shaded like the map's sun."""
    rows, cols = texture_shape(heights, size)
    slopes = _slopes(heights)
    cells = slopes[:-1, :-1]
    if preview.shape[0] > cells.shape[0] or preview.shape[1] > cells.shape[1]:
        coarse = _resample(
            cells,
            _axis(preview.shape[0], cells.shape[0], True),
            _axis(preview.shape[1], cells.shape[1], True),
        )
    else:
        coarse = _box_downsample(cells, *preview.shape[:2])
    if zigmaps is not None:
        out = np.empty((rows, cols, 4), np.uint8)
        zigmaps.relief(
            out, cols, slopes, slopes.shape[1], np.ascontiguousarray(coarse, np.float32),
            coarse.shape[1], np.ascontiguousarray(preview, np.uint8), preview.shape[1], *sun,
        )
        return out
    out_cols = _axis(cols, heights.shape[1], False)
    preview_cols = _axis(cols, preview.shape[1], True)
    all_rows = _axis(rows, heights.shape[0], False)
    preview_rows = _axis(rows, preview.shape[0], True)
    out = np.empty((rows, cols, 4), np.uint8)
    out[..., 3] = 255
    for start in range(0, rows, CHUNK_ROWS):
        chunk = slice(start, start + CHUNK_ROWS)
        fine = _shade(_resample(slopes, all_rows.part(chunk), out_cols), sun)
        rough = _shade(_resample(coarse, preview_rows.part(chunk), preview_cols), sun)
        ratio = (RELIEF_AMBIENT + (1 - RELIEF_AMBIENT) * fine) / (
            RELIEF_AMBIENT + (1 - RELIEF_AMBIENT) * rough
        )
        color = _resample(preview[..., :3], preview_rows.part(chunk), preview_cols)
        out[chunk, :, :3] = _to_bytes(color * ratio[..., None])
    return out


type TextureCache = dict[tuple[str, int, int, int], np.ndarray | None]


class _Textures:
    def __init__(self, files: GameFiles, cache: TextureCache | None) -> None:
        self._files = files
        self._cache = {} if cache is None else cache

    def get(self, path: str, width: float, height: float, face: int = 0) -> np.ndarray | None:
        """RGBA bytes of the smallest mipmap level of at least width by height pixels."""
        width, height = _power_of_two(width), _power_of_two(height)
        key = path.lower(), width, height, face
        if key not in self._cache:
            self._cache[key] = self._decode(path, width, height, face)
        return self._cache[key]

    def _decode(self, path: str, width: int, height: int, face: int) -> np.ndarray | None:
        if not path or (data := self._files.read(path)) is None:
            if path:
                logger.debug("Map texture %s not found", path)
            return None
        try:
            return decode_dds(data, (width, height), face)
        except ValueError as e:
            logger.warning("Could not decode map texture %s: %s", path, e)
            return None


def _power_of_two(value: float) -> int:
    return 1 << max(0, math.ceil(math.log2(max(value, 1))))


def _tile(texture: np.ndarray, size: int, used: int | None = None) -> np.ndarray:
    rows, cols = texture.shape[:2]
    part = slice(0, used)
    return _resample(
        texture, _axis(size, rows, True).part(part), _axis(size, cols, True).part(part),
    )


def bake_surface(
    heights: np.ndarray,
    surface: Surface,
    files: GameFiles,
    size: int,
    decals: bool,
    fallback: np.ndarray,
    cancelled: Callable[[], bool] = lambda: False,
    cache: TextureCache | None = None,
) -> np.ndarray | None:
    """
    The terrain's texture layers with the game's lighting, optionally with decals,
    or None if cancelled. fallback stands in for a missing lowest layer.
    """
    rows, cols = texture_shape(heights, size)
    pixels_per_unit = cols / (heights.shape[1] - 1)
    textures = _Textures(files, cache)
    tiles = []
    for stratum in surface.strata:
        repeat = max(1, round(stratum.scale * pixels_per_unit))
        texture = textures.get(stratum.albedo, repeat, repeat)
        used = min(repeat, max(rows, cols))
        tiles.append(None if texture is None else _tile(texture, repeat, used))

    # the older shader blends only the first four strata
    masks_used = surface.masks if _is_xp(surface) else surface.masks[:1]
    if zigmaps is not None:
        albedo = _zig_strata(rows, cols, tiles, masks_used, fallback)
    else:
        albedo = _blend_strata(rows, cols, tiles, masks_used, fallback, cancelled)
    if albedo is None or cancelled():
        return None

    kinds = (ALBEDO_DECAL, NORMALS_DECAL) if decals else ()
    details = _bake_details(heights, surface, textures, rows, cols, kinds, cancelled)
    if details is None:
        return None
    overlay, slopes, water_colors = details
    out = np.empty((rows, cols, 4), np.uint8)
    if zigmaps is not None:
        lighting = np.array(
            (
                surface.lighting_multiplier, *surface.sun_direction, *surface.sun_color,
                *surface.sun_ambience, *surface.shadow_color,
            ), np.float32,
        )
        zigmaps.light_surface(
            out, cols, albedo, np.empty(0, np.uint8) if overlay is None else overlay, slopes,
            np.ascontiguousarray(heights, np.float32), heights.shape[1], lighting,
            *_zig_water(surface.water, *(water_colors or ())),
        )
        return out
    out[..., 3] = 255
    multiplier = surface.lighting_multiplier
    sun_color = np.array(surface.sun_color, np.float32)
    ambience = np.array(surface.sun_ambience, np.float32)
    shadow = np.array(surface.shadow_color, np.float32)
    height_rows = _axis(rows, heights.shape[0], False)
    height_cols = _axis(cols, heights.shape[1], False)
    for start in range(0, rows, CHUNK_ROWS):
        chunk = slice(start, start + CHUNK_ROWS)
        color = albedo[chunk].astype(np.float32)
        if overlay is not None:
            # decals are premultiplied by how much they cover
            color *= 1 - overlay[chunk, :, 3:] / 255
            color += overlay[chunk, :, :3]
        light = _shade(slopes[chunk], surface.sun_direction)[..., None] * sun_color + ambience
        light = multiplier * light + shadow * (1 - light)
        color *= light
        if surface.water is not None and water_colors is not None:
            heights_chunk = _resample(heights[..., None], height_rows.part(chunk), height_cols)
            under, depth = _water_depth(heights_chunk[..., 0], surface.water)
            if under.any():
                water_color = _under_water(color[under], depth[under], surface.water, *water_colors)
                color[under] = water_color
        out[chunk, :, :3] = _to_bytes(color)
    return out


def _zig_strata(
    rows: int,
    cols: int,
    tiles: list[np.ndarray | None],
    masks: tuple[np.ndarray, ...],
    fallback: np.ndarray,
) -> np.ndarray:
    albedo = np.empty((rows, cols, 3), np.uint8)
    empty = np.empty(0, np.float32)
    tiles = tuple(np.ascontiguousarray(empty if tile is None else tile) for tile in tiles)
    masks = [np.ascontiguousarray(mask) for mask in masks] + [np.empty((0, 0, 4), np.uint8)]
    zigmaps.blend_strata(
        albedo, cols, tiles, masks[0], masks[0].shape[1], masks[1], masks[1].shape[1],
        np.ascontiguousarray(fallback, np.uint8), fallback.shape[1],
    )
    return albedo


def _zig_water(
    water: Water | None,
    ramp: np.ndarray | Sequence = (),
    sky: Sequence[float] = (0, 0, 0),
) -> tuple[np.ndarray, np.ndarray]:
    if water is None:
        return np.empty(0, np.float32), np.empty(0, np.float32)
    values = (
        water.elevation, water.abyss_elevation, *water.surface_color, *water.color_lerp, *sky,
        sky_amount(water),
    )
    return np.array(values, np.float32), np.ascontiguousarray(ramp, np.float32)


def _blend_strata(
    rows: int,
    cols: int,
    tiles: list[np.ndarray | None],
    masks_used: tuple[np.ndarray, ...],
    fallback: np.ndarray,
    cancelled: Callable[[], bool],
) -> np.ndarray | None:
    mask_rows = [_axis(rows, mask.shape[0], True) for mask in masks_used]
    mask_cols = [_axis(cols, mask.shape[1], True) for mask in masks_used]
    fallback_rows = _axis(rows, fallback.shape[0], True)
    fallback_cols = _axis(cols, fallback.shape[1], True)
    xs = np.arange(cols)
    albedo = np.empty((rows, cols, 3), np.uint8)
    for start in range(0, rows, CHUNK_ROWS):
        if cancelled():
            return None
        chunk = slice(start, start + CHUNK_ROWS)
        ys = np.arange(rows)[chunk]

        def sample(tile: np.ndarray) -> np.ndarray:
            return tile[ys % len(tile)][:, xs % tile.shape[1]]

        if tiles[0] is not None:
            color = sample(tiles[0])[..., :3]
        else:
            color = _resample(fallback[..., :3], fallback_rows.part(chunk), fallback_cols)
        masks = np.concatenate(
            [
                _resample(mask, mask_rows[i].part(chunk), mask_cols[i]) / 255
                for i, mask in enumerate(masks_used)
            ], axis=2,
        )
        np.clip(masks * 2 - 1, 0, 1, out=masks)
        for layer, tile in enumerate(tiles[1:1 + masks.shape[2]]):
            if tile is not None:
                _blend(color, sample(tile)[..., :3], masks[..., layer:layer + 1])
        if tiles[-1] is not None:
            upper = sample(tiles[-1])
            _blend(color, upper[..., :3], upper[..., 3:] / 255)
        albedo[chunk] = _to_bytes(color)
    return albedo


class DecalLayer(NamedTuple):
    """The colour decals' textures in one atlas, and a mesh of the terrain under each."""
    atlas: np.ndarray
    values: np.ndarray
    vertices: np.ndarray
    indices: np.ndarray


class SurfaceLayers(NamedTuple):
    """What the GPU blends the terrain from, as RGBA arrays."""
    # full sized textures of the strata, None if missing, with how many units each repeats
    strata: list[np.ndarray | None]
    scales: list[float]
    # with the weights of missing or unused strata cleared
    masks: tuple[np.ndarray, np.ndarray]
    mesh: TerrainMesh
    normals: np.ndarray
    ramp: np.ndarray | None
    sky: tuple[float, float, float]
    surface: Surface
    # width and height in game units
    map_size: tuple[float, float]


def bake_layers(
    heights: np.ndarray,
    surface: Surface,
    files: GameFiles,
    size: int,
    fallback: np.ndarray,
    cancelled: Callable[[], bool] = lambda: False,
    cache: TextureCache | None = None,
) -> SurfaceLayers | None:
    """
    The strata at full resolution and normals at size, without decals, see bake_decals,
    or None if cancelled. fallback, stretched over the map, stands in for a missing lowest layer.
    """
    rows, cols = texture_shape(heights, size)
    textures = _Textures(files, cache)
    strata: list[np.ndarray | None] = []
    for stratum in surface.strata:
        texture = textures.get(stratum.albedo, GPU_STRATUM_SIZE, GPU_STRATUM_SIZE)
        strata.append(texture)
    scales = [stratum.scale for stratum in surface.strata]
    if strata[0] is None:
        strata[0], scales[0] = _fallback_layer(fallback, heights.shape[1] - 1, heights.shape[0] - 1)
    masks = surface.masks[0].copy(), surface.masks[1].copy()
    if not _is_xp(surface):
        masks[1][:] = 0
    for i, texture in enumerate(strata[1:9]):
        if texture is None:
            masks[i // 4][..., i % 4] = 0

    details = _bake_details(heights, surface, textures, rows, cols, (), cancelled)
    if details is None:
        return None
    _, slopes, water_colors = details
    normals = _encode_normals(slopes)
    map_size = float(heights.shape[1] - 1), float(heights.shape[0] - 1)
    ramp, sky = water_colors if water_colors is not None else (None, np.zeros(3, np.float32))
    return SurfaceLayers(
        strata, scales, masks, terrain_mesh(heights, FINE_GRID_SIZE, lit=False), normals, ramp,
        tuple(sky.tolist()), surface, map_size,
    )


def _fallback_layer(fallback: np.ndarray, width: int, height: int) -> tuple[np.ndarray, float]:
    side = max(width, height)
    if width == height:
        return fallback, float(side)
    size = max(fallback.shape[:2])
    rows, cols = max(1, round(size * height / side)), max(1, round(size * width / side))
    down, across = _axis(rows, fallback.shape[0], True), _axis(cols, fallback.shape[1], True)
    stretched = _to_bytes(_resample(fallback, down, across)).astype(np.uint8)
    padding = ((0, size - rows), (0, size - cols), (0, 0))
    return np.pad(stretched, padding, mode="edge"), float(side)


class DecalBake(NamedTuple):
    normals: np.ndarray
    decals: DecalLayer | None


def bake_decals(
    heights: np.ndarray,
    surface: Surface,
    files: GameFiles,
    size: int,
    cancelled: Callable[[], bool] = lambda: False,
    cache: TextureCache | None = None,
) -> DecalBake | None:
    """The decals to go with bake_layers, or None if cancelled."""
    rows, cols = texture_shape(heights, size)
    textures = _Textures(files, cache)
    details = _bake_details(heights, surface, textures, rows, cols, (NORMALS_DECAL,), cancelled)
    if details is None:
        return None
    decals = _decal_layer(surface, textures, heights, grid_step(heights, FINE_GRID_SIZE))
    if cancelled():
        return None
    return DecalBake(_encode_normals(details[1]), decals)


def _encode_normals(slopes: np.ndarray) -> np.ndarray:
    rows, cols = slopes.shape[:2]
    normals = np.empty((2, rows, cols), np.uint8)
    if zigmaps is not None:
        zigmaps.encode_normals(normals, cols, slopes)
        return normals
    for start in range(0, rows, CHUNK_ROWS):
        chunk = slice(start, start + CHUNK_ROWS)
        part = slopes[chunk]
        length = np.sqrt(1 + (part ** 2).sum(axis=2))[..., None]
        normals[:, chunk] = np.moveaxis(_to_bytes(part / length * 127.5 + 127.5), 2, 0)
    return normals


def _decal_layer(
    surface: Surface,
    textures: _Textures,
    heights: np.ndarray,
    step: int,
) -> DecalLayer | None:
    """
    The colour decals, each over the vertices of the terrain mesh under it, so that
    they lie exactly on it, in the order they are drawn.
    """
    decals = [
        decal for decal in surface.decals
        if decal.kind == ALBEDO_DECAL and decal.textures and decal.scale[0] > 0
        and decal.scale[2] > 0
    ]
    paths = list(dict.fromkeys(decal.textures[0].lower() for decal in decals))
    if not paths:
        return None
    per_row = math.ceil(math.sqrt(len(paths)))
    tile = DECAL_TILE_SIZE
    while tile > MIN_DECAL_TILE_SIZE and per_row * tile > MAX_DECAL_ATLAS_SIZE:
        tile //= 2
    side = per_row * tile
    atlas = np.zeros((math.ceil(len(paths) / per_row) * tile, side, 4), np.uint8)
    rects = {}
    for i, path in enumerate(paths):
        if (texture := textures.get(path, tile, tile)) is None:
            continue
        top, left = i // per_row * tile, i % per_row * tile
        if texture.shape[:2] != (tile, tile):
            texture = _to_bytes(_tile(texture, tile))
        atlas[top:top + tile, left:left + tile] = texture
        # inset by half a texel, so a tile's edge doesn't take its neighbour's
        height = len(atlas)
        rects[path] = (
            (left + 0.5) / side, (top + 0.5) / height, (tile - 1) / side, (tile - 1) / height,
        )

    placed = [
        (decal, rect) for decal in decals
        if (rect := rects.get(decal.textures[0].lower())) is not None
    ]
    values = np.array(
        [
            (*_decal_frame(decal)[:6], *rect, decal.cut_off, decal.near_cut_off)
            for decal, rect in placed
        ],
        np.float32,
    ).reshape(-1, DECAL_FLOATS)
    table = np.zeros((math.ceil(len(values) / DECALS_PER_ROW) * DECALS_PER_ROW, 3, 4), np.float32)
    table.reshape(-1, DECAL_FLOATS)[:len(values)] = values
    table = table.reshape(-1, DECALS_PER_ROW * 3, 4)

    grid = heights[::step, ::step]
    rows, cols = grid.shape
    if zigmaps is not None:
        vertex_bytes, index_bytes = zigmaps.decal_mesh(
            np.ascontiguousarray(grid, np.float32), cols, step, values,
        )
        if not index_bytes:
            return None
        vertices = np.frombuffer(vertex_bytes, np.float32).reshape(-1, DECAL_VERTEX_FLOATS)
        return DecalLayer(atlas, table, vertices, np.frombuffer(index_bytes, np.uint32))
    vertices, indices, count = [], [], 0
    for index, (decal, _) in enumerate(placed):
        frame = _decal_frame(decal)
        left, top, right, bottom = (value / step for value in frame.bounds)
        i0, i1 = max(0, math.floor(left)), min(cols - 1, math.ceil(right))
        j0, j1 = max(0, math.floor(top)), min(rows - 1, math.ceil(bottom))
        if i0 >= i1 or j0 >= j1:
            continue
        xs = np.arange(i0, i1 + 1, dtype=np.float32) * step
        zs = np.arange(j0, j1 + 1, dtype=np.float32) * step
        local_x, local_z = frame.local(xs, zs)
        u, v = local_x / frame.width, local_z / frame.depth
        # only the cells it covers part of: where its place at their corners spans its own
        cells = (
            (_cell_corners(u, np.minimum) < 1) & (_cell_corners(u, np.maximum) > 0)
            & (_cell_corners(v, np.minimum) < 1) & (_cell_corners(v, np.maximum) > 0)
        )
        if not cells.any():
            continue
        shape = u.shape
        triangles = grid_triangles(*shape).reshape(*cells.shape, 6)[cells].ravel()
        used = np.unique(triangles)
        remap = np.zeros(u.size, np.uint32)
        remap[used] = np.arange(count, count + len(used), dtype=np.uint32)
        vertices.append(
            np.column_stack((
                np.broadcast_to(xs[None, :], shape).ravel()[used],
                grid[j0:j1 + 1, i0:i1 + 1].ravel()[used],
                np.broadcast_to(zs[:, None], shape).ravel()[used],
                np.full(len(used), index),
                np.zeros(len(used)),
            )).astype(np.float32),
        )
        indices.append(remap[triangles])
        count += len(used)
    if not vertices:
        return None
    return DecalLayer(atlas, table, np.concatenate(vertices), np.concatenate(indices))


def _cell_corners(values: np.ndarray, reduce: np.ufunc) -> np.ndarray:
    """reduce of the values at each grid cell's four corners."""
    return reduce(
        reduce(values[:-1, :-1], values[:-1, 1:]), reduce(values[1:, :-1], values[1:, 1:]),
    )


def _is_xp(surface: Surface) -> bool:
    return "xp" in surface.shader.lower()


def _bake_details(
    heights: np.ndarray,
    surface: Surface,
    textures: _Textures,
    rows: int,
    cols: int,
    kinds: tuple[int, ...],
    cancelled: Callable[[], bool],
) -> tuple[np.ndarray | None, np.ndarray, tuple[np.ndarray, np.ndarray] | None] | None:
    """
    Colour decals premultiplied by coverage if among kinds, normals as slopes with
    normals decals if among kinds, and the water's ramp and what it reflects.
    """
    pixels_per_unit = cols / (heights.shape[1] - 1)
    corner_slopes = _slopes(heights)
    slopes = np.empty((rows, cols, 2), np.float32)
    if zigmaps is not None:
        zigmaps.resample(slopes, rows, cols, corner_slopes, corner_slopes.shape[1], 2, False)
    else:
        slope_rows = _axis(rows, heights.shape[0], False)
        slope_cols = _axis(cols, heights.shape[1], False)
        for start in range(0, rows, CHUNK_ROWS):
            chunk = slice(start, start + CHUNK_ROWS)
            slopes[chunk] = _resample(corner_slopes, slope_rows.part(chunk), slope_cols)
    overlay = np.zeros((rows, cols, 4), np.uint8) if ALBEDO_DECAL in kinds else None
    for decal in surface.decals:
        if cancelled():
            return None
        if decal.kind in kinds and decal.textures:
            _draw_decal(decal, textures, overlay, slopes, pixels_per_unit)
    if (water := surface.water) is None:
        return overlay, slopes, None
    texture = textures.get(water.ramp, WATER_RAMP_WIDTH, 1)
    ramp = np.array(FALLBACK_WATER_RAMP if texture is None else texture[0], np.float32)
    cube = textures.get(water.cubemap, 16, 16, CUBEMAP_UP)
    sky = np.array(FALLBACK_SKY, np.float32) if cube is None else cube[..., :3].mean(axis=(0, 1))
    return overlay, slopes, (ramp, sky)


def sky_amount(water: Water) -> float:
    # the game's default of 1.5 is too high, it counts as 1
    amount = 1.0 if water.sky_reflection == 1.5 else water.sky_reflection
    return min(max(SKY_FRESNEL * amount, 0.0), 1.0)


def _under_water(
    color: np.ndarray,
    depth: np.ndarray,
    water: Water,
    ramp: np.ndarray,
    sky: np.ndarray,
) -> np.ndarray:
    """
    Terrain colors under water as the game shows them from above: tinted by the
    ramp for their depth, then the surface's own color and its sky reflection.
    """
    texel = _sample_ramp(ramp, depth)
    color = color + (texel[:, :3] - color) * (texel[:, 3:] / 255)
    surface = np.array(water.surface_color, np.float32) * 255
    color += (surface - color) * np.clip(depth, *water.color_lerp)[:, None]
    color += (sky - color) * sky_amount(water)
    return color


def _water_depth(heights: np.ndarray, water: Water) -> tuple[np.ndarray, np.ndarray]:
    """Where the terrain is under water and how deep, from the surface (0) to the abyss (1)."""
    span = max(water.elevation - water.abyss_elevation, 1e-3)
    return heights < water.elevation, np.clip((water.elevation - heights) / span, 0, 1)


def _sample_ramp(ramp: np.ndarray, depth: np.ndarray) -> np.ndarray:
    position = depth * (len(ramp) - 1)
    low = position.astype(np.intp)
    high = np.minimum(low + 1, len(ramp) - 1)
    return ramp[low] + (ramp[high] - ramp[low]) * (position - low)[:, None]


def _to_bytes(values: np.ndarray) -> np.ndarray:
    """Rounded and clipped to the byte range, in place."""
    values += 0.5
    return np.clip(values, 0, 255, out=values)


def _blend(color: np.ndarray, layer: np.ndarray, weight: np.ndarray) -> None:
    """color = lerp(color, layer, weight), in place, layer is overwritten."""
    layer -= color
    layer *= weight
    color += layer


class _DecalFrame(NamedTuple):
    x0: float
    z0: float
    width: float
    depth: float
    cos: float
    sin: float
    bounds: tuple[float, float, float, float]

    def local(self, xs: np.ndarray, zs: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """The decal's own (x, z) of world points xs along a row and zs along a column."""
        dx, dz = xs[None, :] - self.x0, zs[:, None] - self.z0
        return dx * self.cos - dz * self.sin, dx * self.sin + dz * self.cos


def _decal_frame(decal: Decal) -> _DecalFrame:
    width, _, depth = decal.scale
    x0, _, z0 = decal.position
    angle = -decal.rotation[1]
    cos, sin = math.cos(angle), math.sin(angle)
    corners = [
        (x0 + x * cos + z * sin, z0 - x * sin + z * cos) for x in (0, width) for z in (0, depth)
    ]
    xs, zs = [x for x, _ in corners], [z for _, z in corners]
    return _DecalFrame(x0, z0, width, depth, cos, sin, (min(xs), min(zs), max(xs), max(zs)))


def _draw_decal(
    decal: Decal,
    textures: _Textures,
    overlay: np.ndarray | None,
    slopes: np.ndarray,
    pixels_per_unit: float,
) -> None:
    width, _, depth = decal.scale
    if width <= 0 or depth <= 0:
        return
    texture = textures.get(decal.textures[0], width * pixels_per_unit, depth * pixels_per_unit)
    if texture is None:
        return
    frame = _decal_frame(decal)
    x0, z0, cos, sin = frame.x0, frame.z0, frame.cos, frame.sin
    rows, cols = slopes.shape[:2]
    left = max(0, math.floor(frame.bounds[0] * pixels_per_unit))
    right = min(cols, math.ceil(frame.bounds[2] * pixels_per_unit))
    top = max(0, math.floor(frame.bounds[1] * pixels_per_unit))
    bottom = min(rows, math.ceil(frame.bounds[3] * pixels_per_unit))
    if left >= right or top >= bottom:
        return
    if zigmaps is not None:
        target = np.empty(0, np.uint8) if overlay is None else overlay
        zigmaps.draw_decal(
            decal.kind, target, slopes, cols, texture, texture.shape[1], texture.shape[0],
            pixels_per_unit, x0, z0, width, depth, cos, sin, left, top, right, bottom,
        )
        return
    texture = texture.astype(np.float32)
    xs = (np.arange(left, right, dtype=np.float32) + 0.5) / pixels_per_unit - x0
    height, width_px = texture.shape[:2]
    for start in range(top, bottom, CHUNK_ROWS):
        end = min(bottom, start + CHUNK_ROWS)
        zs = (np.arange(start, end, dtype=np.float32) + 0.5) / pixels_per_unit - z0
        local_x = xs[None, :] * cos - zs[:, None] * sin
        local_z = xs[None, :] * sin + zs[:, None] * cos
        inside = (local_x >= 0) & (local_x < width) & (local_z >= 0) & (local_z < depth)
        if not inside.any():
            continue
        u = np.clip(local_x[inside] / width * width_px - 0.5, 0, width_px - 1)
        v = np.clip(local_z[inside] / depth * height - 0.5, 0, height - 1)
        u0, v0 = u.astype(np.intp), v.astype(np.intp)
        u1, v1 = np.minimum(u0 + 1, width_px - 1), np.minimum(v0 + 1, height - 1)
        tu, tv = (u - u0)[:, None], (v - v0)[:, None]
        top_row = texture[v0, u0] + (texture[v0, u1] - texture[v0, u0]) * tu
        bottom_row = texture[v1, u0] + (texture[v1, u1] - texture[v1, u0]) * tu
        texel = top_row + (bottom_row - top_row) * tv
        rows_in, cols_in = np.nonzero(inside)
        rows_in += start
        cols_in += left
        if decal.kind == ALBEDO_DECAL and overlay is not None:
            # over the decals so far: lerping towards an opaque decal keeps them premultiplied
            alpha = texel[:, 3:] / 255
            covered = texel.copy()
            covered[:, 3:] = 255
            current = overlay[rows_in, cols_in].astype(np.float32)
            overlay[rows_in, cols_in] = _to_bytes(current + (covered - current) * alpha)
        elif decal.kind == NORMALS_DECAL:
            # x in alpha, z in green, how much of it replaces the terrain's normal in red
            normal_x = texel[:, 3] / 127.5 - 1
            normal_z = texel[:, 1] / 127.5 - 1
            up = np.sqrt(np.maximum(1 - normal_x ** 2 - normal_z ** 2, MIN_NORMAL_UP ** 2))
            slope = np.stack(
                (
                    (normal_x * cos + normal_z * sin) / up,
                    (-normal_x * sin + normal_z * cos) / up,
                ), axis=1,
            )
            weight = texel[:, :1] / 255
            current = slopes[rows_in, cols_in]
            slopes[rows_in, cols_in] = current + (slope - current) * weight
