const std = @import("std");

const structs = @import("structs.zig");
const utils = @import("utils.zig");

const Allocator = std.mem.Allocator;

const Chatline = structs.Chatline;
const Command = structs.Command;
const Drawing = structs.Drawing;
const GameResult = structs.GameResult;
const GameStats = structs.GameStats;
const Luatable = structs.LuaTable;
const LuaValue = structs.LuaValue;
const ParseError = structs.ParseError;
const PauseRequest = structs.PauseRequest;
const Desync = structs.Desync;

const OrderKind = struct {
    tick: u32,
    cmd_type: u8,
};

const Checksum = struct {
    tick: u32,
    source: u8,
    digest: [16]u8,

    fn before(_: void, a: Checksum, b: Checksum) bool {
        return a.tick < b.tick;
    }
};
const Ping = structs.Ping;
const PlayerGameStats = structs.PlayerGameStats;
const Point = structs.Point;
const Reclaim = structs.Reclaim;
const ResourceGift = structs.ResourceGift;
const SiloBuild = structs.SiloBuild;
const UnitGift = structs.UnitGift;

const LUA_TYPE = @import("replayformat.zig").LUA_TYPE;
const STITARGET = @import("replayformat.zig").STITARGET;
const CommandType = @import("replayformat.zig").UnitCommandType;
const UnitRole = @import("replayformat.zig").UnitRole;
const EntityFamily = @import("replayformat.zig").EntityFamily;
const entity_serial_mask = @import("replayformat.zig").entity_serial_mask;
const Operation = @import("replayformat.zig").Operation;

const SliceIterator = @import("sliceiterator.zig").SliceIterator;

pub fn parse(replay_buf: []u8, allocator: Allocator) ParseError!Parser {
    var iterator = SliceIterator.from_slice(replay_buf);
    var result = Parser.init(&iterator, allocator);
    errdefer result.deinit(allocator);
    try result.parse();
    return result;
}

pub const HeaderData = struct {
    const Self = @This();

    patch: []const u8,
    version: []const u8,
    mods: LuaValue,
    scenario_info: LuaValue,
    players: std.array_hash_map.Auto(u8, []const u8),
    observers: std.array_hash_map.Auto(usize, []const u8),
    armies: std.array_hash_map.Auto(u8, LuaValue),
    army_positions: std.AutoHashMap(u8, u8),
    random_seed: u32,

    pub fn init(allocator: Allocator) Self {
        return Self{
            .patch = "",
            .version = "",
            .mods = LuaValue.nil,
            .scenario_info = LuaValue.nil,
            .players = .empty,
            .observers = .empty,
            .armies = .empty,
            .army_positions = std.AutoHashMap(u8, u8).init(allocator),
            .random_seed = 0,
        };
    }
    pub fn deinit(self: *Self, allocator: Allocator) void {
        self.players.deinit(allocator);
        self.observers.deinit(allocator);

        self.mods.deinit(allocator);
        self.scenario_info.deinit(allocator);

        for (self.armies.values()) |*value| {
            value.deinit(allocator);
        }
        self.armies.deinit(allocator);
        self.army_positions.deinit();
    }
};

pub const BodyData = struct {
    const Self = @This();

    ticks: u32,
    commands: std.AutoHashMap(u8, std.ArrayList(Command)),
    points: std.ArrayList(Point),
    chatlines: std.ArrayList(Chatline),
    lastticks: std.AutoHashMap(u8, u32),
    chart_data: std.AutoHashMap(u8, std.ArrayList(u32)),
    game_stats: ?std.json.Parsed(GameStats) = null,
    game_results: std.ArrayList(GameResult),
    pings: std.ArrayList(Ping),
    silo_builds: std.ArrayList(SiloBuild),
    reclaims: std.ArrayList(Reclaim),
    resource_gifts: std.ArrayList(ResourceGift),
    unit_gifts: std.ArrayList(UnitGift),
    pauses: std.ArrayList(PauseRequest),
    drawings: std.ArrayList(Drawing),
    desyncs: std.ArrayList(Desync),

    pub fn init(allocator: Allocator) Self {
        return Self{
            .ticks = 0,
            .commands = std.AutoHashMap(u8, std.ArrayList(Command)).init(allocator),
            .points = .empty,
            .chatlines = .empty,
            .lastticks = std.AutoHashMap(u8, u32).init(allocator),
            .chart_data = std.AutoHashMap(u8, std.ArrayList(u32)).init(allocator),
            .game_results = .empty,
            .pings = .empty,
            .silo_builds = .empty,
            .reclaims = .empty,
            .resource_gifts = .empty,
            .unit_gifts = .empty,
            .pauses = .empty,
            .drawings = .empty,
            .desyncs = .empty,
        };
    }

    pub fn deinit(self: *Self, allocator: Allocator) void {
        var commands_iterator = self.commands.valueIterator();
        while (commands_iterator.next()) |array| {
            for (array.items) |command| {
                command.deinit(allocator);
            }
            array.*.deinit(allocator);
        }
        self.commands.deinit();

        self.points.deinit(allocator);
        self.chatlines.deinit(allocator);
        self.lastticks.deinit();

        var chart_iterator = self.chart_data.valueIterator();
        while (chart_iterator.next()) |chart_entry| {
            chart_entry.deinit(allocator);
        }
        self.chart_data.deinit();
        if (self.game_stats) |stats| {
            stats.deinit();
        }
        self.game_results.deinit(allocator);
        self.pings.deinit(allocator);
        self.silo_builds.deinit(allocator);
        self.reclaims.deinit(allocator);
        self.resource_gifts.deinit(allocator);
        self.unit_gifts.deinit(allocator);
        self.pauses.deinit(allocator);
        for (self.drawings.items) |drawing| {
            drawing.deinit(allocator);
        }
        self.drawings.deinit(allocator);
        self.desyncs.deinit(allocator);
    }
};

pub const Parser = struct {
    const Self = @This();

    player_source: ?u8 = null,
    checksums: std.ArrayList(Checksum) = .empty,
    prev_orders: [256]?OrderKind = @splat(null),
    latest_commands: std.AutoHashMap(u64, usize),
    // units of every order, to tell the roles of ordered units once the game is parsed
    group_units: std.ArrayList(u32) = .empty,
    group_ranges: std.ArrayList([2]usize) = .empty,
    latest_groups: std.AutoHashMap(u64, u32),
    unit_roles: std.AutoHashMap(u32, u8),
    point_groups: std.ArrayList(u32) = .empty,

    replay_buf: *SliceIterator,
    header_data: HeaderData,
    body_data: BodyData,

    allocator: Allocator,

    pub fn init(replay_buf: *SliceIterator, allocator: Allocator) Self {
        return Self{
            .replay_buf = replay_buf,
            .header_data = HeaderData.init(allocator),
            .body_data = BodyData.init(allocator),
            .latest_commands = std.AutoHashMap(u64, usize).init(allocator),
            .latest_groups = std.AutoHashMap(u64, u32).init(allocator),
            .unit_roles = std.AutoHashMap(u32, u8).init(allocator),
            .allocator = allocator,
        };
    }

    pub fn deinit(self: *Self, allocator: Allocator) void {
        self.header_data.deinit(allocator);
        self.body_data.deinit(allocator);
        self.latest_commands.deinit();
        self.group_units.deinit(allocator);
        self.group_ranges.deinit(allocator);
        self.latest_groups.deinit();
        self.unit_roles.deinit();
        self.point_groups.deinit(allocator);
        self.checksums.deinit(allocator);
    }

    pub fn pin_lasttick(self: *Self, player: u8) ParseError!void {
        try self.body_data.lastticks.put(player, self.body_data.ticks);
    }

    pub fn process_command_target(self: *Self, command_type: u8, group: u32) ParseError!void {
        const stitarget: STITARGET = @enumFromInt(self.replay_buf.next().?);

        switch (stitarget) {
            STITARGET.Position => {
                const x = utils.cast_float32(self.replay_buf.ptr[0..4]);
                const y = utils.cast_float32(self.replay_buf.ptr[8..12]);
                self.replay_buf.ignoreMany(4 * 3);
                try self.body_data.points.append(
                    self.allocator,
                    Point{
                        .tick = self.body_data.ticks,
                        .x = x,
                        .y = y,
                        .cmd_type = command_type,
                        .source = self.player_source.?,
                    },
                );
                try self.point_groups.append(self.allocator, group);
            },
            STITARGET.Entity => {
                const entity = self.replay_buf.read_uint32();
                if (command_type == @intFromEnum(CommandType.Reclaim) and
                    entity >> 28 == EntityFamily.prop)
                {
                    try self.body_data.reclaims.append(self.allocator, .{
                        .tick = self.body_data.ticks,
                        .source = self.player_source.?,
                        .prop = entity & entity_serial_mask,
                    });
                }
            },
            STITARGET.NONE => {},
        }
    }

    pub fn append_chart_data(self: *Self, player: u8) ParseError!void {
        if (self.body_data.chart_data.getPtr(player)) |list| {
            try list.append(self.allocator, self.body_data.ticks);
        } else {
            var list: std.ArrayList(u32) = .empty;
            try list.append(self.allocator, self.body_data.ticks);
            try self.body_data.chart_data.put(player, list);
        }
    }

    fn process_formation(self: *Self) void {
        const formation = self.replay_buf.read_int(i32);
        if (formation != -1) {
            self.replay_buf.ignoreMany(4 * 5);
        }
    }

    fn process_issue_command(self: *Self, player: u8, factory_command: bool) ParseError!void {
        const units_num = self.replay_buf.read_uint32();
        const units_start = self.group_units.items.len;
        for (0..units_num) |_| {
            try self.group_units.append(self.allocator, self.replay_buf.read_uint32());
        }
        const cmd_id = self.replay_buf.read_uint32();
        self.replay_buf.ignoreMany(4);
        const cmd_type = self.replay_buf.next().?;
        const group = try self.add_unit_group(player, cmd_id, cmd_type, units_start, factory_command);

        const order = OrderKind{ .tick = self.body_data.ticks, .cmd_type = cmd_type };
        const prev = self.prev_orders[player];
        if (prev == null or prev.?.tick != order.tick or prev.?.cmd_type != order.cmd_type) {
            try self.append_chart_data(player);
        }
        self.prev_orders[player] = order;

        self.replay_buf.ignoreMany(4);
        try self.process_command_target(cmd_type, group);
        self.replay_buf.ignoreNext();
        self.process_formation();

        const blueprint = self.replay_buf.read_string();
        self.replay_buf.ignoreMany(4);
        const count = self.replay_buf.read_int(i32);
        self.replay_buf.ignoreMany(4);
        const upgrades = try parse_next(self.replay_buf, self.allocator);
        if (upgrades.as_bool()) {
            self.replay_buf.ignoreNext();
        }
        if (self.body_data.commands.getPtr(player)) |commands_list| {
            try self.latest_commands.put(command_key(player, cmd_id), commands_list.items.len);
            try commands_list.append(
                self.allocator,
                .{
                    .blueprint = blueprint,
                    .cmd_type = cmd_type,
                    .tick = self.body_data.ticks,
                    .upgrades = upgrades,
                    .count = count,
                },
            );
        }
    }

    const rally_group = std.math.maxInt(u32);
    const unknown_group = rally_group - 1;

    fn add_unit_group(
        self: *Self,
        player: u8,
        cmd_id: u32,
        cmd_type: u8,
        units_start: usize,
        factory_command: bool,
    ) ParseError!u32 {
        const role: u8 = if (factory_command) UnitRole.factory else switch (cmd_type) {
            @intFromEnum(CommandType.BuildMobile) => UnitRole.engineer,
            @intFromEnum(CommandType.BuildFactory) => UnitRole.factory,
            @intFromEnum(CommandType.Upgrade) => UnitRole.structure,
            else => 0,
        };
        if (role != 0) {
            for (self.group_units.items[units_start..]) |unit| {
                const entry = try self.unit_roles.getOrPut(unit);
                entry.value_ptr.* = if (entry.found_existing) entry.value_ptr.* | role else role;
            }
        }
        // positions of a factory's orders like this one are its rally points
        var group: u32 = rally_group;
        if (factory_command) {
            self.group_units.shrinkRetainingCapacity(units_start);
        } else {
            group = @intCast(self.group_ranges.items.len);
            try self.group_ranges.append(
                self.allocator,
                .{ units_start, self.group_units.items.len },
            );
        }
        try self.latest_groups.put(command_key(player, cmd_id), group);
        return group;
    }

    fn assign_roles(self: *Self) ParseError!void {
        const group_roles = try self.allocator.alloc(u8, self.group_ranges.items.len);
        defer self.allocator.free(group_roles);
        for (self.group_ranges.items, group_roles) |range, *roles| {
            roles.* = 0;
            for (self.group_units.items[range[0]..range[1]]) |unit| {
                roles.* |= self.unit_roles.get(unit) orelse UnitRole.army;
            }
        }
        for (self.body_data.points.items, self.point_groups.items) |*point, group| {
            point.roles = switch (group) {
                rally_group => UnitRole.rally,
                unknown_group => 0,
                else => group_roles[group],
            };
        }
    }

    fn command_key(player: u8, cmd_id: u32) u64 {
        return (@as(u64, player) << 32) | cmd_id;
    }

    fn change_command_count(self: *Self, player: u8, sign: i32) void {
        const cmd_id = self.replay_buf.read_uint32();
        const delta = self.replay_buf.read_int(i32);
        const index = self.latest_commands.get(command_key(player, cmd_id)) orelse return;
        const commands_list = self.body_data.commands.getPtr(player) orelse return;
        commands_list.items[index].count +%= sign *% delta;
    }

    fn append_chatline(self: *Self, lua: LuaValue) ParseError!void {
        if (!lua.table.contains(.{ .string = "Msg" })) {
            return;
        }
        const msg = lua.table.get(.{ .string = "Msg" }).?;

        const from_ = lua.table.get(.{ .string = "From" }).?.number - 1;
        const from: i8 = @intFromFloat(from_);
        if (from < 0 or self.header_data.armies.get(@as(u8, @intCast(from))) == null) {
            return;
        }

        const sender = lua.table.get(.{ .string = "Sender" });
        const to = msg.table.get(.{ .string = "to" });
        const text = msg.table.get(.{ .string = "text" });

        inline for ([2]?LuaValue{ sender, text }) |field| {
            if (field == null or std.meta.activeTag(field.?) != .string) {
                return;
            }
        }

        const recipient = switch (to orelse return) {
            .string => |name| name,
            .number => |army_num| blk: {
                if (army_num < 1 or army_num > 256) {
                    return;
                }
                break :blk self.header_data.players.get(@intFromFloat(army_num - 1)) orelse return;
            },
            else => return,
        };

        const army_table = self.header_data.armies.get(@as(u8, @intCast(from))).?.table;
        const player_name = army_table.get(.{ .string = "PlayerName" }).?.string;
        if (std.mem.eql(u8, sender.?.string, player_name)) {
            try self.body_data.chatlines.append(
                self.allocator,
                .{
                    .tick = self.body_data.ticks,
                    .sender = player_name,
                    .to = recipient,
                    .text = text.?.string,
                    .army_num = from,
                },
            );
        }
    }

    // chat in observer mode, from observers and from defeated players, is only recorded this way,
    // other chat also comes as GiveResourcesToPlayer, which older replays only have
    // a brush stroke shared with allies, its samples are x, height and z of each point
    fn append_drawing(self: *Self, lua: LuaValue) ParseError!void {
        if (lua != .table) return;
        const painting = lua.table.get(.{ .string = "ShareablePainting" }) orelse return;
        if (painting != .table) return;
        const samples = painting.table.get(.{ .string = "Samples" }) orelse return;
        if (samples != .table) return;
        const count = samples.table.count();
        if (count % 3 != 0) return;

        for (0..count) |index| {
            const value = samples.table.get(.{ .number = @floatFromInt(index + 1) }) orelse return;
            if (value != .number) return;
        }

        const points = try self.allocator.alloc(f32, count / 3 * 2);
        errdefer self.allocator.free(points);
        var point: usize = 0;
        for (0..count) |index| {
            if (index % 3 == 1) continue;
            points[point] = samples.table.get(.{ .number = @floatFromInt(index + 1) }).?.number;
            point += 1;
        }
        try self.body_data.drawings.append(self.allocator, .{
            .tick = self.body_data.ticks,
            .source = self.player_source.?,
            .points = points,
        });
    }

    fn append_observer_chatline(self: *Self, lua: LuaValue) ParseError!void {
        if (lua != .table) return;
        const msg = lua.table.get(.{ .string = "Msg" }) orelse return;
        if (msg != .table) return;
        const observer = msg.table.get(.{ .string = "Observer" }) orelse return;
        if (!observer.as_bool()) return;
        const text = msg.table.get(.{ .string = "text" }) orelse return;
        if (text != .string) return;

        const source = self.player_source.?;
        const sender = self.header_data.players.get(source) orelse
            self.header_data.observers.get(source) orelse return;
        try self.body_data.chatlines.append(
            self.allocator,
            .{
                .tick = self.body_data.ticks,
                .sender = sender,
                .to = "observers",
                .text = text.string,
                .army_num = if (self.header_data.armies.contains(source)) source else -1,
            },
        );
    }

    // callbacks number armies from 1 in the order of the replay header
    fn army_of(self: *Self, value: ?LuaValue) ?u8 {
        const number = switch (value orelse return null) {
            .number => |number| number,
            else => return null,
        };
        if (number < 1 or number > 256) return null;
        return self.header_data.army_positions.get(@intFromFloat(number - 1));
    }

    fn append_team_event(
        self: *Self,
        function: []const u8,
        lua: LuaValue,
        units: u32,
    ) ParseError!void {
        if (lua != .table or lua.table.contains(.{ .string = "Msg" })) return;
        const army = self.army_of(lua.table.get(.{ .string = "From" })) orelse return;
        const tick = self.body_data.ticks;
        const to = self.army_of(lua.table.get(.{ .string = "To" })) orelse return;
        if (to == army) return;
        if (std.mem.eql(u8, function, "GiveUnitsToPlayer")) {
            if (units == 0) return;
            try self.body_data.unit_gifts.append(
                self.allocator,
                .{ .tick = tick, .army = army, .to = to, .units = units },
            );
            return;
        }

        const mass = lua.table.get(.{ .string = "Mass" }) orelse return;
        const energy = lua.table.get(.{ .string = "Energy" }) orelse return;
        if (mass != .number or energy != .number) return;
        if (mass.number <= 0 and energy.number <= 0) return;
        try self.body_data.resource_gifts.append(self.allocator, .{
            .tick = tick,
            .army = army,
            .to = to,
            .mass = mass.number,
            .energy = energy.number,
        });
    }

    fn process_lua_sim_callback(self: *Self, callback_size: u16) ParseError!void {
        const left_before = self.replay_buf.len;

        const function = self.replay_buf.read_string();
        const lua = try parse_next(self.replay_buf, self.allocator);
        defer lua.deinit(self.allocator);

        const left_after = self.replay_buf.len;
        var left = callback_size - (left_before - left_after);
        // the callback's units, e.g. the ones given to a teammate
        var units: u32 = 0;
        if (left >= 4) {
            units = self.replay_buf.read_uint32();
            left -= 4;
        }
        self.replay_buf.ignoreMany(left);

        if (std.mem.eql(u8, function, "GiveResourcesToPlayer")) {
            try self.append_chatline(lua);
            try self.append_team_event(function, lua, units);
        } else if (std.mem.eql(u8, function, "GiveUnitsToPlayer")) {
            try self.append_team_event(function, lua, units);
        } else if (std.mem.eql(u8, function, "SendChatMessage")) {
            try self.append_observer_chatline(lua);
        } else if (std.mem.eql(u8, function, "SharePaintingBrushStroke")) {
            try self.append_drawing(lua);
        } else if (std.mem.eql(u8, function, "ModeratorEvent")) {
            try self.process_moderator_event(lua);
        } else if (std.mem.eql(u8, function, "SpawnPing") or
            std.mem.eql(u8, function, "SpawnSpecialPing"))
        {
            try self.append_ping(lua);
        }
    }

    fn append_ping(self: *Self, lua: LuaValue) ParseError!void {
        if (lua != .table) return;
        const owner = lua.table.get(.{ .string = "Owner" }) orelse return;
        const kind = lua.table.get(.{ .string = "Type" }) orelse return;
        const location = lua.table.get(.{ .string = "Location" }) orelse return;
        if (owner != .number or kind != .string or location != .table) return;
        if (owner.number < 0 or owner.number > 255) return;

        const x = location.table.get(.{ .number = 1 }) orelse return;
        const y = location.table.get(.{ .number = 3 }) orelse return;
        if (x != .number or y != .number) return;

        const army = self.header_data.army_positions.get(@intFromFloat(owner.number)) orelse return;
        var text: []const u8 = "";
        if (lua.table.get(.{ .string = "Name" })) |name| {
            if (name == .string) {
                text = name.string;
            }
        }
        try self.body_data.pings.append(self.allocator, .{
            .tick = self.body_data.ticks,
            .army = army,
            .kind = kind.string,
            .x = x.number,
            .y = y.number,
            .text = text,
        });
    }

    fn append_game_result(self: *Self, data: []const u8) ParseError!void {
        var parts = std.mem.splitScalar(u8, data, ',');
        const position = std.fmt.parseInt(u8, parts.first(), 10) catch return;
        const outcome = parts.next() orelse return;
        if (position == 0) return;

        const army = self.header_data.army_positions.get(position - 1) orelse return;
        for (self.body_data.game_results.items) |item| {
            if (item.army == army) return;
        }
        try self.body_data.game_results.append(self.allocator, .{
            .tick = self.body_data.ticks,
            .army = army,
            .result = outcome[0 .. std.mem.indexOfScalar(u8, outcome, ' ') orelse outcome.len],
        });
    }

    fn process_info_pair(self: *Self, pair_size: u16) ParseError!void {
        var pair = SliceIterator.from_slice(self.replay_buf.ptr[0..pair_size]);
        self.replay_buf.ignoreMany(pair_size);
        if (pair.len < 4) return;
        const entity_id = pair.read_uint32();
        const name = pair.read_string();
        const value = pair.read_string();

        const kind: []const u8 = if (std.mem.eql(u8, name, "SiloBuildNuke"))
            "nuke"
        else if (std.mem.eql(u8, name, "SiloBuildTactical"))
            "tactical"
        else
            return;
        if (!std.mem.eql(u8, value, "add")) return;

        const position: u8 = @truncate(entity_id >> 20);
        const army = self.header_data.army_positions.get(position) orelse return;
        try self.body_data.silo_builds.append(self.allocator, .{
            .tick = self.body_data.ticks,
            .army = army,
            .kind = kind,
        });
    }

    fn process_moderator_event(self: *Self, lua: LuaValue) ParseError!void {
        const message = lua.table.get(.{ .string = "Message" }).?.string;
        const result_prefix = "GpgNetSend with command 'GameResult' and data '";
        if (std.mem.startsWith(u8, message, result_prefix)) {
            return self.append_game_result(message[result_prefix.len..]);
        }
        if (self.body_data.game_stats != null) {
            return;
        }
        if (message.len > 35 and
            std.mem.eql(u8, message[0..35], "GpgNetSend with command 'JsonStats'"))
        {
            const parse_options: std.json.ParseOptions = .{
                .allocate = .alloc_always,
                .ignore_unknown_fields = true,
            };
            const game_stats = std.json.parseFromSlice(
                GameStats,
                self.allocator,
                message[46 .. message.len - 2],
                parse_options,
            ) catch return ParseError.ValueError;
            self.body_data.game_stats = game_stats;
        }
    }

    pub fn parse(self: *Self) ParseError!void {
        try self.parse_header();
        try self.parse_body();
    }

    pub fn parse_body(
        self: *Self,
    ) ParseError!void {
        for (0..self.header_data.players.count()) |i| {
            const list: std.ArrayList(Command) = .empty;
            try self.body_data.commands.put(@as(u8, @intCast(i)), list);
        }
        const moved_cmd = @intFromEnum(CommandType.MovePreviouslyIssuedCommand);
        while (self.replay_buf.len >= 3) {
            const message_op: Operation = @enumFromInt(self.replay_buf.next().?);
            const message_len = self.replay_buf.read_int(u16);
            // a replay cut off mid-frame
            if (message_len < 3 or message_len - 3 > self.replay_buf.len) break;

            switch (message_op) {
                .CMDST_Advance => {
                    self.body_data.ticks += self.replay_buf.read_uint32();
                },
                .CMDST_SetCommandSource => {
                    self.player_source = self.replay_buf.next().?;
                },
                .CMDST_CommandSourceTerminated => {
                    try self.pin_lasttick(self.player_source.?);
                },
                .CMDST_RequestPause, .CMDST_Resume => {
                    try self.body_data.pauses.append(self.allocator, .{
                        .tick = self.body_data.ticks,
                        .source = self.player_source.?,
                        .pause = message_op == .CMDST_RequestPause,
                    });
                    self.replay_buf.ignoreMany(message_len - 3);
                },
                .CMDST_SetCommandTarget => {
                    const cmd_id = self.replay_buf.read_uint32();
                    const key = command_key(self.player_source.?, cmd_id);
                    const group = self.latest_groups.get(key) orelse unknown_group;
                    try self.process_command_target(moved_cmd, group);
                },
                .CMDST_IssueCommand, .CMDST_IssueFactoryCommand => {
                    if (message_len < 7 or
                        utils.cast_int(u32, self.replay_buf.ptr[0..4]) > (message_len - 7) / 4) break;
                    const player = self.player_source.?;
                    try self.process_issue_command(player, message_op == .CMDST_IssueFactoryCommand);
                },
                .CMDST_IncreaseCommandCount => {
                    self.change_command_count(self.player_source.?, 1);
                },
                .CMDST_DecreaseCommandCount => {
                    self.change_command_count(self.player_source.?, -1);
                },
                .CMDST_VerifyChecksum => {
                    try self.process_checksum();
                },
                .CMDST_LuaSimCallback => {
                    try self.process_lua_sim_callback(message_len - 3);
                },
                .CMDST_ProcessInfoPair => {
                    try self.process_info_pair(message_len - 3);
                },
                else => {
                    self.replay_buf.ignoreMany(message_len - 3);
                },
            }
        }
        try self.assign_roles();
        try self.find_desyncs();
    }

    fn process_checksum(self: *Self) ParseError!void {
        // game stats is sort of an indicator of game end
        if (self.body_data.game_stats == null) {
            try self.checksums.append(self.allocator, .{
                .tick = utils.cast_int(u32, self.replay_buf.ptr[16..20]),
                .source = self.player_source.?,
                .digest = self.replay_buf.ptr[0..16].*,
            });
        }
        self.replay_buf.ignoreMany(20);
    }

    // a check is failed by a source whose digest differs from the most common across sources,
    // on a tie every source fails unless one of them has failed already
    fn find_desyncs(self: *Self) ParseError!void {
        const checksums = self.checksums.items;
        std.sort.insertion(Checksum, checksums, {}, Checksum.before);
        var failing_since: [256]?u32 = @splat(null);
        var start: usize = 0;
        while (start < checksums.len) {
            var end = start;
            while (end < checksums.len and checksums[end].tick == checksums[start].tick) end += 1;
            const group = checksums[start..end];
            start = end;
            if (group.len < 2) continue;

            var majority: *const [16]u8 = &group[0].digest;
            var majority_count: usize = 0;
            var tie = false;
            for (group) |*candidate| {
                var count: usize = 0;
                for (group) |other| {
                    if (std.mem.eql(u8, &candidate.digest, &other.digest)) count += 1;
                }
                if (count > majority_count) {
                    majority = &candidate.digest;
                    majority_count = count;
                    tie = false;
                } else if (count == majority_count and !std.mem.eql(u8, &candidate.digest, majority)) {
                    tie = true;
                }
            }
            if (tie) {
                const explained = for (group) |checksum| {
                    if (failing_since[checksum.source] != null) break true;
                } else false;
                if (!explained) {
                    for (group) |checksum| failing_since[checksum.source] = checksum.tick;
                }
                continue;
            }
            for (group) |checksum| {
                if (std.mem.eql(u8, &checksum.digest, majority)) {
                    failing_since[checksum.source] = null;
                } else if (failing_since[checksum.source] == null) {
                    failing_since[checksum.source] = checksum.tick;
                }
            }
        }
        for (failing_since, 0..) |since, source| {
            if (since) |tick| {
                try self.body_data.desyncs.append(self.allocator, .{
                    .tick = tick,
                    .source = @intCast(source),
                });
            }
        }
    }

    pub fn process_armies(self: *Self) ParseError!void {
        const num_armies: usize = self.replay_buf.next() orelse return ParseError.InvalidReplay;

        var ai_army_num: u8 = @intCast(self.header_data.players.count());
        for (0..num_armies) |position| {
            _ = self.replay_buf.read_uint32();
            const player_data = try parse_next(self.replay_buf, self.allocator);
            const player_source = self.replay_buf.next() orelse return ParseError.InvalidReplay;

            if (player_source == 255) {
                // ai armies
                const civilian = player_data.table.get(.{ .string = "Civilian" }) orelse {
                    return ParseError.InvalidReplay;
                };
                if (!civilian.boolean) {
                    try self.header_data.armies.put(self.allocator, ai_army_num, player_data);
                    try self.header_data.army_positions.put(@intCast(position), ai_army_num);
                    ai_army_num += 1;
                } else {
                    player_data.deinit(self.allocator);
                }
            } else {
                // human armies
                try self.header_data.armies.put(self.allocator, player_source, player_data);
                try self.header_data.army_positions.put(@intCast(position), player_source);
                self.replay_buf.ignoreNext();
            }
        }
    }

    pub fn process_players(self: *Self) ParseError!void {
        const num_sources: usize = self.replay_buf.next() orelse return ParseError.InvalidReplay;
        for (0..num_sources) |i| {
            const name = self.replay_buf.read_string();
            // according to other replay parsers' it is supposed to be player id
            // but unfortunately it is not
            const mystery = self.replay_buf.read_uint32();
            if (mystery == 0) {
                try self.header_data.observers.put(self.allocator, i, name);
            } else {
                try self.header_data.players.put(self.allocator, @as(u8, @intCast(i)), name);
            }
        }
    }

    pub fn parse_header(self: *Self) ParseError!void {
        self.header_data.patch = self.replay_buf.read_string();
        self.replay_buf.ignoreMany(3);

        self.header_data.version = self.replay_buf.read_string();
        self.replay_buf.ignoreMany(4);

        const mods_size: usize = @intCast(self.replay_buf.read_uint32());
        _ = &mods_size;
        self.header_data.mods = try parse_next(self.replay_buf, self.allocator);

        const scenario_size = self.replay_buf.read_uint32();
        _ = &scenario_size;
        self.header_data.scenario_info = try parse_next(self.replay_buf, self.allocator);

        try self.process_players();
        const cheats_enabled = (self.replay_buf.next() orelse return ParseError.InvalidReplay) == 1;
        _ = &cheats_enabled;
        try self.process_armies();
        self.header_data.random_seed = self.replay_buf.read_uint32();
    }
};

pub fn parse_next(
    buf: *SliceIterator,
    allocator: Allocator,
) ParseError!LuaValue {
    const lua_type: LUA_TYPE = @enumFromInt(buf.next().?);
    return try parse_next_as(buf, allocator, lua_type);
}

fn parse_next_as(
    buf: *SliceIterator,
    allocator: Allocator,
    lua_type: LUA_TYPE,
) ParseError!LuaValue {
    switch (lua_type) {
        .NUMBER => {
            return .{ .number = buf.read_float32() };
        },
        .STRING => {
            return .{ .string = buf.read_string() };
        },
        .NIL => {
            buf.ignoreNext();
            return LuaValue.nil;
        },
        .BOOL => {
            return .{ .boolean = buf.next().? == 1 };
        },
        .TABLE_START => {
            var contents = try allocator.create(Luatable);
            contents.* = Luatable.init(allocator);
            errdefer structs.deinit_lua_table(contents, allocator);

            while (buf.next()) |byte| {
                if (byte == @intFromEnum(LUA_TYPE.TABLE_END)) {
                    break;
                }
                const key_type: LUA_TYPE = @enumFromInt(byte);
                const key = try parse_next_as(buf, allocator, key_type);
                const value = try parse_next(buf, allocator);
                switch (key) {
                    .string => |str| {
                        try contents.put(.{ .string = str }, value);
                    },
                    .number => |num| {
                        try contents.put(.{ .number = num }, value);
                    },
                    else => {
                        return ParseError.ValueError;
                    },
                }
            }
            return .{ .table = contents };
        },
        else => {
            return .nil;
        },
    }
}
