from typing import Any
from typing import TypedDict

from src.replays.replaydetails.tabs.gamestats_types import GameStats

# tick, x, y, command type, command source, unit roles of the ordered units
type OrderPoint = tuple[int, float, float, int, int, int]


class ParsedReplayHeader(TypedDict):
    patch: str
    version: str
    mods: dict[str, str]
    scenario_info: dict[str, Any]
    players: dict[int, str]
    observers: dict[int, str]
    armies: dict[int, dict[str, str | float]]
    random_seed: int


class _ConvertedCommands(TypedDict):
    tick: int
    cmd_type: int
    blueprint: str
    upgrades: dict[str, str] | None
    count: int


class GameResult(TypedDict):
    tick: int
    army: int
    result: str


class Ping(TypedDict):
    tick: int
    army: int
    kind: str
    x: float
    y: float
    text: str


class Reclaim(TypedDict):
    tick: int
    source: int
    prop: int


class SiloBuild(TypedDict):
    tick: int
    army: int
    kind: str


class ResourceGift(TypedDict):
    tick: int
    army: int
    to: int
    # shares of what the giver had stored, the amounts given aren't recorded
    mass: float
    energy: float


class UnitGift(TypedDict):
    tick: int
    army: int
    to: int
    units: int


class PauseRequest(TypedDict):
    tick: int
    source: int
    # False for a request to resume the game
    pause: bool


class Desync(TypedDict):
    tick: int
    source: int


class Drawing(TypedDict):
    tick: int
    source: int
    points: tuple[float, ...]


class ParsedReplayBody(TypedDict):
    ticks: int
    commands: dict[int, tuple[_ConvertedCommands, ...]]
    points: list[OrderPoint]
    chatlines: tuple[tuple[int, str, str, str, int], ...]
    lasttick: dict[int, int]
    chart_data: dict[int, list[int]]
    game_stats: GameStats
    game_results: tuple[GameResult, ...]
    pings: tuple[Ping, ...]
    silo_builds: tuple[SiloBuild, ...]
    reclaims: tuple[Reclaim, ...]
    resource_gifts: tuple[ResourceGift, ...]
    unit_gifts: tuple[UnitGift, ...]
    pauses: tuple[PauseRequest, ...]
    drawings: tuple[Drawing, ...]
    desyncs: tuple[Desync, ...]


class ParsedReplay(TypedDict):
    header: ParsedReplayHeader
    body: ParsedReplayBody


class ChartRollingWindowData(TypedDict):
    max_cpm: int
    cpm_data: dict[int, list[int]]
