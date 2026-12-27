const std = @import("std");
const common = @import("common.zig");

const Axis = common.Axis;

const RELIEF_AMBIENT: f32 = 0.35;

pub const Grid = struct {
    values: []const f32,
    cols: usize,
    channels: usize,

    pub fn rows(self: Grid) usize {
        return self.values.len / (self.cols * self.channels);
    }

    fn at(self: Grid, channel: usize, row: Axis, col: Axis) f32 {
        return common.grid(self.values, self.cols, self.channels, channel, row, col);
    }
};

pub const Tile = struct {
    values: []const f32,
    size: usize,

    fn at(self: Tile, row: usize, col: usize) []const f32 {
        return self.values[((row % self.size) * self.size + col % self.size) * 4 ..][0..4];
    }
};

pub const Lighting = struct {
    multiplier: f32,
    sun: [3]f32,
    sun_color: [3]f32,
    ambience: [3]f32,
    shadow: [3]f32,
};

pub const Water = struct {
    elevation: f32,
    abyss: f32,
    surface_color: [3]f32,
    color_lerp: [2]f32,
    sky: [3]f32,
    sky_amount: f32,
    ramp: []const f32,
};

pub fn resample(out: []f32, rows: usize, cols: usize, grid: Grid, centred: bool) void {
    const Context = struct { out: []f32, rows: usize, cols: usize, grid: Grid, centred: bool };
    common.forRows(rows, Context{ .out = out, .rows = rows, .cols = cols, .grid = grid, .centred = centred }, struct {
        fn work(context: Context, first: usize, end: usize) void {
            resampleRows(context.out, context.rows, context.cols, context.grid, context.centred, first, end);
        }
    }.work);
}

fn resampleRows(out: []f32, rows: usize, cols: usize, grid: Grid, centred: bool, first: usize, end: usize) void {
    for (first..end) |r| {
        const row = Axis.at(r, rows, grid.rows(), centred);
        for (0..cols) |c| {
            const col = Axis.at(c, cols, grid.cols, centred);
            for (0..grid.channels) |channel| out[(r * cols + c) * grid.channels + channel] = grid.at(channel, row, col);
        }
    }
}

pub fn blendStrata(
    albedo: []u8,
    rows: usize,
    cols: usize,
    tiles: [10]?Tile,
    masks: []const common.Image,
    fallback: common.Image,
) void {
    const Context = struct { albedo: []u8, rows: usize, cols: usize, tiles: [10]?Tile, masks: []const common.Image, fallback: common.Image };
    const context = Context{ .albedo = albedo, .rows = rows, .cols = cols, .tiles = tiles, .masks = masks, .fallback = fallback };
    common.forRows(rows, context, struct {
        fn work(c: Context, first: usize, end: usize) void {
            blendRows(c.albedo, c.rows, c.cols, c.tiles, c.masks, c.fallback, first, end);
        }
    }.work);
}

fn blendRows(
    albedo: []u8,
    rows: usize,
    cols: usize,
    tiles: [10]?Tile,
    masks: []const common.Image,
    fallback: common.Image,
    first: usize,
    end: usize,
) void {
    for (first..end) |r| {
        const fallback_row = Axis.at(r, rows, fallback.height, true);
        var mask_rows: [2]Axis = undefined;
        for (masks, 0..) |mask, m| mask_rows[m] = Axis.at(r, rows, mask.height, true);
        for (0..cols) |c| {
            var color: [3]f32 = undefined;
            if (tiles[0]) |lower| {
                for (0..3) |i| color[i] = lower.at(r, c)[i];
            } else {
                const col = Axis.at(c, cols, fallback.width, true);
                for (0..3) |i| color[i] = common.gridBytes(fallback.pixels, fallback.width, 4, i, fallback_row, col);
            }
            for (masks, 0..) |mask, m| {
                const col = Axis.at(c, cols, mask.width, true);
                for (0..4) |channel| {
                    const tile = tiles[1 + m * 4 + channel] orelse continue;
                    const weight = std.math.clamp(common.gridBytes(mask.pixels, mask.width, 4, channel, mask_rows[m], col) / 255 * 2 - 1, 0, 1);
                    const texel = tile.at(r, c);
                    for (0..3) |i| color[i] += (texel[i] - color[i]) * weight;
                }
            }
            if (tiles[9]) |upper| {
                const texel = upper.at(r, c);
                for (0..3) |i| color[i] += (texel[i] - color[i]) * (texel[3] / 255);
            }
            for (0..3) |i| albedo[(r * cols + c) * 3 + i] = common.toByte(color[i]);
        }
    }
}

fn shade(slope: [2]f32, sun: [3]f32) f32 {
    const length = @sqrt(sun[0] * sun[0] + sun[1] * sun[1] + sun[2] * sun[2]);
    const dot = (slope[0] * sun[0] + sun[1] + slope[1] * sun[2]) / (if (length > 0) length else 1);
    return @max(dot / @sqrt(1 + slope[0] * slope[0] + slope[1] * slope[1]), 0);
}

fn depthAt(water: Water, height: f32) ?f32 {
    if (height >= water.elevation) return null;
    const span = @max(water.elevation - water.abyss, 1e-3);
    return std.math.clamp((water.elevation - height) / span, 0, 1);
}

fn ramp(water: Water, depth: f32) [4]f32 {
    const count = water.ramp.len / 4;
    const position = depth * @as(f32, @floatFromInt(count - 1));
    const low: usize = @intFromFloat(position);
    const high = @min(low + 1, count - 1);
    const t = position - @as(f32, @floatFromInt(low));
    var texel: [4]f32 = undefined;
    for (0..4) |i| texel[i] = water.ramp[low * 4 + i] + (water.ramp[high * 4 + i] - water.ramp[low * 4 + i]) * t;
    return texel;
}

pub fn light(
    out: []u8,
    rows: usize,
    cols: usize,
    albedo: []const u8,
    overlay: []const u8,
    slopes: []const f32,
    heights: Grid,
    lighting: Lighting,
    water: ?Water,
) void {
    const Context = struct {
        out: []u8, rows: usize, cols: usize, albedo: []const u8, overlay: []const u8,
        slopes: []const f32, heights: Grid, lighting: Lighting, water: ?Water,
    };
    const context = Context{
        .out = out, .rows = rows, .cols = cols, .albedo = albedo, .overlay = overlay,
        .slopes = slopes, .heights = heights, .lighting = lighting, .water = water,
    };
    common.forRows(rows, context, struct {
        fn work(c: Context, first: usize, end: usize) void {
            lightRows(c.out, c.rows, c.cols, c.albedo, c.overlay, c.slopes, c.heights, c.lighting, c.water, first, end);
        }
    }.work);
}

fn lightRows(
    out: []u8,
    rows: usize,
    cols: usize,
    albedo: []const u8,
    overlay: []const u8,
    slopes: []const f32,
    heights: Grid,
    lighting: Lighting,
    water: ?Water,
    first: usize,
    end: usize,
) void {
    for (first..end) |r| {
        const height_row = Axis.at(r, rows, heights.rows(), false);
        for (0..cols) |c| {
            const pixel = r * cols + c;
            var color: [3]f32 = undefined;
            for (0..3) |i| color[i] = @floatFromInt(albedo[pixel * 3 + i]);
            if (overlay.len > 0) {
                const coverage: f32 = @floatFromInt(overlay[pixel * 4 + 3]);
                for (0..3) |i| color[i] = color[i] * (1 - coverage / 255) + @as(f32, @floatFromInt(overlay[pixel * 4 + i]));
            }
            const sunlit = shade(.{ slopes[pixel * 2], slopes[pixel * 2 + 1] }, lighting.sun);
            for (0..3) |i| {
                const l = sunlit * lighting.sun_color[i] + lighting.ambience[i];
                color[i] *= lighting.multiplier * l + lighting.shadow[i] * (1 - l);
            }
            if (water) |w| {
                const height = heights.at(0, height_row, Axis.at(c, cols, heights.cols, false));
                if (depthAt(w, height)) |depth| {
                    const texel = ramp(w, depth);
                    const surface = std.math.clamp(depth, w.color_lerp[0], w.color_lerp[1]);
                    for (0..3) |i| {
                        color[i] += (texel[i] - color[i]) * (texel[3] / 255);
                        color[i] += (w.surface_color[i] * 255 - color[i]) * surface;
                        color[i] += (w.sky[i] - color[i]) * w.sky_amount;
                    }
                }
            }
            for (0..3) |i| out[pixel * 4 + i] = common.toByte(color[i]);
            out[pixel * 4 + 3] = 255;
        }
    }
}

pub fn encodeNormals(out: []u8, rows: usize, cols: usize, slopes: []const f32, heights: Grid, water: ?Water) void {
    const Context = struct { out: []u8, rows: usize, cols: usize, slopes: []const f32, heights: Grid, water: ?Water };
    const context = Context{ .out = out, .rows = rows, .cols = cols, .slopes = slopes, .heights = heights, .water = water };
    common.forRows(rows, context, struct {
        fn work(c: Context, first: usize, end: usize) void {
            normalRows(c.out, c.rows, c.cols, c.slopes, c.heights, c.water, first, end);
        }
    }.work);
}

fn normalRows(out: []u8, rows: usize, cols: usize, slopes: []const f32, heights: Grid, water: ?Water, first: usize, end: usize) void {
    for (first..end) |r| {
        const height_row = Axis.at(r, rows, heights.rows(), false);
        for (0..cols) |c| {
            const pixel = r * cols + c;
            const x = slopes[pixel * 2];
            const z = slopes[pixel * 2 + 1];
            const length = @sqrt(1 + x * x + z * z);
            const normal = [3]f32{ x / length, 1 / length, z / length };
            for (0..3) |i| out[pixel * 4 + i] = common.toByte(normal[i] * 127.5 + 127.5);
            out[pixel * 4 + 3] = 0;
            if (water) |w| {
                const height = heights.at(0, height_row, Axis.at(c, cols, heights.cols, false));
                if (depthAt(w, height)) |depth| out[pixel * 4 + 3] = common.toByte(depth * 255);
            }
        }
    }
}

pub fn relief(out: []u8, rows: usize, cols: usize, slopes: Grid, coarse: Grid, preview: common.Image, sun: [3]f32) void {
    const Context = struct { out: []u8, rows: usize, cols: usize, slopes: Grid, coarse: Grid, preview: common.Image, sun: [3]f32 };
    const context = Context{ .out = out, .rows = rows, .cols = cols, .slopes = slopes, .coarse = coarse, .preview = preview, .sun = sun };
    common.forRows(rows, context, struct {
        fn work(c: Context, first: usize, end: usize) void {
            reliefRows(c.out, c.rows, c.cols, c.slopes, c.coarse, c.preview, c.sun, first, end);
        }
    }.work);
}

fn reliefRows(out: []u8, rows: usize, cols: usize, slopes: Grid, coarse: Grid, preview: common.Image, sun: [3]f32, first: usize, end: usize) void {
    for (first..end) |r| {
        const slope_row = Axis.at(r, rows, slopes.rows(), false);
        const preview_row = Axis.at(r, rows, preview.height, true);
        for (0..cols) |c| {
            const slope_col = Axis.at(c, cols, slopes.cols, false);
            const preview_col = Axis.at(c, cols, preview.width, true);
            const fine = shade(.{ slopes.at(0, slope_row, slope_col), slopes.at(1, slope_row, slope_col) }, sun);
            const rough = shade(.{ coarse.at(0, preview_row, preview_col), coarse.at(1, preview_row, preview_col) }, sun);
            const ratio = (RELIEF_AMBIENT + (1 - RELIEF_AMBIENT) * fine) / (RELIEF_AMBIENT + (1 - RELIEF_AMBIENT) * rough);
            const pixel = r * cols + c;
            for (0..3) |i| {
                const color = common.gridBytes(preview.pixels, preview.width, 4, i, preview_row, preview_col);
                out[pixel * 4 + i] = common.toByte(color * ratio);
            }
            out[pixel * 4 + 3] = 255;
        }
    }
}
