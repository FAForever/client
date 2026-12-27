from collections.abc import Mapping
from typing import Any
from typing import Literal
from typing import NotRequired
from typing import TypedDict


class ServerMessage(Mapping[str, Any]):
    def __setitem__(self, key: str, value: Any, /) -> None: ...
    def __delitem__(self, key: str, /) -> None: ...


class FailedMessageCommand(TypedDict):
    command: Literal["failed_message"]
    request_id: str | None
    message: str
    message_key: Literal["message.invalid", "message.unknown"]
    errors: list[str]


class GameJoinFailedCommand(TypedDict):
    command: Literal["game_join_failed"]
    request_id: str | None
    reason: Literal[
        "game_not_ready",
        "host_left_game",
        "bad_password",
        "not_eligible",
        "player_not_ready",
        "unknown_player",
    ]
    uid: int


class GameHostFailedCommand(TypedDict):
    command: Literal["game_host_failed"]
    request_id: str
    reason: Literal[
        "title_empty",
        "title_not_ascii",
        "unknown_featured_mod",
        "unknown_leaderboard",
        "unknown_player",
        "player_not_ready",
    ]


class GameRestoreFailedCommand(TypedDict):
    command: Literal["game_restore_failed"]
    request_id: str
    reason: Literal["game_not_found", "player_not_ready", "not_in_game", "player_ended"]
    uid: int


class GameLaunchCommand(TypedDict):
    command: Literal["game_launch"]
    uid: int
    name: str
    mod: str
    init_mode: int
    game_type: str
    rating_type: str
    mapname: str
    map_position: int | None
    expected_players: int | None
    game_options: dict[str, str]
    team: int | None
    faction: str | None

    # deprecated, always empty
    args: NotRequired[list[str]]


class MatchFoundCommand(TypedDict):
    command: Literal["match_found"]
    queue_name: str


class SocialCommand(TypedDict):
    command: Literal["social"]
    autojoin: list[str]
    channels: NotRequired[list[str]]
    friends: NotRequired[list[int]]
    foes: NotRequired[list[int]]
    power: NotRequired[int]


class GPGCommand(TypedDict):
    command: str
    args: list[str | int | bool]


class PlayerRating(TypedDict):
    rating: list[int]
    number_of_games: int


type PlayerRatings = dict[str, PlayerRating]


class _Player(TypedDict):
    id: int
    login: str
    avatar: dict[str, str] | None
    country: str | None
    clan: str | None
    state: str | None
    ratings: PlayerRatings

    # deprecated
    global_rating: NotRequired[int]
    ladder_rating: NotRequired[int]
    number_of_games: NotRequired[int]


class WelcomeCommand(TypedDict):
    command: Literal["welcome"]
    me: _Player
    current_time: str

    # deprecated
    id: NotRequired[int]
    login: NotRequired[str]


class NoticeCommand(TypedDict):
    command: Literal["notice"]
    style: Literal["info", "error", "kill", "kick"]
    text: str


class AuthenticationFailedCommand(TypedDict):
    command: Literal["authentication_failed"]
    text: str


class InvalidCommand(TypedDict):
    command: Literal["invalid"]


class _MapVeto(TypedDict):
    matchmaker_queue_map_pool_id: int
    map_pool_map_version_id: int
    veto_tokens_applied: int


class VetoesCommand(TypedDict):
    command: Literal["vetoes_info"]
    forced: bool
    vetoes: list[_MapVeto]
