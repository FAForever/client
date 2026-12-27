from unittest import mock

import pytest

from src.chat.channel_autojoiner import ChannelAutojoiner
from src.chat.chat_controller import ChatController
from src.chat.ircconnection import ChatterInfo
from src.model.chat.channel import ChannelID
from src.model.chat.channel import ChannelType
from src.model.chat.chat import Chat
from src.model.chat.chatline import ChatLine
from src.model.chat.chatline import ChatLineType
from src.model.playerset import Playerset

PUBLIC = ChannelID(ChannelType.PUBLIC, "#chan")
PRIVATE = ChannelID(ChannelType.PRIVATE, "friend")


@pytest.fixture
def chat(application):
    return Chat.build(Playerset(), base_channels=[])


@pytest.fixture
def connection():
    connection = mock.MagicMock()
    connection.nickname = "me"
    connection.echoes_messages = True
    return connection


@pytest.fixture
def controller(chat, connection):
    config = mock.MagicMock()
    config.load_away_chatters = True
    config.joinsparts = False
    config.max_chat_lines = 100
    config.chat_line_trim_count = 1
    users = mock.MagicMock()
    users.is_foe.return_value = False
    users.is_chatterbox.return_value = False
    ctrl = ChatController(connection, chat, users, config, mock.MagicMock())
    ctrl.WORK_BUDGET = 0
    return ctrl


def emit(connection, signal, *args):
    getattr(connection, signal).connect.call_args.args[0](*args)


def run_queue(application, controller):
    while controller._work:
        application.processEvents()


def two_chatters():
    return [ChatterInfo("a", "", ""), ChatterInfo("b", "", "")]


def line(sender):
    return ChatLine(sender, "hi", ChatLineType.MESSAGE)


def test_closed_private_tab_is_not_reopened_by_earlier_message(
    application, chat, connection, controller,
):
    controller.join_private_channel("friend")
    run_queue(application, controller)
    emit(connection, "new_channel_chatters", PUBLIC, two_chatters())
    emit(connection, "new_line", PRIVATE, ChatterInfo("friend", "", ""), line("friend"))
    assert controller.busy

    controller.leave_channel(PRIVATE, "tab closed")
    run_queue(application, controller)
    assert PRIVATE not in chat.channels

    emit(connection, "new_line", PRIVATE, ChatterInfo("friend", "", ""), line("friend"))
    run_queue(application, controller)
    assert len(chat.channels[PRIVATE].lines) == 1


def test_public_tab_closed_while_disconnected_is_not_recreated(
    application, chat, connection, controller,
):
    emit(connection, "channel_chatter_joined", PUBLIC, ChatterInfo("me", "", "", False))
    run_queue(application, controller)
    emit(connection, "new_channel_chatters", PUBLIC, [ChatterInfo("x", "", "")])
    emit(connection, "new_channel_chatters", PUBLIC, two_chatters())
    assert controller.busy

    connection.part.return_value = False
    controller.leave_channel(PUBLIC, "tab closed")
    run_queue(application, controller)
    assert PUBLIC not in chat.channels


def test_reopened_private_tab_survives_queued_close(application, chat, connection, controller):
    controller.join_private_channel("friend")
    run_queue(application, controller)
    emit(connection, "new_channel_chatters", PUBLIC, two_chatters())

    controller.leave_channel(PRIVATE, "tab closed")
    controller.join_private_channel("friend")
    run_queue(application, controller)
    assert PRIVATE in chat.channels


def test_channels_survive_irc_reconnect(application, chat, connection, controller):
    emit(connection, "new_channel_chatters", PUBLIC, two_chatters())
    emit(connection, "new_line", PUBLIC, None, line("a"))
    controller.join_private_channel("friend")
    run_queue(application, controller)
    public, private = chat.channels[PUBLIC], chat.channels[PRIVATE]

    emit(connection, "disconnected")
    emit(connection, "connected")
    run_queue(application, controller)

    assert chat.channels[PUBLIC] is public
    assert chat.channels[PRIVATE] is private
    assert len(public.lines) == 1
    assert not public.chatters
    assert not private.chatters
    connection.join.assert_called_once_with(PUBLIC.name)

    names = [ChatterInfo("me", "", ""), ChatterInfo("friend", "", "")]
    emit(connection, "new_channel_chatters", PUBLIC, names)
    run_queue(application, controller)
    assert {cc.chatter.name for cc in private.chatters.values()} == {"me", "friend"}


def test_lobby_autojoin_is_kept_when_irc_refuses_the_join():
    model = mock.Mock(connected=True)
    controller = mock.Mock()
    me = mock.Mock(player=None)
    joiner = ChannelAutojoiner(
        [], model, controller, mock.Mock(), mock.Mock(), mock.Mock(), mock.Mock(), me,
    )

    controller.join_public_channel.return_value = False
    joiner._autojoin_lobby({"autojoin": ["#a", "#b"]})
    assert joiner._saved_lobby_channels == ["#a", "#b"]

    controller.join_public_channel.reset_mock(return_value=True)
    controller.join_public_channel.return_value = True
    joiner._autojoin_saved_lobby()
    assert controller.join_public_channel.call_args_list == [mock.call("#a"), mock.call("#b")]
    assert joiner._saved_lobby_channels == []
