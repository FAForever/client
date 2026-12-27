//! BC1, BC2 and BC3 (DXT1, DXT3, DXT5) blocks to RGBA bytes, with the arithmetic of dds.py.

pub const Format = enum(u8) { bc1 = 1, bc2 = 2, bc3 = 3 };

pub fn blockSize(format: Format) usize {
    return if (format == .bc1) 8 else 16;
}

pub fn decode(format: Format, data: []const u8, width: usize, height: usize, out: []u8) void {
    const blocks_across = (width + 3) / 4;
    const blocks_down = (height + 3) / 4;
    const size = blockSize(format);
    for (0..blocks_down) |by| {
        for (0..blocks_across) |bx| {
            const block = data[(by * blocks_across + bx) * size ..][0..size];
            var pixels: [16][4]u8 = undefined;
            switch (format) {
                .bc1 => colors(block[0..8], false, &pixels),
                .bc2 => {
                    colors(block[8..16], true, &pixels);
                    for (0..16) |i| {
                        const nibble = (block[i / 2] >> @intCast(4 * (i % 2))) & 15;
                        pixels[i][3] = nibble * 17;
                    }
                },
                .bc3 => {
                    colors(block[8..16], true, &pixels);
                    alpha(block[0..8], &pixels);
                },
            }
            for (0..4) |row| {
                const y = by * 4 + row;
                if (y >= height) break;
                for (0..4) |col| {
                    const x = bx * 4 + col;
                    if (x >= width) break;
                    @memcpy(out[(y * width + x) * 4 ..][0..4], &pixels[row * 4 + col]);
                }
            }
        }
    }
}

fn colors(block: *const [8]u8, four_colors: bool, pixels: *[16][4]u8) void {
    const c0: u16 = @as(u16, block[0]) | @as(u16, block[1]) << 8;
    const c1: u16 = @as(u16, block[2]) | @as(u16, block[3]) << 8;
    var palette: [4][4]u16 = undefined;
    for ([_]u16{ c0, c1 }, 0..) |color, i| {
        palette[i] = .{ (color >> 11 & 31) * 255 / 31, (color >> 5 & 63) * 255 / 63, (color & 31) * 255 / 31, 255 };
    }
    const opaque_block = four_colors or c0 > c1;
    for (0..4) |channel| {
        const p0 = palette[0][channel];
        const p1 = palette[1][channel];
        palette[2][channel] = if (opaque_block) (2 * p0 + p1) / 3 else (p0 + p1) / 2;
        palette[3][channel] = if (opaque_block) (p0 + 2 * p1) / 3 else 0;
    }
    const indices: u32 = @as(u32, block[4]) | @as(u32, block[5]) << 8 | @as(u32, block[6]) << 16 | @as(u32, block[7]) << 24;
    for (0..16) |i| {
        const index = (indices >> @intCast(2 * i)) & 3;
        for (0..4) |channel| pixels[i][channel] = @intCast(palette[index][channel]);
    }
}

fn alpha(block: *const [8]u8, pixels: *[16][4]u8) void {
    const a0: u16 = block[0];
    const a1: u16 = block[1];
    var palette: [8]u16 = .{ a0, a1, 0, 0, 0, 0, 0, 255 };
    if (a0 > a1) {
        for (1..7) |step| palette[step + 1] = ((7 - @as(u16, @intCast(step))) * a0 + @as(u16, @intCast(step)) * a1) / 7;
    } else {
        for (1..5) |step| palette[step + 1] = ((5 - @as(u16, @intCast(step))) * a0 + @as(u16, @intCast(step)) * a1) / 5;
        palette[6] = 0;
    }
    var bits: u64 = 0;
    for (0..6) |byte| bits |= @as(u64, block[2 + byte]) << @intCast(8 * byte);
    for (0..16) |i| pixels[i][3] = @intCast(palette[(bits >> @intCast(3 * i)) & 7]);
}
