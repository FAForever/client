from unittest import mock

import pytest

from src.model.chat.channelchatter import ChannelChatter


@pytest.fixture
def channel(mocker):
    return mocker.Mock(spec_set=["id_key"])


@pytest.fixture
def chatter(mocker):
    return mocker.Mock(spec_set=["id_key"])


def test_id_is_tuple_of_channel_chatter_ids(channel, chatter):
    channel.id_key = "channel"
    chatter.id_key = "chatter"

    cc = ChannelChatter(channel, chatter, "")
    assert cc.id_key == (channel.id_key, chatter.id_key)


def test_setting_elevation_notifies_channel(chatter):
    channel = mock.Mock(spec_set=["id_key", "chatter_updated"])
    cc = ChannelChatter(channel, chatter, "")

    cc.set_elevation("~")

    assert cc.elevation == "~"
    channel.chatter_updated.emit.assert_called_once_with(cc)
