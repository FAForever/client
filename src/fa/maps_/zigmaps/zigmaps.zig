const std = @import("std");

const py = @import("py");
const bc = @import("bc.zig");
const common = @import("common.zig");
const decalmesh = @import("decalmesh.zig");
const decals = @import("decals.zig");
const surface = @import("surface.zig");

fn Buffer(comptime T: type) type {
    return struct {
        view: py.Py_buffer,

        fn items(self: *@This()) []T {
            const len: usize = @intCast(self.view.len);
            if (len == 0) return &.{};
            return @as([*]T, @ptrCast(@alignCast(self.view.buf)))[0 .. len / @sizeOf(T)];
        }

        fn release(self: *@This()) void {
            py.PyBuffer_Release(&self.view);
        }
    };
}

fn valueError(message: [*:0]const u8) [*c]py.PyObject {
    py.PyErr_SetString(py.PyExc_ValueError, message);
    return null;
}

fn none() [*c]py.PyObject {
    return py.Py_BuildValue("");
}

fn decode_bc(_: [*c]py.PyObject, args: [*c]py.PyObject) callconv(.c) [*c]py.PyObject {
    var data: Buffer(u8) = undefined;
    var out: Buffer(u8) = undefined;
    var offset: py.Py_ssize_t = 0;
    var width: c_int = 0;
    var height: c_int = 0;
    var format: c_int = 0;
    if (py.PyArg_ParseTuple(args, "y*niiiw*", &data.view, &offset, &width, &height, &format, &out.view) == 0) {
        return null;
    }
    defer data.release();
    defer out.release();
    if (format < 1 or format > 3 or width <= 0 or height <= 0 or offset < 0) return valueError("bad arguments");
    const kind: bc.Format = @enumFromInt(format);
    const w: usize = @intCast(width);
    const h: usize = @intCast(height);
    const start: usize = @intCast(offset);
    const needed = ((w + 3) / 4) * ((h + 3) / 4) * bc.blockSize(kind);
    const bytes = data.items();
    if (start + needed > bytes.len) return valueError("truncated image");
    if (out.items().len != w * h * 4) return valueError("output size");
    const state = py.PyEval_SaveThread();
    bc.decode(kind, bytes[start..], w, h, out.items());
    py.PyEval_RestoreThread(state);
    return none();
}

fn draw_decal(_: [*c]py.PyObject, args: [*c]py.PyObject) callconv(.c) [*c]py.PyObject {
    var overlay: Buffer(u8) = undefined;
    var slopes: Buffer(f32) = undefined;
    var texture: Buffer(u8) = undefined;
    var kind: c_int = 0;
    var cols: py.Py_ssize_t = 0;
    var tex_width: c_int = 0;
    var tex_height: c_int = 0;
    var f: [7]f64 = undefined;
    var area: [4]py.Py_ssize_t = undefined;
    if (py.PyArg_ParseTuple(
        args, "iw*w*ny*iiddddddd" ++ "nnnn", &kind, &overlay.view, &slopes.view, &cols, &texture.view,
        &tex_width, &tex_height, &f[0], &f[1], &f[2], &f[3], &f[4], &f[5], &f[6],
        &area[0], &area[1], &area[2], &area[3],
    ) == 0) return null;
    defer overlay.release();
    defer slopes.release();
    defer texture.release();
    if (kind < 1 or kind > 2 or cols <= 0 or tex_width <= 0 or tex_height <= 0) return valueError("bad arguments");
    const decal_kind: decals.Kind = @enumFromInt(kind);
    const width: usize = @intCast(cols);
    const rows = slopes.items().len / (width * 2);
    const image = common.Image{ .pixels = texture.items(), .width = @intCast(tex_width), .height = @intCast(tex_height) };
    if (image.pixels.len != image.width * image.height * 4) return valueError("texture size");
    if (decal_kind == .albedo and overlay.items().len != rows * width * 4) return valueError("overlay size");
    for (area) |side| if (side < 0) return valueError("bad area");
    const bounds = decals.Area{ .left = @intCast(area[0]), .top = @intCast(area[1]), .right = @intCast(area[2]), .bottom = @intCast(area[3]) };
    if (bounds.right > width or bounds.bottom > rows) return valueError("area outside the texture");
    const frame = decals.Frame{
        .x0 = @floatCast(f[1]), .z0 = @floatCast(f[2]), .width = @floatCast(f[3]),
        .depth = @floatCast(f[4]), .cos = @floatCast(f[5]), .sin = @floatCast(f[6]),
    };
    const state = py.PyEval_SaveThread();
    decals.draw(decal_kind, overlay.items(), slopes.items(), width, image, frame, bounds, @floatCast(f[0]));
    py.PyEval_RestoreThread(state);
    return none();
}

fn decal_mesh(_: [*c]py.PyObject, args: [*c]py.PyObject) callconv(.c) [*c]py.PyObject {
    var grid: Buffer(f32) = undefined;
    var decal_values: Buffer(f32) = undefined;
    var cols: py.Py_ssize_t = 0;
    var step: py.Py_ssize_t = 0;
    if (py.PyArg_ParseTuple(args, "y*nny*", &grid.view, &cols, &step, &decal_values.view) == 0) return null;
    defer grid.release();
    defer decal_values.release();
    if (cols <= 1 or step <= 0) return valueError("bad arguments");
    const width: usize = @intCast(cols);
    const heights = grid.items();
    if (heights.len % width != 0 or heights.len / width < 2) return valueError("grid size");
    const allocator = std.heap.c_allocator;
    const state = py.PyEval_SaveThread();
    const mesh = decalmesh.build(allocator, heights, heights.len / width, width, @intCast(step), decal_values.items());
    py.PyEval_RestoreThread(state);
    var built = mesh catch return py.PyErr_NoMemory();
    defer built.deinit(allocator);
    const vertices = std.mem.sliceAsBytes(built.vertices.items);
    const indices = std.mem.sliceAsBytes(built.indices.items);
    return py.Py_BuildValue(
        "(y#y#)", vertices.ptr, @as(py.Py_ssize_t, @intCast(vertices.len)),
        indices.ptr, @as(py.Py_ssize_t, @intCast(indices.len)),
    );
}

fn floatGrid(buffer: *Buffer(f32), cols: py.Py_ssize_t, channels: usize) ?surface.Grid {
    if (cols <= 0) return null;
    const values = buffer.items();
    const width: usize = @intCast(cols);
    if (values.len == 0 or values.len % (width * channels) != 0) return null;
    return .{ .values = values, .cols = width, .channels = channels };
}

fn byteImage(buffer: *Buffer(u8), cols: py.Py_ssize_t) ?common.Image {
    if (cols <= 0) return null;
    const pixels = buffer.items();
    const width: usize = @intCast(cols);
    if (pixels.len == 0 or pixels.len % (width * 4) != 0) return null;
    return .{ .pixels = pixels, .width = width, .height = pixels.len / (width * 4) };
}

fn water(values: []const f32, ramp: []const f32) ?surface.Water {
    if (values.len < 11) return null;
    return .{
        .elevation = values[0], .abyss = values[1], .surface_color = values[2..5].*,
        .color_lerp = values[5..7].*, .sky = values[7..10].*, .sky_amount = values[10], .ramp = ramp,
    };
}

fn resample(_: [*c]py.PyObject, args: [*c]py.PyObject) callconv(.c) [*c]py.PyObject {
    var out: Buffer(f32) = undefined;
    var source: Buffer(f32) = undefined;
    var rows: py.Py_ssize_t = 0;
    var cols: py.Py_ssize_t = 0;
    var source_cols: py.Py_ssize_t = 0;
    var channels: py.Py_ssize_t = 0;
    var centred: c_int = 0;
    if (py.PyArg_ParseTuple(args, "w*nny*nnp", &out.view, &rows, &cols, &source.view, &source_cols, &channels, &centred) == 0) return null;
    defer out.release();
    defer source.release();
    if (rows <= 0 or cols <= 0 or channels <= 0) return valueError("bad arguments");
    const from = floatGrid(&source, source_cols, @intCast(channels)) orelse return valueError("source size");
    const r: usize = @intCast(rows);
    const c: usize = @intCast(cols);
    if (out.items().len != r * c * from.channels) return valueError("output size");
    const state = py.PyEval_SaveThread();
    surface.resample(out.items(), r, c, from, centred != 0);
    py.PyEval_RestoreThread(state);
    return none();
}

fn blend_strata(_: [*c]py.PyObject, args: [*c]py.PyObject) callconv(.c) [*c]py.PyObject {
    var albedo: Buffer(u8) = undefined;
    var tile_tuple: [*c]py.PyObject = null;
    var mask_buffers: [2]Buffer(u8) = undefined;
    var fallback_buffer: Buffer(u8) = undefined;
    var cols: py.Py_ssize_t = 0;
    var mask_cols: [2]py.Py_ssize_t = undefined;
    var fallback_cols: py.Py_ssize_t = 0;
    if (py.PyArg_ParseTuple(
        args, "w*nOy*ny*ny*n", &albedo.view, &cols, &tile_tuple, &mask_buffers[0].view, &mask_cols[0],
        &mask_buffers[1].view, &mask_cols[1], &fallback_buffer.view, &fallback_cols,
    ) == 0) return null;
    defer albedo.release();
    defer mask_buffers[0].release();
    defer mask_buffers[1].release();
    defer fallback_buffer.release();
    if (py.PyTuple_Check(tile_tuple) == 0 or py.PyTuple_Size(tile_tuple) != 10) return valueError("10 tiles");
    var tile_buffers: [10]Buffer(f32) = undefined;
    var taken: usize = 0;
    defer for (tile_buffers[0..taken]) |*buffer| buffer.release();
    var tiles: [10]?surface.Tile = undefined;
    for (0..10) |i| {
        if (py.PyObject_GetBuffer(py.PyTuple_GetItem(tile_tuple, @intCast(i)), &tile_buffers[i].view, py.PyBUF_SIMPLE) != 0) return null;
        taken += 1;
        const values = tile_buffers[i].items();
        const size = std.math.sqrt(values.len / 4);
        if (values.len != 0 and size * size * 4 != values.len) return valueError("tiles must be square");
        tiles[i] = if (values.len == 0) null else .{ .values = values, .size = size };
    }
    var masks: [2]common.Image = undefined;
    var mask_count: usize = 0;
    for (0..2) |m| {
        if (mask_buffers[m].items().len == 0) break;
        masks[m] = byteImage(&mask_buffers[m], mask_cols[m]) orelse return valueError("mask size");
        mask_count += 1;
    }
    const fallback = byteImage(&fallback_buffer, fallback_cols) orelse return valueError("fallback size");
    if (cols <= 0) return valueError("bad arguments");
    const c: usize = @intCast(cols);
    const rows = albedo.items().len / (c * 3);
    if (rows * c * 3 != albedo.items().len) return valueError("albedo size");
    const state = py.PyEval_SaveThread();
    surface.blendStrata(albedo.items(), rows, c, tiles, masks[0..mask_count], fallback);
    py.PyEval_RestoreThread(state);
    return none();
}

fn light_surface(_: [*c]py.PyObject, args: [*c]py.PyObject) callconv(.c) [*c]py.PyObject {
    var out: Buffer(u8) = undefined;
    var albedo: Buffer(u8) = undefined;
    var overlay: Buffer(u8) = undefined;
    var slopes: Buffer(f32) = undefined;
    var heights: Buffer(f32) = undefined;
    var lighting: Buffer(f32) = undefined;
    var water_values: Buffer(f32) = undefined;
    var ramp: Buffer(f32) = undefined;
    var cols: py.Py_ssize_t = 0;
    var heights_cols: py.Py_ssize_t = 0;
    if (py.PyArg_ParseTuple(
        args, "w*ny*y*y*y*ny*y*y*", &out.view, &cols, &albedo.view, &overlay.view, &slopes.view,
        &heights.view, &heights_cols, &lighting.view, &water_values.view, &ramp.view,
    ) == 0) return null;
    defer out.release();
    defer albedo.release();
    defer overlay.release();
    defer slopes.release();
    defer heights.release();
    defer lighting.release();
    defer water_values.release();
    defer ramp.release();
    if (cols <= 0) return valueError("bad arguments");
    const c: usize = @intCast(cols);
    const rows = out.items().len / (c * 4);
    if (rows * c * 4 != out.items().len or albedo.items().len != rows * c * 3) return valueError("image sizes");
    if (slopes.items().len != rows * c * 2) return valueError("slopes size");
    if (overlay.items().len != 0 and overlay.items().len != rows * c * 4) return valueError("overlay size");
    const height_grid = floatGrid(&heights, heights_cols, 1) orelse return valueError("heights size");
    const l = lighting.items();
    if (l.len != 13) return valueError("13 lighting values");
    const light = surface.Lighting{
        .multiplier = l[0], .sun = l[1..4].*, .sun_color = l[4..7].*, .ambience = l[7..10].*, .shadow = l[10..13].*,
    };
    const under = water(water_values.items(), ramp.items());
    if (under != null and under.?.ramp.len < 8) return valueError("water without its ramp");
    const state = py.PyEval_SaveThread();
    surface.light(out.items(), rows, c, albedo.items(), overlay.items(), slopes.items(), height_grid, light, under);
    py.PyEval_RestoreThread(state);
    return none();
}

fn encode_normals(_: [*c]py.PyObject, args: [*c]py.PyObject) callconv(.c) [*c]py.PyObject {
    var out: Buffer(u8) = undefined;
    var slopes: Buffer(f32) = undefined;
    var heights: Buffer(f32) = undefined;
    var water_values: Buffer(f32) = undefined;
    var ramp: Buffer(f32) = undefined;
    var cols: py.Py_ssize_t = 0;
    var heights_cols: py.Py_ssize_t = 0;
    if (py.PyArg_ParseTuple(
        args, "w*ny*y*ny*y*", &out.view, &cols, &slopes.view, &heights.view, &heights_cols,
        &water_values.view, &ramp.view,
    ) == 0) return null;
    defer out.release();
    defer slopes.release();
    defer heights.release();
    defer water_values.release();
    defer ramp.release();
    if (cols <= 0) return valueError("bad arguments");
    const c: usize = @intCast(cols);
    const rows = out.items().len / (c * 4);
    if (rows * c * 4 != out.items().len or slopes.items().len != rows * c * 2) return valueError("image sizes");
    const height_grid = floatGrid(&heights, heights_cols, 1) orelse return valueError("heights size");
    const state = py.PyEval_SaveThread();
    surface.encodeNormals(out.items(), rows, c, slopes.items(), height_grid, water(water_values.items(), ramp.items()));
    py.PyEval_RestoreThread(state);
    return none();
}

fn relief(_: [*c]py.PyObject, args: [*c]py.PyObject) callconv(.c) [*c]py.PyObject {
    var out: Buffer(u8) = undefined;
    var slopes: Buffer(f32) = undefined;
    var coarse: Buffer(f32) = undefined;
    var preview: Buffer(u8) = undefined;
    var cols: py.Py_ssize_t = 0;
    var slopes_cols: py.Py_ssize_t = 0;
    var coarse_cols: py.Py_ssize_t = 0;
    var preview_cols: py.Py_ssize_t = 0;
    var sun: [3]f64 = undefined;
    if (py.PyArg_ParseTuple(
        args, "w*ny*ny*ny*nddd", &out.view, &cols, &slopes.view, &slopes_cols, &coarse.view,
        &coarse_cols, &preview.view, &preview_cols, &sun[0], &sun[1], &sun[2],
    ) == 0) return null;
    defer out.release();
    defer slopes.release();
    defer coarse.release();
    defer preview.release();
    if (cols <= 0) return valueError("bad arguments");
    const c: usize = @intCast(cols);
    const rows = out.items().len / (c * 4);
    if (rows * c * 4 != out.items().len) return valueError("output size");
    const fine = floatGrid(&slopes, slopes_cols, 2) orelse return valueError("slopes size");
    const rough = floatGrid(&coarse, coarse_cols, 2) orelse return valueError("coarse slopes size");
    const picture = byteImage(&preview, preview_cols) orelse return valueError("preview size");
    if (rough.cols != picture.width or rough.rows() != picture.height) return valueError("coarse slopes size");
    const direction = [3]f32{ @floatCast(sun[0]), @floatCast(sun[1]), @floatCast(sun[2]) };
    const state = py.PyEval_SaveThread();
    surface.relief(out.items(), rows, c, fine, rough, picture, direction);
    py.PyEval_RestoreThread(state);
    return none();
}

var methods = [_]py.PyMethodDef{
    .{ .ml_name = "decode_bc", .ml_meth = decode_bc, .ml_flags = py.METH_VARARGS, .ml_doc = null },
    .{ .ml_name = "draw_decal", .ml_meth = draw_decal, .ml_flags = py.METH_VARARGS, .ml_doc = null },
    .{ .ml_name = "decal_mesh", .ml_meth = decal_mesh, .ml_flags = py.METH_VARARGS, .ml_doc = null },
    .{ .ml_name = "resample", .ml_meth = resample, .ml_flags = py.METH_VARARGS, .ml_doc = null },
    .{ .ml_name = "blend_strata", .ml_meth = blend_strata, .ml_flags = py.METH_VARARGS, .ml_doc = null },
    .{ .ml_name = "light_surface", .ml_meth = light_surface, .ml_flags = py.METH_VARARGS, .ml_doc = null },
    .{ .ml_name = "encode_normals", .ml_meth = encode_normals, .ml_flags = py.METH_VARARGS, .ml_doc = null },
    .{ .ml_name = "relief", .ml_meth = relief, .ml_flags = py.METH_VARARGS, .ml_doc = null },
    .{ .ml_name = null, .ml_meth = null, .ml_flags = 0, .ml_doc = null },
};

var module = py.PyModuleDef{
    .m_base = py.PyModuleDef_Base{
        .ob_base = .{
            .unnamed_0 = .{ .ob_refcnt_full = 1 },
            .ob_type = null,
        },
        .m_init = null,
        .m_index = 0,
        .m_copy = null,
    },
    .m_name = "zigmaps",
    .m_doc = null,
    .m_size = -1,
    .m_methods = &methods,
    .m_slots = null,
    .m_traverse = null,
    .m_clear = null,
    .m_free = null,
};

pub export fn PyInit_zigmaps() [*c]py.PyObject {
    return py.PyModule_Create(&module);
}
