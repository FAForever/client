import time
from collections import deque
from collections.abc import Callable
from collections.abc import Iterable
from collections.abc import Iterator
from dataclasses import dataclass
from enum import Enum
from typing import Any
from typing import Self

from PyQt6.QtCore import QObject
from PyQt6.QtCore import QTimer
from PyQt6.QtCore import pyqtSignal

from src.chat.ircconnection import ChatterInfo
from src.chat.ircconnection import IrcConnection
from src.client.chat_config import ChatConfig
from src.client.user import UserRelationModel
from src.model.chat.channel import Channel
from src.model.chat.channel import ChannelID
from src.model.chat.channel import ChannelType
from src.model.chat.channel import Lines
from src.model.chat.channelchatter import ChannelChatter
from src.model.chat.channelchatterset import ChannelChatterset
from src.model.chat.channelset import Channelset
from src.model.chat.chat import Chat
from src.model.chat.chatline import ChatLine
from src.model.chat.chatline import ChatLineMetadataBuilder
from src.model.chat.chatline import ChatLineType
from src.model.chat.chatter import Chatter
from src.model.chat.chatterset import Chatterset


@dataclass(slots=True)
class HiddenChatter:
    hostname: str
    elevations: dict[ChannelID, str]


def _call(fn: Callable[..., None], *args: Any) -> Iterator[None]:
    fn(*args)
    yield


class ChatController(QObject):
    """
    Connection events go through one FIFO queue processed in time slices, so that a big
    batch (e.g. a channel's full chatter list) yields to the event loop without letting
    later events overtake it
    """

    WORK_BUDGET = 0.015

    join_requested = pyqtSignal(object)
    chatter_away_changed = pyqtSignal(object)
    busy_changed = pyqtSignal(bool)

    def __init__(
        self,
        connection: IrcConnection,
        model: Chat,
        user_relations: UserRelationModel,
        chat_config: ChatConfig,
        line_metadata_builder: ChatLineMetadataBuilder,
    ) -> None:
        QObject.__init__(self)
        self._connection = connection
        self._model = model
        self._user_relations = user_relations
        self._chat_config = chat_config
        self._chat_config.updated.connect(self._at_config_updated)
        self._line_metadata_builder = line_metadata_builder
        self._hidden: dict[str, HiddenChatter] = {}

        self.busy = False
        self._work: deque[Iterator[None]] = deque()
        self._work_timer = QTimer(self)
        self._work_timer.setSingleShot(True)
        self._work_timer.timeout.connect(self._run_work)

        c = connection
        for signal, handler in (
            (c.new_line, self._at_new_line),
            (c.channel_chatter_left, self._at_channel_chatter_left),
            (c.channel_chatter_joined, self._at_channel_chatter_joined),
            (c.chatter_quit, self._at_chatter_quit),
            (c.quit_channel, self._at_quit_channel),
            (c.chatter_renamed, self._at_chatter_renamed),
            (c.chatter_away_changed, self._at_chatter_away_changed),
            (c.new_chatter_elevation, self._at_new_chatter_elevation),
            (c.new_channel_topic, self._at_new_channel_topic),
            (c.connected, self._at_connected),
            (c.disconnected, self._at_disconnected),
            (c.new_server_message, self._at_new_server_message),
        ):
            signal.connect(self._queued(handler))
        c.new_channel_chatters.connect(
            lambda cid, chatters: self._schedule(self._add_channel_chatters(cid, chatters)),
        )

    @classmethod
    def build(
        cls,
        connection: IrcConnection,
        model: Chat,
        user_relations: UserRelationModel,
        chat_config: ChatConfig,
        line_metadata_builder: ChatLineMetadataBuilder,
        **kwargs: Any,
    ) -> Self:
        return cls(connection, model, user_relations, chat_config, line_metadata_builder)

    def _queued(self, handler: Callable[..., None]) -> Callable[..., None]:
        return lambda *args: self._schedule(_call(handler, *args))

    def _schedule(self, work: Iterator[None]) -> None:
        self._work.append(work)
        if len(self._work) == 1:
            self._run_work()

    def _run_work(self) -> None:
        deadline = time.perf_counter() + self.WORK_BUDGET
        try:
            while self._work:
                for _ in self._work[0]:
                    if time.perf_counter() >= deadline:
                        self._set_busy(True)
                        return
                self._work.popleft()
        except Exception:
            self._work.popleft()
            raise
        finally:
            if self._work:
                self._work_timer.start()
            else:
                self._set_busy(False)

    def _set_busy(self, value: bool) -> None:
        if self.busy != value:
            self.busy = value
            self.busy_changed.emit(value)

    @property
    def _channels(self) -> Channelset:
        return self._model.channels

    @property
    def _chatters(self) -> Chatterset:
        return self._model.chatters

    @property
    def _ccs(self) -> ChannelChatterset:
        return self._model.channelchatters

    def _check_add_new_channel(self, cid: ChannelID) -> Channel:
        if cid not in self._channels:
            channel = Channel(cid, Lines(), "")
            self._channels[cid] = channel
            if cid.type == ChannelType.PRIVATE:
                self._add_me_to_channel(channel)
                self._reveal(cid.name, away=True)
                self._join_chatter_to_his_privchannel(cid.name)
        return self._channels[cid]

    def _add_me_to_channel(self, channel: Channel) -> None:
        my_name = self._connection.nickname
        me = None if my_name is None else self._chatters.get(my_name, None)
        if me is not None:
            cc = ChannelChatter(channel, me, "")
            self._ccs[(channel.id_key, me.id_key)] = cc

    def _join_chatter_to_his_privchannel(self, name):
        channel = self._channels.get(ChannelID.private_cid(name), None)
        if channel is None:
            return
        chatter = self._chatters.get(name, None)
        if chatter is None:
            return
        key = (channel.id_key, chatter.id_key)
        if key not in self._ccs:
            self._ccs[key] = ChannelChatter(channel, chatter, "")

    def _check_add_new_chatter(self, cinfo: ChatterInfo) -> Chatter:
        if cinfo.name not in self._chatters:
            chatter = Chatter(cinfo.name, cinfo.hostname, bool(cinfo.away))
            self._chatters[chatter.name] = chatter
            self._join_chatter_to_his_privchannel(chatter.name)
            return chatter
        chatter = self._chatters[cinfo.name]
        if cinfo.away is not None:
            self._set_away(chatter, cinfo.away)
        return chatter

    def _set_away(self, chatter: Chatter, away: bool) -> None:
        if chatter.away != away:
            chatter.update(away=away)
            self.chatter_away_changed.emit(chatter)

    def _at_chatter_away_changed(self, name: str, away: bool) -> None:
        if not away:
            self._reveal(name, away=False)
        if (chatter := self._chatters.get(name)) is not None:
            self._set_away(chatter, away)
            if away and not self._chat_config.load_away_chatters:
                self._hide(chatter)

    def _hide(self, chatter: Chatter) -> None:
        ccs = list(chatter.channels.values())
        if chatter.name == self._connection.nickname or any(
            cc.channel.id_key.type != ChannelType.PUBLIC for cc in ccs
        ):
            return
        if ccs:
            elevations = {cc.channel.id_key: cc.elevation for cc in ccs}
            self._hidden[chatter.name] = HiddenChatter(chatter.hostname, elevations)
        self._chatters.pop(chatter.name, None)

    def _reveal(self, name: str, away: bool) -> None:
        if (hidden := self._hidden.pop(name, None)) is None:
            return
        chatter = self._check_add_new_chatter(ChatterInfo(name, hidden.hostname, "", away))
        for cid, elevation in hidden.elevations.items():
            if (channel := self._channels.get(cid)) is not None:
                self._ccs[(cid, name)] = ChannelChatter(channel, chatter, elevation)

    def _add_or_update_cc(self, cid, cinfo):
        hiding = not self._chat_config.load_away_chatters and cid.type == ChannelType.PUBLIC
        if (
            hiding
            and (cinfo.away or cinfo.name in self._hidden)
            and cinfo.name not in self._chatters
            and cinfo.name != self._connection.nickname
        ):
            hidden = self._hidden.setdefault(cinfo.name, HiddenChatter(cinfo.hostname, {}))
            hidden.elevations[cid] = cinfo.elevation
            return
        channel = self._check_add_new_channel(cid)
        chatter = self._check_add_new_chatter(cinfo)
        key = (channel.id_key, chatter.id_key)
        if key not in self._ccs:
            cc = ChannelChatter(channel, chatter, cinfo.elevation)
            self._ccs[key] = cc
        else:
            self._ccs[key].update(elevation=cinfo.elevation)
        if hiding and chatter.away:
            self._hide(chatter)

    def _remove_cc(self, cid, cinfo):
        key = (cid, cinfo.name)
        self._ccs.pop(key, None)

    def _add_line(self, channel, line):
        data = self._line_metadata_builder.get_meta(channel, line)
        channel.lines.add_line(data)
        self._trim_channel_lines(channel)

    def _at_new_line(self, cid, cinfo, line):
        if cid.type == ChannelType.PUBLIC and cid not in self._channels:
            return

        if self._should_ignore_chatter(cid, line.sender):
            return

        if cid.type == ChannelType.PRIVATE:
            self._check_add_new_channel(cid)
            # If a chatter messages us without having joined any channel, this
            # is where we first hear of him
            if cinfo is not None:
                if cinfo.name not in self._chatters:
                    self._check_add_new_chatter(cinfo)
                self._add_or_update_cc(cid, cinfo)

        self._add_line(self._channels[cid], line)

    def _add_channel_chatters(
        self,
        cid: ChannelID,
        chatters: Iterable[ChatterInfo],
    ) -> Iterator[None]:
        seen_channel = False
        for c in chatters:
            # stop if the channel got closed between slices
            if cid in self._channels:
                seen_channel = True
            elif seen_channel:
                return
            self._add_or_update_cc(cid, c)
            yield

    def _at_channel_chatter_joined(self, cid, chatter):
        self._add_or_update_cc(cid, chatter)
        self._announce_join(cid, chatter)

    def _at_channel_chatter_left(self, cid, chatter):
        self._announce_part(cid, chatter)
        self._remove_cc(cid, chatter)
        if (hidden := self._hidden.get(chatter.name)) is not None:
            hidden.elevations.pop(cid, None)
            if not hidden.elevations:
                del self._hidden[chatter.name]

    def _at_chatter_quit(self, chatter, msg):
        self._hidden.pop(chatter.name, None)
        chatter_obj = self._chatters.get(chatter.name, None)
        if chatter_obj is None:
            return
        for cc in chatter_obj.channels.values():
            self._announce_quit(cc.channel.id_key, chatter, msg)
        self._chatters.pop(chatter.name, None)

    def _joinpart(fn):
        def wrap(self, cid, chatter, *args, **kwargs):
            if not self._chat_config.joinsparts:
                return
            if self._should_ignore_chatter(cid, chatter.name):
                return
            channel = self._channels.get(cid, None)
            if channel is None:
                return
            return fn(self, channel, chatter, *args, **kwargs)
        return wrap

    def _announce(self, channel, text):
        line = ChatLine(None, text, ChatLineType.INFO)
        self._add_line(channel, line)

    def _announce_chatter(self, channel, chatter, text):
        line = ChatLine(chatter.name, text, ChatLineType.INFO)
        self._add_line(channel, line)

    @_joinpart
    def _announce_join(self, channel, chatter):
        self._announce_chatter(channel, chatter, "joined the channel.")

    @_joinpart
    def _announce_part(self, channel, chatter):
        self._announce_chatter(channel, chatter, "left the channel.")

    def _announce_quit(self, cid, chatter, message):
        if (
            not self._chat_config.joinsparts
            and cid.type != ChannelType.PRIVATE
        ):
            return
        if self._should_ignore_chatter(cid, chatter.name):
            return
        channel = self._channels.get(cid, None)
        if channel is None:
            return
        prefix = "quit"
        if chatter.name in message:     # Silence default messages
            message = f"{prefix}."
        else:
            message = f"{prefix}: {message}"
        self._announce_chatter(channel, chatter, message)

    def _at_quit_channel(self, cid):
        self._delete_channel_ignoring_connection(cid)

    def _at_chatter_renamed(self, old, new):
        if (hidden := self._hidden.pop(old, None)) is not None:
            self._hidden[new] = hidden
        if old not in self._chatters:
            return
        self._chatters[old].update(name=new)

    def _at_new_chatter_elevation(self, cid, chatter, added, removed):
        def merged(old: str) -> str:
            return ''.join(c for c in old + added if c not in removed)

        if (cc := self._ccs.get((cid, chatter.name))) is not None:
            cc.update(elevation=merged(cc.elevation))
        elif (hidden := self._hidden.get(chatter.name)) is not None and cid in hidden.elevations:
            hidden.elevations[cid] = merged(hidden.elevations[cid])

    def _at_new_channel_topic(self, cid, topic):
        channel = self._channels.get(cid)
        if channel is None:
            return
        channel.update(topic=topic)

    def _at_connected(self):
        privchannels = self._save_privchannels()
        self._channels.clear()
        self._chatters.clear()
        self._ccs.clear()
        self._hidden.clear()
        self._model.connected = True
        self._restore_privchannels(privchannels)

    def _save_privchannels(self):
        return [c for c in self._channels if c.type == ChannelType.PRIVATE]

    def _restore_privchannels(self, cids):
        for cid in cids:
            self.join_channel(cid)

    def _at_disconnected(self):
        self._model.connected = False

    def _at_new_server_message(self, msg):
        self._model.add_server_message(msg)

    def _at_config_updated(self, option):
        if option == "max_chat_lines":
            for channel in self._channels.values():
                self._trim_channel_lines(channel)
        elif option == "load_away_chatters":
            if self._chat_config.load_away_chatters:
                self._schedule(self._reveal_all())
            else:
                self._schedule(self._hide_away())

    def _reveal_all(self) -> Iterator[None]:
        for name in list(self._hidden):
            if not self._chat_config.load_away_chatters:
                return
            self._reveal(name, away=True)
            yield

    def _hide_away(self) -> Iterator[None]:
        for name in [c.name for c in self._chatters.values() if c.away]:
            if self._chat_config.load_away_chatters:
                return
            if (chatter := self._chatters.get(name)) is not None and chatter.away:
                self._hide(chatter)
            yield

    def _trim_channel_lines(self, channel):
        max_ = self._chat_config.max_chat_lines
        trim_count = self._chat_config.chat_line_trim_count
        if len(channel.lines) <= max_:
            return
        trim_amount = max(trim_count, len(channel.lines) - max_)
        channel.lines.remove_lines(trim_amount)

    # User actions start here.
    def send_message(self, cid: ChannelID, message: str, reply_to: str | None = None) -> None:
        action, msg = MessageAction.parse_message(message)
        try:
            if action == MessageAction.MSG:
                if self._connection.send_message(cid.name, msg, reply_to):
                    self._echo_line(cid, msg, reply_to=reply_to)
            elif action == MessageAction.PRIVMSG:
                chatter_name, msg = msg.split(" ", 1)
                if self._connection.send_message(chatter_name, msg):
                    self._echo_line(ChannelID.private_cid(chatter_name), msg)
            elif action == MessageAction.ME:
                if self._connection.send_action(cid.name, msg, reply_to):
                    self._echo_line(cid, msg, ChatLineType.ACTION, reply_to)
            elif action == MessageAction.SEEN:
                self._connection.send_action("nickserv", f"info {msg}")
            elif action == MessageAction.TOPIC:
                self._connection.set_topic(cid.name, msg)
            elif action == MessageAction.JOIN:
                self._connection.join(msg)
            else:
                pass    # TODO - raise 'Sending failed' error back to the view?
        except ValueError:
            notice = (
                "Sending failed. Message is too long or contains invalid"
                " character."
            )
            self._announce(self._channels[cid], notice)
        except Exception:
            notice = "Sending failed. Check your connection."
            self._announce(self._channels[cid], notice)

    def join_channel(self, cid: ChannelID) -> None:
        # Don't join a private channel with ourselves
        if (
            cid.type == ChannelType.PRIVATE
            and cid.name == self._connection.nickname
        ):
            return

        self.join_requested.emit(cid)
        if cid.type == ChannelType.PUBLIC:
            self._connection.join(cid.name)
        else:
            self._check_add_new_channel(cid)

    def join_public_channel(self, name: str) -> None:
        self.join_channel(ChannelID(ChannelType.PUBLIC, name))

    def join_private_channel(self, name):
        self.join_channel(ChannelID(ChannelType.PRIVATE, name))

    def _echo_line(
        self,
        cid: ChannelID,
        msg: str,
        type_: ChatLineType = ChatLineType.MESSAGE,
        reply_to: str | None = None,
    ) -> None:
        if not self._connection.echoes_messages:
            line = ChatLine(self._connection.nickname, msg, type_, reply_to=reply_to)
            self._schedule(_call(self._at_new_line, cid, None, line))

    def leave_channel(self, cid, reason):
        if cid.type == ChannelType.PRIVATE:
            self._delete_channel_ignoring_connection(cid)
        else:
            if not self._connection.part(cid.name, reason):
                # We're disconnected from IRC - allow user to close tabs anyway
                self._delete_channel_ignoring_connection(cid)

    def _delete_channel_ignoring_connection(self, cid):
        self._channels.pop(cid, None)
        if cid.type == ChannelType.PUBLIC:
            for name, hidden in list(self._hidden.items()):
                if hidden.elevations.pop(cid, None) is not None and not hidden.elevations:
                    del self._hidden[name]

    def _should_ignore_chatter(self, cid, name):
        if name is None:
            return False
        if cid.type == ChannelType.PUBLIC:
            cc = self._ccs.get((cid, name), None)
            if cc is None or cc.is_mod() or cc.chatter.is_base_channel_mod():
                return False

        chatter = self._chatters.get(name, None)
        if chatter is None:
            return False
        name = chatter.name
        id_ = None if chatter.player is None else chatter.player.id
        if self._user_relations.is_foe(id_, name):
            if self._user_relations.is_chatterbox(id_, name):
                return True
            else:
                return self._chat_config.ignore_foes
        return self._user_relations.is_chatterbox(id_, name)


class MessageAction(Enum):
    MSG = "message"
    UNKNOWN = "unknown"
    PRIVMSG = "/msg "
    ME = "/me "
    SEEN = "/seen "
    TOPIC = "/topic "
    JOIN = "/join "

    @classmethod
    def parse_message(cls, msg: str) -> tuple[MessageAction, str]:
        if not msg.startswith("/"):
            return cls.MSG, msg

        for cmd in cls:
            if cmd in [cls.MSG, cls.UNKNOWN]:
                continue
            if msg.startswith(cmd.value):
                return cmd, msg[len(cmd.value):]

        return cls.UNKNOWN, msg
