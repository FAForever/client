from PyQt6.QtCore import pyqtSignal

from src.model.chat.chatter import Chatter
from src.model.modelitemset import ModelItemSet
from src.model.player import Player
from src.model.playerset import Playerset
from src.model.transaction import ModelTransaction
from src.model.transaction import transactional


class Chatterset(ModelItemSet[str, Chatter]):
    before_renamed = pyqtSignal(object, str, object)

    def __init__(self, playerset: Playerset) -> None:
        super().__init__()
        self._playerset = playerset
        playerset.before_added.connect(self._at_player_added)
        playerset.before_removed.connect(self._at_player_removed)
        playerset.player_updated.connect(self._at_player_updated)

    @transactional
    def set_item(
        self,
        key: str,
        value: Chatter,
        *,
        _transaction: ModelTransaction = ModelTransaction(),
    ) -> None:
        super().set_item(key, value, _transaction=_transaction)
        if (player := self._playerset.get_by_name(value.id_key)) is not None:
            value.player = player
        self.emit_added(value, _transaction)

    @transactional
    def del_item(self, key: str, *, _transaction: ModelTransaction = ModelTransaction()) -> None:
        chatter = super().del_item(key, _transaction=_transaction)
        if chatter is None:
            return
        self.emit_removed(chatter, _transaction)

    @transactional
    def rename(
        self,
        old: str,
        new: str,
        *,
        _transaction: ModelTransaction = ModelTransaction(),
    ) -> None:
        if (chatter := self._items.get(old)) is None or old == new:
            return
        # We should never rename to an existing user, but let's handle it
        if new in self._items:
            self.del_item(new, _transaction=_transaction)
        del self._items[old]
        chatter.name = new
        self._items[new] = chatter
        self.before_renamed.emit(chatter, old, _transaction)
        chatter.set_player(self._playerset.get_by_name(new), _transaction=_transaction)

    def _at_player_added(
        self,
        player: Player,
        _transaction: ModelTransaction = ModelTransaction(),
    ) -> None:
        if (chatter := self._items.get(player.login)) is not None:
            chatter.set_player(player, _transaction=_transaction)

    def _at_player_removed(
        self,
        player: Player,
        _transaction: ModelTransaction = ModelTransaction(),
    ) -> None:
        if (chatter := self._items.get(player.login)) is not None:
            chatter.set_player(None, _transaction=_transaction)

    def _at_player_updated(self, player: Player) -> None:
        if (chatter := self._items.get(player.login)) is not None:
            chatter.notify_channels()
