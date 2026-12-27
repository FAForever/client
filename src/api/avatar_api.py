import json
from collections.abc import Callable

from PyQt6.QtCore import QByteArray
from PyQt6.QtNetwork import QNetworkReply

from src.api.ApiAccessors import DataApiAccessor
from src.api.ApiAccessors import ParsedDataApiResponse
from src.api.ApiBase import QueryOptions
from src.api.ApiBase import _do_nothing
from src.api.models.Avatar import Avatar
from src.api.models.AvatarAssignment import AvatarAssignment


class AvatarApiConnector(DataApiAccessor):
    def __init__(self) -> None:
        super().__init__("/data/avatarAssignment")

    def request_avatars(
        self,
        player_id: int,
        handler: Callable[[list[Avatar]], None],
        error_handler: Callable[[QNetworkReply], None] = _do_nothing,
    ) -> QNetworkReply:
        query: QueryOptions = {
            "include": "avatar",
            "filter": f"player.id=={player_id}",
            "page[size]": 1000,
        }

        def handle(message: ParsedDataApiResponse) -> None:
            assert isinstance(message["data"], list)
            assignments = [AvatarAssignment(**entry) for entry in message["data"]]
            handler([assignment.avatar for assignment in assignments if assignment.avatar])

        return self.get_parsed(query, handle, error_handler)

    def select_avatar(
        self,
        player_id: int,
        avatar_id: str | None,
        handler: Callable[[QNetworkReply], None] = _do_nothing,
        error_handler: Callable[[QNetworkReply], None] = _do_nothing,
    ) -> QNetworkReply:
        avatar = None if avatar_id is None else Avatar.to_jsonapi_relationship(avatar_id)["data"]
        doc = {
            "data": {
                "type": "player",
                "id": str(player_id),
                "relationships": {"currentAvatar": {"data": avatar}},
            },
        }
        payload = QByteArray(json.dumps(doc).encode())
        return self.patch(f"/data/player/{player_id}", payload, handler, error_handler)
