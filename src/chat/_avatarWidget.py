from collections.abc import Callable
from typing import TYPE_CHECKING
from typing import Self

from PyQt6.QtCore import QObject
from PyQt6.QtCore import QSize
from PyQt6.QtGui import QIcon
from PyQt6.QtGui import QPixmap
from PyQt6.QtNetwork import QNetworkReply
from PyQt6.QtWidgets import QListWidgetItem
from PyQt6.QtWidgets import QMessageBox
from PyQt6.QtWidgets import QPushButton

from src.api.ApiBase import api_error_text
from src.api.avatar_api import AvatarApiConnector
from src.api.models.Avatar import Avatar
from src.downloadManager import CachedImageDownloader
from src.downloadManager import DownloadRequest
from src.util.theme import ThemeSet

if TYPE_CHECKING:
    from src.client._clientwindow import ClientWindow
    from src.client.user import User


class AvatarWidget(QObject):
    def __init__(
        self,
        parent_widget: ClientWindow,
        me: User,
        avatar_dler: CachedImageDownloader,
        theme: ThemeSet,
    ) -> None:
        QObject.__init__(self, parent_widget)

        self._parent_widget = parent_widget
        self._me = me
        self._avatar_dler = avatar_dler
        self._api = AvatarApiConnector()

        self.requests: dict[str, DownloadRequest] = {}
        self.buttons: dict[str, QPushButton] = {}

        self.set_theme(theme)

        self.base.finished.connect(self.clean)

    @classmethod
    def builder(
        cls,
        parent_widget: ClientWindow,
        me: User,
        avatar_dler: CachedImageDownloader,
        theme: ThemeSet,
    ) -> Callable[[], Self]:
        return lambda: cls(parent_widget, me, avatar_dler, theme)

    def set_theme(self, theme):
        formc, basec = theme.loadUiType("dialogs/avatar.ui")
        self.form = formc()
        self.base = basec(self._parent_widget)
        self.form.setupUi(self.base)

    @property
    def avatar_list(self):
        return self.form.avatarList

    def show(self):
        self._api.request_avatars(self._me.id, self.set_avatar_list, self._on_api_error)
        self.base.show()

    def select_avatar(self, avatar: Avatar | None) -> None:
        avatar_id = None if avatar is None else avatar.xd
        self._api.select_avatar(
            self._me.id, avatar_id, lambda _: self._on_avatar_selected(avatar), self._on_api_error,
        )

    def _on_avatar_selected(self, avatar: Avatar | None) -> None:
        if self._me.player is not None:
            info = None if avatar is None else {"url": avatar.url, "tooltip": avatar.tooltip}
            self._me.player.update(avatar=info)
        self.base.close()

    def _on_api_error(self, reply: QNetworkReply) -> None:
        if reply.error() != QNetworkReply.NetworkError.OperationCanceledError:
            QMessageBox.warning(self.base, "Avatar", api_error_text(reply))

    def set_avatar_list(self, avatars: list[Avatar]) -> None:
        self.avatar_list.clear()
        self.buttons.clear()

        self._add_avatar_item(None)
        for avatar in avatars:
            self._add_avatar_item(avatar)
            if (icon := self._avatar_dler.get_image(avatar.url)) is not None:
                self._set_avatar_icon(avatar.url, icon)
            else:
                req = DownloadRequest()
                req.done.connect(self._handle_avatar_download)
                self.requests[avatar.url] = req
                self._avatar_dler.download_image(avatar.url, req)

    def _add_avatar_item(self, avatar: Avatar | None) -> None:
        button = QPushButton()
        button.clicked.connect(lambda: self.select_avatar(avatar))
        if avatar is not None:
            button.setToolTip(avatar.tooltip)
            self.buttons[avatar.url] = button

        item = QListWidgetItem()
        item.setSizeHint(QSize(40, 20))

        self.avatar_list.addItem(item)
        self.avatar_list.setItemWidget(item, button)

    def _set_avatar_icon(self, url: str, icon: QPixmap) -> None:
        button = self.buttons[url]
        button.setIcon(QIcon(icon))
        button.setIconSize(icon.rect().size())

    def _handle_avatar_download(self, url: str, icon: QPixmap) -> None:
        del self.requests[url]
        self._set_avatar_icon(url, icon)

    def clean(self):
        self.setParent(None)    # let ourselves get GC'd
