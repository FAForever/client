from enum import Enum
from typing import Any


class ChatterGroup(Enum):
    FRIENDS = "Friends"
    MODERATORS = "Moderators"
    CLAN = "Clan"
    PLAYERS = "Players"
    IRC = "IRC users"
    CHATTERBOXES = "Chatterboxes"
    FOES = "Foes"
    AWAY = "Away"


class ChatterGroupItem:
    __slots__ = ("group", "key", "count")

    def __init__(self, group: ChatterGroup, key: Any) -> None:
        self.group = group
        self.key = key
        self.count = 0
