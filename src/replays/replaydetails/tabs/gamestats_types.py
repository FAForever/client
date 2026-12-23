from typing import Literal
from typing import NotRequired
from typing import TypedDict


class GeneralStatsMetric(TypedDict):
    mass: float
    count: int
    energy: float


class UnitStat(TypedDict):
    built: int
    lost: int
    kills: int


class BlueprintStat(UnitStat):
    lowest_health: NotRequired[float | None]


class GeneralStats(TypedDict):
    lastupdatetick: int
    score: int
    currentcap: float
    currentunits: float
    lost: GeneralStatsMetric
    kills: GeneralStatsMetric
    built: GeneralStatsMetric


class PlayerGameStats(TypedDict):
    type: str
    name: str
    faction: int
    general: GeneralStats
    units: dict[str, UnitStat]
    resources: dict[str, dict[str, float]]
    blueprints: dict[str, BlueprintStat]


type GameStats = dict[Literal["stats"], list[PlayerGameStats] | tuple[PlayerGameStats, ...]]
