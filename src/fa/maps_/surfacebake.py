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

logger = logging.getLogger(__name__)

CHUNK_ROWS = 256
# how much of the relief shading stays in shadow, so dividing by it stays sane
RELIEF_AMBIENT = 0.35
MIN_NORMAL_UP = 0.2


class Detail(IntEnum):
    PREVIEW = 0
    RELIEF = 1
    TEXTURES = 2
    DECALS = 3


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
        self._decoded: dict[tuple[str, int, int], np.ndarray | None] = {}

    def get(self, path: str, width: float, height: float) -> np.ndarray | None:
        """The smallest mipmap level of at least width by height pixels."""
        key = path.lower(), _power_of_two(width), _power_of_two(height)
        if key not in self._decoded:
            self._decoded[key] = self._decode(path, key[1], key[2])
        return self._decoded[key]

    def _decode(self, path: str, width: int, height: int) -> np.ndarray | None:
        if not path or (data := self._files.read(path)) is None:
            if path:
                logger.debug("Map texture %s not found", path)
            return None
        try:
            return decode_dds(data, (width, height)).astype(np.float32)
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

    # the older shader blends only the first four strata, the XP ones remap their masks
    xp = "xp" in surface.shader.lower()
    masks_used = surface.masks if xp else surface.masks[:1]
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
        if xp:
            np.clip(masks * 2 - 1, 0, 1, out=masks)
        for layer, tile in enumerate(tiles[1:1 + masks.shape[2]]):
            if tile is not None:
                _blend(color, sample(tile), masks[..., layer:layer + 1])
        if tiles[-1] is not None:
            upper = sample(tiles[-1])
            _blend(color, upper[..., :3], upper[..., 3:] / 255)
        albedo[chunk] = _to_bytes(color)

    corner_slopes = _slopes(heights)
    slope_rows = _axis(rows, heights.shape[0], False)
    slope_cols = _axis(cols, heights.shape[1], False)
    slopes = np.empty((rows, cols, 2), np.float32)
    for start in range(0, rows, CHUNK_ROWS):
        chunk = slice(start, start + CHUNK_ROWS)
        slopes[chunk] = _resample(corner_slopes, slope_rows.part(chunk), slope_cols)
    if decals:
        for decal in surface.decals:
            if cancelled():
                return None
            if decal.kind in (ALBEDO_DECAL, NORMALS_DECAL) and decal.textures:
                _draw_decal(decal, textures, albedo, slopes, pixels_per_unit)

    out = np.empty((rows, cols, 4), np.uint8)
    out[..., 3] = 255
    multiplier = surface.lighting_multiplier
    sun_color = np.array(surface.sun_color, np.float32)
    ambience = np.array(surface.sun_ambience, np.float32)
    shadow = np.array(surface.shadow_color, np.float32)
    for start in range(0, rows, CHUNK_ROWS):
        chunk = slice(start, start + CHUNK_ROWS)
        light = _shade(slopes[chunk], surface.sun_direction)[..., None] * sun_color + ambience
        light = multiplier * light + shadow * (1 - light)
        light *= albedo[chunk]
        out[chunk, :, :3] = _to_bytes(light)
    return out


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
        albedo: np.ndarray,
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
    cos, sin = math.cos(decal.rotation[1]), math.sin(decal.rotation[1])
    # local (x, z) lies at world (x cos + z sin, -x sin + z cos) from the decal's corner
    corners = [
        (x0 + x * cos + z * sin, z0 - x * sin + z * cos) for x in (0, width) for z in (0, depth)
    ]
    rows, cols = albedo.shape[:2]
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
            alpha = texel[:, 3:] / 255
            current = albedo[rows_in, cols_in].astype(np.float32)
            albedo[rows_in, cols_in] = _to_bytes(current + (texel[:, :3] - current) * alpha)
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
