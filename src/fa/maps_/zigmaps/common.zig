const std = @import("std");

pub fn toByte(value: f32) u8 {
    return @intFromFloat(std.math.clamp(value + 0.5, 0, 255));
}

pub const Image = struct {
    pixels: []const u8,
    width: usize,
    height: usize,
    channels: usize = 4,

    pub fn at(self: Image, x: usize, y: usize) []const u8 {
        return self.pixels[(y * self.width + x) * self.channels ..][0..self.channels];
    }

    /// Between the four pixels around (u, v), which must lie within the image.
    pub fn bilinear(self: Image, u: f32, v: f32) [4]f32 {
        const x0: usize = @intFromFloat(u);
        const y0: usize = @intFromFloat(v);
        const x1 = @min(x0 + 1, self.width - 1);
        const y1 = @min(y0 + 1, self.height - 1);
        const tu = u - @as(f32, @floatFromInt(x0));
        const tv = v - @as(f32, @floatFromInt(y0));
        var result: [4]f32 = .{ 0, 0, 0, 255 };
        for (0..self.channels) |c| {
            const a: f32 = @floatFromInt(self.at(x0, y0)[c]);
            const b: f32 = @floatFromInt(self.at(x1, y0)[c]);
            const d: f32 = @floatFromInt(self.at(x0, y1)[c]);
            const e: f32 = @floatFromInt(self.at(x1, y1)[c]);
            const top = a + (b - a) * tu;
            const bottom = d + (e - d) * tu;
            result[c] = top + (bottom - top) * tv;
        }
        return result;
    }
};

pub const Axis = struct {
    low: usize,
    high: usize,
    weight: f32,

    pub fn at(index: usize, count_out: usize, count_in: usize, centred: bool) Axis {
        const position = (@as(f32, @floatFromInt(index)) + 0.5) / @as(f32, @floatFromInt(count_out));
        const n: f32 = @floatFromInt(count_in);
        var source = if (centred) position * n - 0.5 else position * (n - 1);
        source = std.math.clamp(source, 0, n - 1);
        const low: usize = @intFromFloat(@floor(source));
        return .{ .low = low, .high = @min(low + 1, count_in - 1), .weight = source - @as(f32, @floatFromInt(low)) };
    }
};

pub fn grid(values: []const f32, cols: usize, channels: usize, channel: usize, row: Axis, col: Axis) f32 {
    const a = values[(row.low * cols + col.low) * channels + channel];
    const b = values[(row.low * cols + col.high) * channels + channel];
    const d = values[(row.high * cols + col.low) * channels + channel];
    const e = values[(row.high * cols + col.high) * channels + channel];
    const top = a + (d - a) * row.weight;
    const bottom = b + (e - b) * row.weight;
    return top + (bottom - top) * col.weight;
}

pub fn gridBytes(values: []const u8, cols: usize, channels: usize, channel: usize, row: Axis, col: Axis) f32 {
    const a: f32 = @floatFromInt(values[(row.low * cols + col.low) * channels + channel]);
    const b: f32 = @floatFromInt(values[(row.low * cols + col.high) * channels + channel]);
    const d: f32 = @floatFromInt(values[(row.high * cols + col.low) * channels + channel]);
    const e: f32 = @floatFromInt(values[(row.high * cols + col.high) * channels + channel]);
    const top = a + (d - a) * row.weight;
    const bottom = b + (e - b) * row.weight;
    return top + (bottom - top) * col.weight;
}

const MAX_THREADS = 16;
const MIN_ROWS_PER_THREAD = 64;

pub fn forRows(rows: usize, context: anytype, comptime work: fn (@TypeOf(context), usize, usize) void) void {
    const cores = std.Thread.getCpuCount() catch 1;
    const count = @max(1, @min(@min(cores, MAX_THREADS), rows / MIN_ROWS_PER_THREAD));
    const share = (rows + count - 1) / count;
    var threads: [MAX_THREADS]std.Thread = undefined;
    var spawned: usize = 0;
    var start = share;
    while (start < rows) : (start += share) {
        const end = @min(rows, start + share);
        threads[spawned] = std.Thread.spawn(.{}, work, .{ context, start, end }) catch {
            work(context, start, end);
            continue;
        };
        spawned += 1;
    }
    work(context, 0, @min(share, rows));
    for (threads[0..spawned]) |thread| thread.join();
}
