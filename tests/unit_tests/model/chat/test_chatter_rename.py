from unittest import mock

import pytest

from src.chat.chat_controller import ChatController
from src.chat.ircconnection import ChatterInfo
from src.model.chat.channel import Channel
from src.model.chat.channel import ChannelID
from src.model.chat.channel import ChannelType
from src.model.chat.channel import Lines
from src.model.chat.channelchatter import ChannelChatter
from src.model.chat.chat import Chat
from src.model.chat.chatter import Chatter
from src.model.playerset import Playerset

CID = ChannelID(ChannelType.PUBLIC, "#chan")
OTHER_CID = ChannelID(ChannelType.PUBLIC, "#other")


@pytest.fixture
def chat(application):
    return Chat.build(Playerset(), base_channels=[])


def join(chat, cid, name):
    if cid not in chat.channels:
        chat.channels[cid] = Channel(cid, Lines(), "")
    if name not in chat.chatters:
        chat.chatters[name] = Chatter(name, "host")
    cc = ChannelChatter(chat.channels[cid], chat.chatters[name], "")
    chat.channelchatters[cc.id_key] = cc
    return cc


def test_rename_rekeys_channel_chatters(chat):
    cc1 = join(chat, CID, "old")
    cc2 = join(chat, OTHER_CID, "old")
    chatter = chat.chatters["old"]

    chat.chatters.rename("old", "new")

    assert chat.chatters["new"] is chatter
    for cc, cid in ((cc1, CID), (cc2, OTHER_CID)):
        assert chat.channelchatters[(cid, "new")] is cc
        assert (cid, "old") not in chat.channelchatters
        assert chat.channels[cid].chatters == {(cid, "new"): cc}
    assert chatter.channels == {(CID, "new"): cc1, (OTHER_CID, "new"): cc2}


def test_renamed_chatter_quit_leaves_channels(chat):
    join(chat, CID, "old")
    join(chat, OTHER_CID, "old")
    chat.chatters.rename("old", "new")

    del chat.chatters["new"]

    assert len(chat.channelchatters) == 0
    assert not chat.channels[CID].chatters
    assert not chat.channels[OTHER_CID].chatters


def test_renamed_chatter_part_and_channel_removal(chat):
    join(chat, CID, "old")
    join(chat, OTHER_CID, "old")
    chatter = chat.chatters["old"]
    chat.chatters.rename("old", "new")

    del chat.channelchatters[(CID, "new")]
    assert list(chatter.channels) == [(OTHER_CID, "new")]

    del chat.channels[OTHER_CID]
    assert not chatter.channels
    assert len(chat.channelchatters) == 0


def test_rename_to_existing_name_replaces_it(chat):
    renamed = join(chat, CID, "old")
    join(chat, CID, "new")
    join(chat, OTHER_CID, "new")

    chat.chatters.rename("old", "new")

    assert chat.channelchatters[(CID, "new")] is renamed
    assert (OTHER_CID, "new") not in chat.channelchatters
    assert chat.channels[CID].chatters == {(CID, "new"): renamed}
    assert not chat.channels[OTHER_CID].chatters


@pytest.fixture
def controller(chat):
    connection = mock.MagicMock()
    connection.nickname = "me"
    config = mock.MagicMock()
    config.load_away_chatters = True
    ctrl = ChatController(connection, chat, mock.MagicMock(), config, mock.MagicMock())
    ctrl._at_channel_chatter_joined(CID, ChatterInfo("me", "host", "", False))
    return ctrl, config


def test_renamed_away_chatter_hides_and_reveals_once(chat, controller):
    ctrl, config = controller
    ctrl._add_or_update_cc(CID, ChatterInfo("old", "host", "", True))
    ctrl._at_chatter_renamed("old", "new")

    config.load_away_chatters = False
    ctrl._at_config_updated("load_away_chatters")
    assert "new" not in chat.chatters
    assert list(chat.channels[CID].chatters) == [(CID, "me")]

    config.load_away_chatters = True
    ctrl._at_config_updated("load_away_chatters")
    assert sorted(chat.channels[CID].chatters) == [(CID, "me"), (CID, "new")]
    assert chat.channelchatters[(CID, "new")].chatter is chat.chatters["new"]
