from collections.abc import Callable

from PyQt6.QtCore import Qt
from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QPaintEvent
from PyQt6.QtWidgets import QLabel
from PyQt6.QtWidgets import QVBoxLayout
from PyQt6.QtWidgets import QWidget

from src.ui.busy_widget import BusyWidget


class LazyWidget(QWidget, BusyWidget):
    def __init__(self, factory: Callable[[], QWidget]) -> None:
        super().__init__()
        self._factory = factory
        self._load_pending = False
        self.widget: QWidget | None = None

        self._loading_label = QLabel("Loading...")
        self._loading_label.setObjectName("labelLoading")
        self._loading_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._loading_label)

    def busy_entered(self) -> None:
        self._load_pending = self.widget is None

    def busy_left(self) -> None:
        self._load_pending = False

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if self._load_pending:
            self._load_pending = False
            # wait until the loading label is on screen before blocking on the factory
            QTimer.singleShot(0, self._load)

    def _load(self) -> None:
        if self.widget is not None:
            return
        self.widget = self._factory()
        self.layout().replaceWidget(self._loading_label, self.widget)
        self._loading_label.deleteLater()
