import json
from unittest import mock

import pytest
from PyQt6.QtCore import QUrl

from src.api.avatar_api import AvatarApiConnector


@pytest.fixture
def connector(application):
    connector = AvatarApiConnector()
    connector.api = mock.Mock()
    connector._get_host_url = lambda: QUrl("https://api.test")
    return connector


def _avatar(id_: str) -> dict:
    return {
        "type": "avatar",
        "id": id_,
        "attributes": {
            "createTime": "", "updateTime": "",
            "filename": f"{id_}.png", "tooltip": f"tip {id_}", "url": f"https://a.test/{id_}.png",
        },
    }


def _assignment(id_: str, avatar_id: str) -> dict:
    return {
        "type": "avatarAssignment",
        "id": id_,
        "attributes": {"createTime": "", "updateTime": "", "expiresAt": None, "selected": False},
        "relationships": {"avatar": {"data": {"type": "avatar", "id": avatar_id}}},
    }


def test_request_avatars_filters_by_player_and_parses_avatars(connector):
    handler = mock.Mock()
    connector.request_avatars(7, handler)

    url, response_handler, _ = connector.api.get.call_args.args
    assert "filter=player.id==7" in url.toString()
    assert "include=avatar" in url.toString()

    reply = mock.Mock()
    body = {
        "data": [_assignment("1", "5"), _assignment("2", "6")],
        "included": [_avatar("5"), _avatar("6")],
    }
    reply.readAll.return_value.data.return_value = json.dumps(body).encode()
    response_handler(reply)

    avatars, = handler.call_args.args
    assert [(a.xd, a.url, a.tooltip) for a in avatars] == [
        ("5", "https://a.test/5.png", "tip 5"),
        ("6", "https://a.test/6.png", "tip 6"),
    ]


@pytest.mark.parametrize(
    ("avatar_id", "expected"), [
        ("42", {"type": "avatar", "id": "42"}),
        (None, None),
    ],
)
def test_select_avatar_patches_current_avatar(connector, avatar_id, expected):
    connector.select_avatar(7, avatar_id)

    url, payload, *_ = connector.api.patch.call_args.args
    assert url.toString() == "https://api.test/data/player/7"
    assert json.loads(payload.data()) == {
        "data": {
            "type": "player",
            "id": "7",
            "relationships": {"currentAvatar": {"data": expected}},
        },
    }
