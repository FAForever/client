import json
import logging
import os
import stat
import sys
from typing import Any
from typing import ClassVar

from PyQt6.QtCore import QObject
from PyQt6.QtCore import QUrl
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtNetwork import QNetworkAccessManager
from PyQt6.QtNetwork import QNetworkReply
from PyQt6.QtNetwork import QNetworkRequest

from src.config import Settings
from src.connectivity.IceAdapterPlatformOptions import ICE_ADAPTERS
from src.connectivity.IceAdapterPlatformOptions import forced_version
from src.decorators import with_logger
from src.util import ICE_ADAPTER_DIR
from src.vaults.dialogs import download_file


@with_logger
class IceAdapterManager(QObject):
    _logger: ClassVar[logging.Logger]

    done = pyqtSignal()
    failed = pyqtSignal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.nam = QNetworkAccessManager()
        self.nam.finished.connect(self.on_releases_received)
        self._background_refresh = True

    @property
    def adapter_kind(self) -> str:
        return Settings.get("iceadapter/kind", "java")

    @property
    def forced_version(self) -> str:
        return forced_version(self.adapter_kind)

    @property
    def latest_version(self) -> str:
        return Settings.get(f"iceadapter/{self.adapter_kind}_latest", "")

    def local_adapter_path(self) -> str:
        if not (version := self.forced_version or self.latest_version):
            return ""
        return os.path.join(ICE_ADAPTER_DIR, ICE_ADAPTERS[self.adapter_kind].filename(version))

    def get_releases(self) -> None:
        # with an adapter already on disk, launch with it and only update it for next time
        self._background_refresh = os.path.isfile(self.local_adapter_path())
        if self._background_refresh:
            self.done.emit()
        url_str = Settings.get(f"{self.adapter_kind.upper()}_ICE_ADAPTER_RELEASE_URL", "")
        req = QNetworkRequest(QUrl(url_str))
        self.nam.get(req)

    def on_releases_received(self, reply: QNetworkReply) -> None:
        if reply.error() != reply.NetworkError.NoError:
            self._logger.error(
                "Could not get ICE adapter releases from GitHub API (%s): %s",
                reply.url().url(),
                reply.errorString(),
            )
            self._finish(f"Could not get ICE adapter releases: {reply.errorString()}")
            return
        releases = json.loads(reply.readAll().data())

        if self.forced_version:
            for release in releases:
                if (
                    release["tag_name"] == self.forced_version
                    and self.download_if_necessary(release["assets"])
                ):
                    self._finish()
                    return

        for release in releases:
            if self.download_if_necessary(release["assets"]):
                if self.latest_version != release["tag_name"]:
                    Settings.set(f"iceadapter/{self.adapter_kind}_latest", release["tag_name"])
                self._finish()
                return

        self._finish("No usable ICE adapter release found")

    def _finish(self, error: str = "") -> None:
        if self._background_refresh:
            return
        self._background_refresh = True
        if error:
            self.failed.emit(error)
        else:
            self.done.emit()

    def download_if_necessary(self, assets: list[dict[str, Any]]) -> bool:
        for asset in assets:
            if ICE_ADAPTERS[self.adapter_kind].matches(asset["name"]):
                url = asset["browser_download_url"]
                filename = os.path.basename(url)
                path = os.path.join(ICE_ADAPTER_DIR, filename)
                if not os.path.exists(path):
                    silent = self._background_refresh
                    if not download_file(url, ICE_ADAPTER_DIR, filename, "Tool", silent=silent):
                        return False
                if sys.platform != "win32":
                    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
                return True
        else:
            return False
