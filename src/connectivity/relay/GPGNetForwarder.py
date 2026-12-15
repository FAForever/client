import logging

from PyQt6.QtCore import QObject
from PyQt6.QtCore import QTimer
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtNetwork import QAbstractSocket
from PyQt6.QtNetwork import QHostAddress
from PyQt6.QtNetwork import QTcpServer
from PyQt6.QtNetwork import QTcpSocket


class GPGNetForwarder(QObject):
    """
    The game connects to GPGNet once at startup and never retries, so this listens for it while the
    ICE adapter starts, then pipes bytes both ways, sending what the game wrote meanwhile first.
    """

    failed = pyqtSignal(str)
    adapter_connected = pyqtSignal()

    RETRY_INTERVAL_MS = 250
    MAX_CONNECT_ATTEMPTS = 80

    def __init__(self, logger: logging.Logger, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._logger = logger
        self._server = QTcpServer(self)
        self._server.newConnection.connect(self._on_game_connection)
        self._game: QTcpSocket | None = None
        self._adapter: QTcpSocket | None = None
        self._adapter_port = 0
        self._attempts = 0
        self._pending = bytearray()
        self._closed = False
        self.bridged = False

        self._retry_timer = QTimer(self)
        self._retry_timer.setSingleShot(True)
        self._retry_timer.setInterval(self.RETRY_INTERVAL_MS)
        self._retry_timer.timeout.connect(self._connect_adapter)

    def listen(self) -> int:
        if not self._server.listen(QHostAddress.SpecialAddress.LocalHost):
            self._logger.error("GPGNet forwarder can't listen: %s", self._server.errorString())
            return 0
        return self._server.serverPort()

    def bridge_to(self, adapter_port: int) -> None:
        self._adapter_port = adapter_port
        self._try_bridge()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._retry_timer.stop()
        self._server.close()
        for socket in (self._game, self._adapter):
            if socket is not None:
                socket.close()

    def _on_game_connection(self) -> None:
        socket = self._server.nextPendingConnection()
        if socket is None:
            return
        if self._game is not None:
            self._logger.warning("Rejecting extra GPGNet connection")
            socket.close()
            return
        self._logger.info("Game connected to the GPGNet forwarder")
        self._game = socket
        self._server.close()
        socket.readyRead.connect(self._on_game_data)
        socket.disconnected.connect(self._on_disconnected)
        self._try_bridge()

    def _try_bridge(self) -> None:
        if self._closed or self._game is None or not self._adapter_port or self._adapter:
            return
        self._adapter = QTcpSocket(self)
        self._adapter.connected.connect(self._on_adapter_connected)
        self._adapter.errorOccurred.connect(self._on_adapter_error)
        self._connect_adapter()

    def _connect_adapter(self) -> None:
        assert self._adapter is not None
        self._attempts += 1
        self._adapter.connectToHost(QHostAddress.SpecialAddress.LocalHost, self._adapter_port)

    def _on_adapter_connected(self) -> None:
        assert self._adapter is not None
        self._logger.info("GPGNet forwarder connected to the ICE adapter on %d", self._adapter_port)
        self.bridged = True
        self._adapter.readyRead.connect(self._on_adapter_data)
        self._adapter.disconnected.connect(self._on_disconnected)
        if self._pending:
            self._adapter.write(bytes(self._pending))
            self._pending.clear()
        self.adapter_connected.emit()

    def _on_adapter_error(self, error: QAbstractSocket.SocketError) -> None:
        assert self._adapter is not None
        if self._closed or self.bridged:
            return
        if (
            error == QAbstractSocket.SocketError.ConnectionRefusedError
            and self._attempts < self.MAX_CONNECT_ATTEMPTS
        ):
            self._retry_timer.start()
            return
        reason = f"Can't connect to the ICE adapter's GPGNet port: {self._adapter.errorString()}"
        self._logger.error(reason)
        self.failed.emit(reason)

    def _on_game_data(self) -> None:
        assert self._game is not None
        data = self._game.readAll().data()
        if self.bridged:
            assert self._adapter is not None
            self._adapter.write(data)
        else:
            self._pending.extend(data)

    def _on_adapter_data(self) -> None:
        assert self._adapter is not None and self._game is not None
        self._game.write(self._adapter.readAll().data())

    def _on_disconnected(self) -> None:
        self._logger.info("GPGNet forwarder connection closed")
        self.close()
