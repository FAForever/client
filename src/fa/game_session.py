import logging
from enum import IntEnum
from typing import Any

from PyQt6.QtCore import QObject
from PyQt6.QtCore import QProcess
from PyQt6.QtCore import QTimer
from PyQt6.QtCore import pyqtSignal

from src import client
from src.config import setup_file_handler
from src.connectivity.IceAdapterClient import IceAdapterClient
from src.connectivity.IceAdapterManager import IceAdapterManager
from src.connectivity.IceAdapterProcess import IceAdapterProcess
from src.connectivity.IceServersPoller import IceServersPoller
from src.connectivity.relay.GPGNetForwarder import GPGNetForwarder
from src.connectivity.relay.GPGNetServer import GPGNetServer
from src.connectivity.relay.GPGProtocol import LobbyInitMode
from src.fa.game_process import instance as game_process_instance
from src.qt.utils import critical_msgbox
from src.qt.utils import tcp_server

logger = logging.getLogger(__name__)
# Log to a separate file to not pollute normal log with huge json dumps
logger.propagate = False
logger.addHandler(setup_file_handler("gamesession.log"))


class GameSessionState(IntEnum):
    # Game services are entirely off
    OFF = 0
    # We're listening on the game port
    LISTENING = 1
    # We've verified our connectivity and are idle
    IDLE = 2
    # Game has been launched but we're not connected yet
    LAUNCHED = 3
    # Game is running and we're relaying gpgnet commands
    RUNNING = 4


class GameSession(QObject):
    ready = pyqtSignal(int)
    gameFullSignal = pyqtSignal()
    game_launched = pyqtSignal(object)
    ice_poll_started = pyqtSignal()
    ice_poll_finished = pyqtSignal()
    launch_finished = pyqtSignal()

    def __init__(self, player_id: int, player_login: str) -> None:
        QObject.__init__(self)
        self._state = GameSessionState.OFF
        self._rehost = False
        self.game_uid: int | None = None
        self.game_name: str | None = None
        self.game_mod: str | None = None
        self.game_visibility: str | None = None
        self.game_map: str | None = None
        self.game_password: str | None = None
        self.player_id = player_id
        self.player_login = player_login

        self._joins, self._connects = [], []

        self._process = game_process_instance
        self._process.started.connect(self._launched)
        self._process.finished.connect(self._exited)

        self.state = GameSessionState.LISTENING

        self._relay_port = 0
        self.lobby_mode = LobbyInitMode.NORMAL

        self.gpg_server = GPGNetServer(player_id, player_login, logger)
        self.gpg_server.game_connected.connect(self.new_game_connection)
        self.gpg_server.game_full.connect(self.gameFullSignal.emit)
        self.gpg_server.game_launched.connect(lambda: self.game_launched.emit(self.lobby_mode))

        self.ice_adapter_process = None
        self.ice_adapter_client = None
        self.ice_servers_poller = None
        self.gpg_forwarder: GPGNetForwarder | None = None

        self.ice_adapter_manager = IceAdapterManager(self)
        self.ice_adapter_manager.done.connect(self.on_ice_version_set)
        self.ice_adapter_manager.failed.connect(self.abort_launch)

    def start_ice_adapter(
        self,
        game_uid: int,
        init_mode: LobbyInitMode = LobbyInitMode.NORMAL,
    ) -> None:
        self.game_uid = game_uid
        self.lobby_mode = init_mode
        self.gpg_forwarder = GPGNetForwarder(logger, self)
        self.gpg_forwarder.failed.connect(self.abort_launch)
        self.gpg_forwarder.adapter_connected.connect(self.launch_finished.emit)
        game_port = self.gpg_forwarder.listen()
        if not game_port:
            self.abort_launch("Could not open a port for the game's GPGNet connection")
            return
        self.ready.emit(game_port)
        self.ice_adapter_manager.get_releases()

    def on_ice_version_set(self) -> None:
        if self.gpg_forwarder is None:
            return
        assert self.game_uid is not None
        self.ice_servers_poller = IceServersPoller(self.game_uid)
        self.ice_servers_poller.failed.connect(self.abort_launch)
        if self.ice_adapter_manager.adapter_kind in ("java", "cpp"):
            self.ice_servers_poller.ice_servers_received.connect(self.start_bridged_process)
            self.ice_servers_poller.ice_servers_received.connect(self.ice_poll_finished.emit)
            self.ice_poll_started.emit()
            self.ice_servers_poller.request_ice_servers()
        else:
            self.start_standalone_process()

    def _start_ice_process(self, ice_port: int) -> None:
        assert self.game_uid is not None
        assert self.ice_servers_poller is not None
        self.ice_adapter_process = IceAdapterProcess(
            player_id=self.player_id,
            player_login=self.player_login,
            game_id=self.game_uid,
            port=ice_port,
            force_relay=IceAdapterProcess.ForceRelay.preferred_value(
                default=self.ice_servers_poller.force_relay,
            ),
        )
        self._relay_port = self.ice_adapter_process.gpg_port()
        process = self.ice_adapter_process.ice_adapter_process
        process.errorOccurred.connect(self._on_ice_process_error)
        process.finished.connect(self._on_ice_process_finished)
        self.ice_adapter_process.start()

    def start_standalone_process(self) -> None:
        ice_port = self.gpg_server.start(self.lobby_mode)
        self._start_ice_process(ice_port)
        self._bridge_game_to_adapter()

    def start_bridged_process(self) -> None:
        with tcp_server() as server:
            ice_port = server.serverPort()
        self._start_ice_process(ice_port)
        assert self.ice_adapter_process is not None
        self.ice_adapter_client = IceAdapterClient(game_session=self, logger=logger)
        self.ice_adapter_client.statusChanged.connect(self.on_bridged_process_started)
        self.ice_adapter_client.connect_("127.0.0.1", self.ice_adapter_process.port())

    def on_bridged_process_started(self, status: dict[str, Any]) -> None:
        logger.info(
            "ICE adapter started an listening on port %d for GPGNet connections",
            self._relay_port,
        )
        assert self.ice_adapter_client is not None
        self.ice_adapter_client.statusChanged.disconnect(self.on_bridged_process_started)
        self.set_ice_servers()
        self.set_lobby_init_mode()
        self._bridge_game_to_adapter()

    def _bridge_game_to_adapter(self) -> None:
        if self.gpg_forwarder is not None:
            self.gpg_forwarder.bridge_to(self._relay_port)

    def _on_ice_process_error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self.abort_launch(f"Could not start the ICE adapter: {error.name}")

    def _on_ice_process_finished(self, code: int, status: QProcess.ExitStatus) -> None:
        # IceAdapterProcess already told the user about a crash or an error code
        notify = status == QProcess.ExitStatus.NormalExit and code == 0
        self.abort_launch(f"ICE adapter exited with code {code}", notify=notify)

    def abort_launch(self, reason: str, *, notify: bool = True) -> None:
        if (forwarder := self.gpg_forwarder) is None or forwarder.bridged:
            return
        # deferred so that the object whose signal got us here isn't deleted while emitting it
        QTimer.singleShot(0, lambda: self._abort_launch(forwarder, reason, notify))

    def _abort_launch(self, forwarder: GPGNetForwarder, reason: str, notify: bool) -> None:
        if self.gpg_forwarder is not forwarder or forwarder.bridged:
            return
        logger.error("Aborting game launch: %s", reason)
        self.close_ice_adapter()
        self._process.kill_if_running()
        if notify:
            critical_msgbox(None, "Game launch failed", reason)

    def close_ice_adapter(self) -> None:
        self.gpg_server.close()
        if self.gpg_forwarder:
            if not self.gpg_forwarder.bridged:
                self.launch_finished.emit()
            self.gpg_forwarder.close()
            self.gpg_forwarder.deleteLater()
            self.gpg_forwarder = None
        if self.ice_adapter_client:
            self.ice_adapter_client.close()
            self.ice_adapter_client = None
        if self.ice_adapter_process:
            process = self.ice_adapter_process.ice_adapter_process
            process.errorOccurred.disconnect(self._on_ice_process_error)
            process.finished.disconnect(self._on_ice_process_finished)
            self.ice_adapter_process.close()
            self.ice_adapter_process = None
        self._relay_port = 0
        self.ice_servers_poller = None

    @property
    def relay_port(self) -> int:
        return self._relay_port

    @property
    def state(self) -> GameSessionState:
        return self._state

    @state.setter
    def state(self, val: GameSessionState) -> None:
        self._state = val

    def send(self, command: str, args: list[str | int]) -> None:
        logger.info("Outgoing relay message %s %s", command, args)
        client.instance.lobby_connection.send({
            "command": command,
            "target": "game",
            "args": args or [],
        })

    def set_ice_servers(self) -> None:
        if (
            not self.ice_adapter_client
            or not self.ice_adapter_client.connected
        ):
            logger.error("ICE adapter client not connected when calling setIceServers")
            return
        assert self.ice_servers_poller is not None
        self.ice_adapter_client.call("setIceServers", [self.ice_servers_poller.servers])

    def set_lobby_init_mode(self) -> None:
        if (
            not self.ice_adapter_client
            or not self.ice_adapter_client.connected
        ):
            logger.error(
                "ICE adapter client not connected when calling "
                "setLobbyInitMode",
            )
            return
        self.ice_adapter_client.call("setLobbyInitMode", [self.lobby_mode.name.lower()])

    def new_game_connection(self) -> None:
        logger.info("Game connected through GPGNet")
        self.state = GameSessionState.RUNNING

    def _launched(self) -> None:
        logger.info("Game has started")
        client.instance.lobby_reconnector.keepalive = True

    def _exited(self, code: int, status: QProcess.ExitStatus) -> None:
        self.state = GameSessionState.OFF
        logger.info("Game has exited. Status: %s. Code: %d", status, code)
        self.send('GameState', ['Ended'])
        client.instance.lobby_reconnector.keepalive = False

        if self._rehost:
            client.instance.host_game(
                title=self.game_name,
                mod=self.game_mod,
                visibility=self.game_visibility,
                mapname=self.game_map,
                password=self.game_password,
            )

        self._rehost = False
        self.game_uid = None
        self.game_name = None
        self.game_mod = None
        self.game_visibility = None
        self.game_map = None
        self.game_password = None
        self.close_ice_adapter()

    def on_game_message(self, command: str, args: list[str]) -> None:
        logger.info("Incoming GPGNet: %s %s", command, args)
        if command == "Rehost":
            self._rehost = True
        elif command == "GameFull":
            self.gameFullSignal.emit()
        elif command == "GameState" and len(args) > 0:
            if args[0] == "Launching":
                self.game_launched.emit(self.lobby_mode)
