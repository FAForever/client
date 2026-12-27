import logging
import math
from collections.abc import Callable
from enum import IntEnum
from typing import NamedTuple

lazy import numpy as np

from src.fa.maps_.dds import decode_dds
from src.fa.maps_.gamefiles import GameFiles
from src.fa.maps_.scmap import ALBEDO_DECAL
from src.fa.maps_.scmap import NORMALS_DECAL
from src.fa.maps_.scmap import Decal
from src.fa.maps_.scmap import Surface
from src.fa.maps_.scmap import Water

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
    coarse = _box_downsample(slopes[:-1, :-1], *preview.shape[:2])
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


class _Textures:
    def __init__(self, files: GameFiles) -> None:
        self._files = files
        self._decoded: dict[tuple[str, int, int, int], np.ndarray | None] = {}

    def get(self, path: str, width: float, height: float, face: int = 0) -> np.ndarray | None:
        """The smallest mipmap level of at least width by height pixels."""
        key = path.lower(), _power_of_two(width), _power_of_two(height), face
        if key not in self._decoded:
            self._decoded[key] = self._decode(path, key[1], key[2], face)
        return self._decoded[key]

    def _decode(self, path: str, width: int, height: int, face: int) -> np.ndarray | None:
        if not path or (data := self._files.read(path)) is None:
            if path:
                logger.debug("Map texture %s not found", path)
            return None
        try:
            return decode_dds(data, (width, height), face).astype(np.float32)
        except ValueError as e:
            logger.warning("Could not decode map texture %s: %s", path, e)
            return None


def _power_of_two(value: float) -> int:
    return 1 << max(0, math.ceil(math.log2(max(value, 1))))


def _tile(texture: np.ndarray, size: int) -> np.ndarray:
    rows, cols = texture.shape[:2]
    return _resample(texture, _axis(size, rows, True), _axis(size, cols, True))


def bake_surface(
        heights: np.ndarray,
        surface: Surface,
        files: GameFiles,
        size: int,
        decals: bool,
        fallback: np.ndarray,
        cancelled: Callable[[], bool] = lambda: False,
) -> np.ndarray | None:
    """
    The terrain's texture layers with the game's lighting, optionally with decals,
    or None if cancelled. fallback stands in for a missing lowest layer.
    """
    rows, cols = texture_shape(heights, size)
    pixels_per_unit = cols / (heights.shape[1] - 1)
    textures = _Textures(files)
    tiles = []
    for i, stratum in enumerate(surface.strata):
        repeat = max(1, round(stratum.scale * pixels_per_unit))
        texture = textures.get(stratum.albedo, repeat, repeat)
        # only the upper stratum blends by its alpha
        channels = 4 if i == len(surface.strata) - 1 else 3
        tiles.append(None if texture is None else _tile(texture[..., :channels], repeat))

    # the older shader blends only the first four strata
    masks_used = surface.masks if _is_xp(surface) else surface.masks[:1]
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
            color = sample(tiles[0])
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
                _blend(color, sample(tile), masks[..., layer:layer + 1])
        if tiles[-1] is not None:
            upper = sample(tiles[-1])
            _blend(color, upper[..., :3], upper[..., 3:] / 255)
        albedo[chunk] = _to_bytes(color)

    details = _bake_details(heights, surface, textures, rows, cols, decals, cancelled)
    if details is None:
        return None
    overlay, slopes, water_colors = details
    out = np.empty((rows, cols, 4), np.uint8)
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


class SurfaceLayers(NamedTuple):
    """What the GPU blends the terrain from, as RGBA arrays."""
    # full sized textures of the strata, None if missing, with how many units each repeats
    strata: list[np.ndarray | None]
    scales: list[float]
    # with the weights of missing or unused strata cleared
    masks: tuple[np.ndarray, np.ndarray]
    # decals premultiplied by how much they cover
    decals: np.ndarray
    # normal in RGB, how deep under water in A, from the surface (0) to the abyss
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
) -> SurfaceLayers | None:
    """
    The strata at full resolution and decals and normals at size, for the GPU to blend,
    or None if cancelled. fallback, stretched over the map, stands in for a missing lowest layer.
    """
    rows, cols = texture_shape(heights, size)
    textures = _Textures(files)
    strata: list[np.ndarray | None] = []
    for stratum in surface.strata:
        texture = textures.get(stratum.albedo, GPU_STRATUM_SIZE, GPU_STRATUM_SIZE)
        strata.append(None if texture is None else _to_bytes(texture).astype(np.uint8))
    scales = [stratum.scale for stratum in surface.strata]
    if strata[0] is None:
        strata[0] = fallback
        scales[0] = float(heights.shape[1] - 1)
    masks = surface.masks[0].copy(), surface.masks[1].copy()
    if not _is_xp(surface):
        masks[1][:] = 0
    for i, texture in enumerate(strata[1:9]):
        if texture is None:
            masks[i // 4][..., i % 4] = 0

    details = _bake_details(heights, surface, textures, rows, cols, True, cancelled)
    if details is None:
        return None
    overlay, slopes, water_colors = details
    assert overlay is not None
    normals = np.empty((rows, cols, 4), np.uint8)
    height_rows = _axis(rows, heights.shape[0], False)
    height_cols = _axis(cols, heights.shape[1], False)
    for start in range(0, rows, CHUNK_ROWS):
        chunk = slice(start, start + CHUNK_ROWS)
        part = slopes[chunk]
        length = np.sqrt(1 + (part ** 2).sum(axis=2))[..., None]
        normal = np.concatenate((part[..., :1], np.ones_like(length), part[..., 1:]), axis=2)
        normal /= length
        normals[chunk, :, :3] = _to_bytes(normal * 127.5 + 127.5)
        if surface.water is not None:
            heights_chunk = _resample(heights[..., None], height_rows.part(chunk), height_cols)
            under, depth = _water_depth(heights_chunk[..., 0], surface.water)
            normals[chunk, :, 3] = _to_bytes(np.where(under, depth, 0) * 255)
        else:
            normals[chunk, :, 3] = 0
    map_size = float(heights.shape[1] - 1), float(heights.shape[0] - 1)
    ramp, sky = water_colors if water_colors is not None else (None, np.zeros(3, np.float32))
    return SurfaceLayers(
        strata, scales, masks, overlay, normals, ramp, tuple(sky.tolist()), surface, map_size,
    )


def _is_xp(surface: Surface) -> bool:
    return "xp" in surface.shader.lower()


def _bake_details(
        heights: np.ndarray,
        surface: Surface,
        textures: _Textures,
        rows: int,
        cols: int,
        decals: bool,
        cancelled: Callable[[], bool],
) -> tuple[np.ndarray | None, np.ndarray, tuple[np.ndarray, np.ndarray] | None] | None:
    """
    Decals premultiplied by coverage if wanted, normals as slopes,
    and the water's ramp and what it reflects.
    """
    pixels_per_unit = cols / (heights.shape[1] - 1)
    corner_slopes = _slopes(heights)
    slope_rows = _axis(rows, heights.shape[0], False)
    slope_cols = _axis(cols, heights.shape[1], False)
    slopes = np.empty((rows, cols, 2), np.float32)
    for start in range(0, rows, CHUNK_ROWS):
        chunk = slice(start, start + CHUNK_ROWS)
        slopes[chunk] = _resample(corner_slopes, slope_rows.part(chunk), slope_cols)
    overlay = np.zeros((rows, cols, 4), np.uint8) if decals else None
    if overlay is not None:
        for decal in surface.decals:
            if cancelled():
                return None
            if decal.kind in (ALBEDO_DECAL, NORMALS_DECAL) and decal.textures:
                _draw_decal(decal, textures, overlay, slopes, pixels_per_unit)
    if (water := surface.water) is None:
        return overlay, slopes, None
    texture = textures.get(water.ramp, WATER_RAMP_WIDTH, 1)
    ramp = np.array(FALLBACK_WATER_RAMP, np.float32) if texture is None else texture[0]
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


def _draw_decal(
        decal: Decal,
        textures: _Textures,
        overlay: np.ndarray,
        slopes: np.ndarray,
        pixels_per_unit: float,
) -> None:
    width, _, depth = decal.scale
    if width <= 0 or depth <= 0:
        return
    texture = textures.get(decal.textures[0], width * pixels_per_unit, depth * pixels_per_unit)
    if texture is None:
        return
    x0, _, z0 = decal.position
    angle = -decal.rotation[1]
    cos, sin = math.cos(angle), math.sin(angle)
    # local (x, z) lies at world (x cos + z sin, -x sin + z cos) from the decal's corner
    corners = [
        (x0 + x * cos + z * sin, z0 - x * sin + z * cos) for x in (0, width) for z in (0, depth)
    ]
    rows, cols = overlay.shape[:2]
    left = max(0, math.floor(min(x for x, _ in corners) * pixels_per_unit))
    right = min(cols, math.ceil(max(x for x, _ in corners) * pixels_per_unit))
    top = max(0, math.floor(min(z for _, z in corners) * pixels_per_unit))
    bottom = min(rows, math.ceil(max(z for _, z in corners) * pixels_per_unit))
    if left >= right or top >= bottom:
        return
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
        if decal.kind == ALBEDO_DECAL:
            # over the decals so far: lerping towards an opaque decal keeps them premultiplied
            alpha = texel[:, 3:] / 255
            covered = texel.copy()
            covered[:, 3:] = 255
            current = overlay[rows_in, cols_in].astype(np.float32)
            overlay[rows_in, cols_in] = _to_bytes(current + (covered - current) * alpha)
        else:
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
