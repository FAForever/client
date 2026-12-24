from src.model.chat.channel import Channel
from src.model.chat.channel import ChannelID
from src.model.chat.channelchatter import ChannelChatter
from src.model.chat.channelset import Channelset
from src.model.chat.chatter import Chatter
from src.model.chat.chatterset import Chatterset
from src.model.modelitemset import ModelItemSet
from src.model.transaction import ModelTransaction
from src.model.transaction import transactional


class ChannelChatterset(ModelItemSet[tuple[ChannelID, str], ChannelChatter]):
    @transactional
    def set_item(
        self,
        key: tuple[ChannelID, str],
        value: ChannelChatter,
        *,
        _transaction: ModelTransaction = ModelTransaction(),
    ) -> None:
        super().set_item(key, value, _transaction=_transaction)
        self.emit_added(value, _transaction)

    @transactional
    def del_item(
        self,
        key: tuple[ChannelID, str],
        *,
        _transaction: ModelTransaction = ModelTransaction(),
    ) -> None:
        chatter = super().del_item(key, _transaction=_transaction)
        if chatter is None:
            return
        self.emit_removed(chatter, _transaction)

    def rekey(self, old_key: tuple[ChannelID, str]) -> None:
        cc = self._items.pop(old_key)
        self._items[cc.id_key] = cc


class ChannelChatterRelation:
    def __init__(
        self,
        channels: Channelset,
        chatters: Chatterset,
        channelchatters: ChannelChatterset,
    ) -> None:
        self._channels = channels
        self._chatters = chatters
        self._channelchatters = channelchatters

        self._channelchatters.before_added.connect(self._new_cc)
        self._channelchatters.before_removed.connect(self._removed_cc)
        self._chatters.before_removed.connect(self._removed_chatter)
        self._chatters.before_renamed.connect(self._renamed_chatter)
        self._channels.before_removed.connect(self._removed_channel)

    def _new_cc(
        self,
        cc: ChannelChatter,
        _transaction: ModelTransaction = ModelTransaction(),
    ) -> None:
        cc.channel.add_chatter(cc, _transaction=_transaction)
        cc.chatter.add_channel(cc, _transaction=_transaction)

    def _removed_cc(
        self,
        cc: ChannelChatter,
        _transaction: ModelTransaction = ModelTransaction(),
    ) -> None:
        cc.channel.remove_chatter(cc, _transaction=_transaction)
        cc.chatter.remove_channel(cc, _transaction=_transaction)

    def _removed_chatter(
        self,
        chatter: Chatter,
        _transaction: ModelTransaction = ModelTransaction(),
    ) -> None:
        for cc in list(chatter.channels.values()):
            self._channelchatters.del_item(cc.id_key, _transaction=_transaction)

    def _renamed_chatter(
        self,
        chatter: Chatter,
        old_name: str,
        _transaction: ModelTransaction = ModelTransaction(),
    ) -> None:
        old_channels, chatter.channels = chatter.channels, {}
        for cc in old_channels.values():
            old_key = (cc.channel.id_key, old_name)
            self._channelchatters.rekey(old_key)
            cc.channel.chatters[cc.id_key] = cc.channel.chatters.pop(old_key)
            chatter.channels[cc.id_key] = cc

    def _removed_channel(self, channel: Channel, _transaction: ModelTransaction) -> None:
        for cc in list(channel.chatters.values()):
            self._channelchatters.del_item(cc.id_key, _transaction=_transaction)
