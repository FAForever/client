const std = @import("std");

pub const DECAL_FLOATS = 12;
pub const VERTEX_FLOATS = 11;

pub const Mesh = struct {
    vertices: std.ArrayList(f32) = .empty,
    indices: std.ArrayList(u32) = .empty,

    pub fn deinit(self: *Mesh, allocator: std.mem.Allocator) void {
        self.vertices.deinit(allocator);
        self.indices.deinit(allocator);
    }
};

pub fn build(
    allocator: std.mem.Allocator,
    grid: []const f32,
    rows: usize,
    cols: usize,
    step: usize,
    decals: []const f32,
) !Mesh {
    var mesh: Mesh = .{};
    errdefer mesh.deinit(allocator);
    var places: std.ArrayList([2]f32) = .empty;
    defer places.deinit(allocator);
    var remap: std.ArrayList(u32) = .empty;
    defer remap.deinit(allocator);
    var cells: std.ArrayList(bool) = .empty;
    defer cells.deinit(allocator);
    const spacing: f64 = @floatFromInt(step);

    var at: usize = 0;
    while (at + DECAL_FLOATS <= decals.len) : (at += DECAL_FLOATS) {
        const decal = decals[at..][0..DECAL_FLOATS];
        const x0: f64 = decal[0];
        const z0: f64 = decal[1];
        const width: f64 = decal[2];
        const depth: f64 = decal[3];
        const cos: f64 = decal[4];
        const sin: f64 = decal[5];
        var low = [2]f64{ std.math.inf(f64), std.math.inf(f64) };
        var high = [2]f64{ -std.math.inf(f64), -std.math.inf(f64) };
        for ([_]f64{ 0, width }) |x| {
            for ([_]f64{ 0, depth }) |z| {
                const corner = [2]f64{ x0 + x * cos + z * sin, z0 - x * sin + z * cos };
                for (0..2) |axis| {
                    low[axis] = @min(low[axis], corner[axis]);
                    high[axis] = @max(high[axis], corner[axis]);
                }
            }
        }
        const first_col: usize = @intFromFloat(@max(0, @floor(low[0] / spacing)));
        const last_col: usize = @intFromFloat(@min(@as(f64, @floatFromInt(cols - 1)), @max(0, @ceil(high[0] / spacing))));
        const first_row: usize = @intFromFloat(@max(0, @floor(low[1] / spacing)));
        const last_row: usize = @intFromFloat(@min(@as(f64, @floatFromInt(rows - 1)), @max(0, @ceil(high[1] / spacing))));
        if (first_col >= last_col or first_row >= last_row) continue;

        const across = last_col - first_col + 1;
        const down = last_row - first_row + 1;
        try places.resize(allocator, across * down);
        for (0..down) |r| {
            const dz: f32 = @as(f32, @floatFromInt((first_row + r) * step)) - @as(f32, @floatCast(z0));
            for (0..across) |c| {
                const dx: f32 = @as(f32, @floatFromInt((first_col + c) * step)) - @as(f32, @floatCast(x0));
                const local_x = dx * @as(f32, @floatCast(cos)) - dz * @as(f32, @floatCast(sin));
                const local_z = dx * @as(f32, @floatCast(sin)) + dz * @as(f32, @floatCast(cos));
                places.items[r * across + c] = .{ local_x / decal[2], local_z / decal[3] };
            }
        }
        try cells.resize(allocator, (across - 1) * (down - 1));
        try remap.resize(allocator, across * down);
        @memset(remap.items, std.math.maxInt(u32));
        var any = false;
        for (0..down - 1) |r| {
            for (0..across - 1) |c| {
                var covered = true;
                for (0..2) |axis| {
                    var lowest: f32 = std.math.inf(f32);
                    var highest: f32 = -std.math.inf(f32);
                    for ([_]usize{ r * across + c, r * across + c + 1, (r + 1) * across + c, (r + 1) * across + c + 1 }) |corner| {
                        lowest = @min(lowest, places.items[corner][axis]);
                        highest = @max(highest, places.items[corner][axis]);
                    }
                    covered = covered and lowest < 1 and highest > 0;
                }
                cells.items[r * (across - 1) + c] = covered;
                if (covered) {
                    any = true;
                    for ([_]usize{ r * across + c, r * across + c + 1, (r + 1) * across + c, (r + 1) * across + c + 1 }) |corner| remap.items[corner] = 0;
                }
            }
        }
        if (!any) continue;
        var count: u32 = @intCast(mesh.vertices.items.len / VERTEX_FLOATS);
        for (0..down) |r| {
            for (0..across) |c| {
                const local = r * across + c;
                if (remap.items[local] == std.math.maxInt(u32)) continue;
                remap.items[local] = count;
                count += 1;
                const place = places.items[local];
                try mesh.vertices.appendSlice(allocator, &.{
                    @floatFromInt((first_col + c) * step),
                    grid[(first_row + r) * cols + first_col + c],
                    @floatFromInt((first_row + r) * step),
                    place[0],
                    place[1],
                });
                try mesh.vertices.appendSlice(allocator, decal[6..12]);
            }
        }
        for (0..down - 1) |r| {
            for (0..across - 1) |c| {
                if (!cells.items[r * (across - 1) + c]) continue;
                const top_left = remap.items[r * across + c];
                const top_right = remap.items[r * across + c + 1];
                const bottom_left = remap.items[(r + 1) * across + c];
                const bottom_right = remap.items[(r + 1) * across + c + 1];
                try mesh.indices.appendSlice(allocator, &.{ top_left, bottom_left, top_right, top_right, bottom_left, bottom_right });
            }
        }
    }
    return mesh;
}
