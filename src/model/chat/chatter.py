from typing import TYPE_CHECKING

from src.model.chat.channel import ChannelID
from src.model.player import Player
from src.model.transaction import ModelTransaction
from src.model.transaction import transactional

if TYPE_CHECKING:
    from src.model.chat.channelchatter import ChannelChatter


class Chatter:
    """
    Not a QObject: there are thousands of these, so changes are reported once per
    channel through Channel.chatter_updated instead of signals of every chatter.
    Rename through Chatterset.rename, which keeps the containers keyed by name in step.
    """
    __slots__ = ("name", "hostname", "away", "_player", "channels")

    def __init__(self, name: str, hostname: str, away: bool = False) -> None:
        self.name = name
        self.hostname = hostname
        self.away = away
        self._player: Player | None = None
        self.channels: dict[tuple[ChannelID, str], ChannelChatter] = {}

    @property
    def id_key(self) -> str:
        return self.name

    @transactional
    def update(self, *, away: bool, _transaction: ModelTransaction = ModelTransaction()) -> None:
        self.away = away
        self.notify_channels(_transaction=_transaction)

    @transactional
    def notify_channels(self, *, _transaction: ModelTransaction = ModelTransaction()) -> None:
        for cc in self.channels.values():
            _transaction.emit(cc.channel.chatter_updated, cc)

    @property
    def player(self) -> Player | None:
        return self._player

    @transactional
    def set_player(
        self,
        val: Player | None,
        *,
        _transaction: ModelTransaction = ModelTransaction(),
    ) -> None:
        self._player = val
        self.notify_channels(_transaction=_transaction)

    @player.setter
    def player(self, val: Player | None) -> None:
        self.set_player(val)

    def add_channel(self, cc: ChannelChatter) -> None:
        self.channels[cc.id_key] = cc

    def remove_channel(self, cc: ChannelChatter) -> None:
        del self.channels[cc.id_key]

    def is_base_channel_mod(self) -> bool:
        return any(
            cc.is_mod()
            for cc in self.channels.values()
            if cc.channel.is_base
        )
