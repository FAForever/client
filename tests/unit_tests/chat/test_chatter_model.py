from unittest import mock

import pytest
from PyQt6.QtCore import QObject
from PyQt6.QtCore import pyqtSignal

from src.chat.chatter_group import ChatterGroup
from src.chat.chatter_group import ChatterGroupItem
from src.chat.chatter_model import ChatterModel
from src.chat.chatter_model import ChatterSorter
from src.model.chat.channel import Channel
from src.model.chat.channel import ChannelID
from src.model.chat.channel import ChannelType
from src.model.chat.channel import Lines
from src.model.chat.channelchatter import ChannelChatter
from src.model.chat.chat import Chat
from src.model.chat.chatter import Chatter
from src.model.player import Player
from src.model.playerset import Playerset

CID = ChannelID(ChannelType.PUBLIC, "#chan")


class Signals(QObject):
    updated = pyqtSignal(object)


class Config(Signals):
    """Stands in for ChatConfig: importing src.client builds the main window"""
    def __init__(self) -> None:
        super().__init__()
        self.friendsontop = False
        self._collapsed: set[ChatterGroup] = set()

    @property
    def collapsed_chatter_groups(self) -> set[ChatterGroup]:
        return self._collapsed

    def collapse(self, group: ChatterGroup, collapsed: bool = True) -> None:
        (self._collapsed.add if collapsed else self._collapsed.discard)(group)
        self.updated.emit("collapsed_chatter_groups")


class Relations:
    def __init__(self) -> None:
        self.friends: set[str] = set()
        self.trackers = mock.Mock(chatters=Signals(), players=Signals())

    def add_friend(self, name: str) -> None:
        self.friends.add(name)
        self.trackers.chatters.updated.emit(name)

    def is_friend(self, pid, name):
        return name in self.friends

    def is_foe(self, pid, name):
        return False

    def is_chatterbox(self, pid, name):
        return False


class Env:
    def __init__(self) -> None:
        self.players = Playerset()
        self.chat = Chat.build(self.players, base_channels=[])
        self.chat.channels[CID] = Channel(CID, Lines(), "")
        self.channel = self.chat.channels[CID]
        self.relations = Relations()
        trackers = self.relations.trackers
        self.config = Config()
        me = mock.Mock()
        me.login = "me"
        me.is_clannie.return_value = False
        self.built = []
        sorter = ChatterSorter(me, self.relations, self.config)
        self.model = ChatterModel.build(
            self.channel, sorter, relation_trackers=trackers, playerset=self.players,
            chat_config=self.config, map_preview_dler=mock.Mock(), avatar_dler=mock.Mock(),
        )
        builder = self.model._item_builder

        def counting_builder(cc):
            self.built.append(cc.chatter.name)
            return builder(cc)
        self.model._item_builder = counting_builder

    def join(self, name: str, away: bool = False, elevation: str = "") -> ChannelChatter:
        if name not in self.chat.chatters:
            self.chat.chatters[name] = Chatter(name, "host", away)
        cc = ChannelChatter(self.channel, self.chat.chatters[name], elevation)
        self.chat.channelchatters[cc.id_key] = cc
        return cc

    def flush(self, application) -> None:
        while self.model._pending or self.model._pending_timer.isActive():
            application.processEvents()

    def shown(self) -> list[str]:
        out = []
        for row in self.model._shown:
            if isinstance(row, ChatterGroupItem):
                out.append(f"<{row.group.value} {row.count}>")
            else:
                out.append(row.cc.chatter.name)
        return out


@pytest.fixture
def env(application):
    return Env()


def fill(env, application):
    env.join("me")
    env.join("Bob")
    env.join("alice")
    env.join("mod", elevation="@")
    env.join("zed", away=True)
    env.join("Yan", away=True)
    env.flush(application)


def test_rows_are_grouped_and_sorted(env, application):
    fill(env, application)
    assert env.shown() == [
        "me",
        "<Moderators 1>", "mod",
        "<IRC users 2>", "alice", "Bob",
        "<Away 2>", "Yan", "zed",
    ]
    assert env.model.rowCount() == 9


def test_items_are_built_only_for_requested_rows(env, application):
    fill(env, application)
    assert env.built == []
    item = env.model.data(env.model.index(2))
    assert item.chatter.name == "mod"
    assert env.model.data(env.model.index(2)) is item
    assert isinstance(env.model.data(env.model.index(1)), ChatterGroupItem)
    assert env.built == ["mod"]


def test_collapse_and_expand_group(env, application):
    fill(env, application)
    removed = mock.Mock()
    env.model.rowsRemoved.connect(removed)

    env.config.collapse(ChatterGroup.IRC)
    assert env.shown() == ["me", "<Moderators 1>", "mod", "<IRC users 2>", "<Away 2>", "Yan", "zed"]
    assert removed.call_args.args[1:] == (4, 5)

    env.join("carl")
    env.flush(application)
    assert env.shown()[3] == "<IRC users 3>"
    assert "carl" not in env.shown()

    env.config.collapse(ChatterGroup.IRC, False)
    assert env.shown()[3:7] == ["<IRC users 3>", "alice", "Bob", "carl"]
    assert env.model._shown == env.model._compute_shown()


def test_text_filter_hides_headers_and_ignores_collapse(env, application):
    fill(env, application)
    env.config.collapse(ChatterGroup.AWAY)

    env.model.set_filter_text("Y")
    assert env.shown() == ["Yan"]

    env.model.set_filter_text("")
    assert env.shown()[-1] == "<Away 2>"


def test_filter_matches_clan_tag(env, application):
    fill(env, application)
    env.players[1] = Player(1, "Bob")
    env.model.set_filter_text("[xyz]")
    assert env.shown() == []

    env.players[1].update(clan="XYZ")
    assert env.shown() == ["Bob"]


def test_away_change_moves_row_between_groups(env, application):
    fill(env, application)
    env.chat.chatters["alice"].update(away=True)
    assert env.shown()[3:] == ["<IRC users 1>", "Bob", "<Away 3>", "alice", "Yan", "zed"]

    env.chat.chatters["mod"].update(away=True)
    assert "<Moderators 1>" not in env.shown()
    assert env.model._shown == env.model._compute_shown()


def test_rename_resorts_row(env, application):
    fill(env, application)
    env.chat.chatters.rename("alice", "carl")
    assert env.shown()[3:6] == ["<IRC users 2>", "Bob", "carl"]


def test_elevation_change_moves_row(env, application):
    fill(env, application)
    env.chat.channelchatters[(CID, "Bob")].set_elevation("@")
    assert env.shown()[1:4] == ["<Moderators 2>", "Bob", "mod"]


def test_relation_change_moves_row(env, application):
    fill(env, application)
    env.relations.add_friend("alice")
    assert env.shown()[3:7] == ["<Friends 1>", "alice", "<IRC users 1>", "Bob"]

    env.relations.add_friend("zed")
    assert env.shown()[-3:] == ["<Away 2>", "zed", "Yan"]


def test_removal_drops_row_and_empty_header(env, application):
    fill(env, application)
    env.model.data(env.model.index(2))
    del env.chat.channelchatters[(CID, "mod")]
    assert env.shown()[:2] == ["me", "<IRC users 2>"]
    assert not any(r.cc.chatter.name == "mod" for r in env.model._by_cc.values())


def test_large_batch_resets_once(env, application):
    resets = mock.Mock()
    env.model.modelReset.connect(resets)
    env.join("first")
    env.flush(application)
    for i in range(500):
        env.join(f"user{i}", away=i % 2 == 0)
    env.flush(application)
    assert resets.call_count == 2
    assert env.model.rowCount() == 503
    keys = [r.key for r in env.model._rows]
    assert keys == sorted(keys)


def test_release_clears_loading_when_nothing_is_left(env, application):
    states = []
    env.model.loading_changed.connect(states.append)
    env.model.set_held(True)
    for i in range(3):
        env.join(f"user{i}")
    env.flush(application)
    assert states == [True]

    for i in range(3):
        del env.chat.channelchatters[(CID, f"user{i}")]
    env.model.set_held(False)
    env.flush(application)
    assert states == [True, False]
