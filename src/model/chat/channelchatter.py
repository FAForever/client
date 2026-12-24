from typing import TYPE_CHECKING

from src.model.chat.chatter import Chatter
from src.model.transaction import ModelTransaction
from src.model.transaction import transactional

if TYPE_CHECKING:
    from src.model.chat.channel import Channel
    from src.model.chat.channel import ChannelID


class ChannelChatter:
    __slots__ = ("channel", "chatter", "elevation")

    MOD_ELEVATIONS = "~&@%+"

    def __init__(self, channel: Channel, chatter: Chatter, elevation: str) -> None:
        self.channel = channel
        self.chatter = chatter
        self.elevation = elevation

    @property
    def id_key(self) -> tuple[ChannelID, str]:
        return (self.channel.id_key, self.chatter.id_key)

    @transactional
    def update(
        self,
        *,
        elevation: str,
        _transaction: ModelTransaction = ModelTransaction(),
    ) -> None:
        self.elevation = elevation
        _transaction.emit(self.channel.chatter_updated, self)

    @transactional
    def set_elevation(
        self,
        value: str,
        *,
        _transaction: ModelTransaction = ModelTransaction(),
    ) -> None:
        self.update(elevation=value, _transaction=_transaction)

    def is_mod(self) -> bool:
        e = self.elevation
        return e != '' and e in self.MOD_ELEVATIONS
