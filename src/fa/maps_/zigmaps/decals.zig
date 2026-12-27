const std = @import("std");
const common = @import("common.zig");

const MIN_NORMAL_UP: f32 = 0.2;

pub const Kind = enum(u8) { albedo = 1, normals = 2 };

pub const Frame = struct {
    x0: f32,
    z0: f32,
    width: f32,
    depth: f32,
    cos: f32,
    sin: f32,
};

pub const Area = struct {
    left: usize,
    top: usize,
    right: usize,
    bottom: usize,
};

pub fn draw(
    kind: Kind,
    overlay: []u8,
    slopes: []f32,
    cols: usize,
    texture: common.Image,
    frame: Frame,
    area: Area,
    pixels_per_unit: f32,
) void {
    const tex_width: f32 = @floatFromInt(texture.width);
    const tex_height: f32 = @floatFromInt(texture.height);
    for (area.top..area.bottom) |row| {
        const zs = (@as(f32, @floatFromInt(row)) + 0.5) / pixels_per_unit - frame.z0;
        for (area.left..area.right) |col| {
            const xs = (@as(f32, @floatFromInt(col)) + 0.5) / pixels_per_unit - frame.x0;
            const local_x = xs * frame.cos - zs * frame.sin;
            const local_z = xs * frame.sin + zs * frame.cos;
            if (local_x < 0 or local_x >= frame.width or local_z < 0 or local_z >= frame.depth) continue;
            const u = std.math.clamp(local_x / frame.width * tex_width - 0.5, 0, tex_width - 1);
            const v = std.math.clamp(local_z / frame.depth * tex_height - 0.5, 0, tex_height - 1);
            const texel = texture.bilinear(u, v);
            const pixel = row * cols + col;
            switch (kind) {
                .albedo => {
                    const alpha = texel[3] / 255;
                    const current = overlay[pixel * 4 ..][0..4];
                    for (0..4) |channel| {
                        const target: f32 = if (channel == 3) 255 else texel[channel];
                        const now: f32 = @floatFromInt(current[channel]);
                        current[channel] = common.toByte(now + (target - now) * alpha);
                    }
                },
                .normals => {
                    const normal_x = texel[3] / 127.5 - 1;
                    const normal_z = texel[1] / 127.5 - 1;
                    const up = @sqrt(@max(1 - normal_x * normal_x - normal_z * normal_z, MIN_NORMAL_UP * MIN_NORMAL_UP));
                    const slope = [2]f32{
                        (normal_x * frame.cos + normal_z * frame.sin) / up,
                        (-normal_x * frame.sin + normal_z * frame.cos) / up,
                    };
                    const weight = texel[0] / 255;
                    const current = slopes[pixel * 2 ..][0..2];
                    for (0..2) |axis| current[axis] += (slope[axis] - current[axis]) * weight;
                },
            }
        }
    }
}
