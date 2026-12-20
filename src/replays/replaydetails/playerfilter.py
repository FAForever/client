from PyQt6.QtCore import Qt
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtGui import QIcon
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QAbstractButton
from PyQt6.QtWidgets import QButtonGroup
from PyQt6.QtWidgets import QCheckBox
from PyQt6.QtWidgets import QScrollArea
from PyQt6.QtWidgets import QTabWidget
from PyQt6.QtWidgets import QVBoxLayout
from PyQt6.QtWidgets import QWidget

from src.qt.utils import block_signals
from src.replays.replaydetails.replayreader import ReplayParser
from src.replays.replaydetails.utils import PLAYER_COLORS

FILTER_MIN_WIDTH = 220


def player_color(replay: ReplayParser, army: int) -> str:
    return PLAYER_COLORS[int(replay.army[army]["PlayerColor"]) - 1]


def color_icon(replay: ReplayParser, army: int) -> QIcon:
    pixmap = QPixmap(10, 10)
    pixmap.fill(QColor(player_color(replay, army)))
    return QIcon(pixmap)


class PlayerFilter(QWidget):
    changed = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("overview_widget")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        layout = QVBoxLayout(self)
        self.select_all = QCheckBox("Select All")
        self.select_all.setChecked(True)
        layout.addWidget(self.select_all)
        layout.addSpacing(6)
        self.players_layout = QVBoxLayout()
        layout.addLayout(self.players_layout)
        layout.addStretch()

        self.group = QButtonGroup(self)
        self.group.setExclusive(False)
        self.group.addButton(self.select_all)
        self.group.buttonToggled.connect(self.on_toggled)
        self.checkboxes: dict[int, QCheckBox] = {}

    def set_players(self, replay: ReplayParser, teams: list[list[int]]) -> None:
        for checkbox in self.checkboxes.values():
            self.group.removeButton(checkbox)
            checkbox.hide()
            checkbox.deleteLater()
        while self.players_layout.takeAt(0) is not None:
            pass
        self.checkboxes = {}
        with block_signals(self.group):
            self.select_all.setChecked(True)

        separate_teams = any(len(team) > 1 for team in teams)
        for team in teams:
            for army in team:
                checkbox = QCheckBox(str(replay.army[army]["PlayerName"]))
                checkbox.setIcon(color_icon(replay, army))
                checkbox.setChecked(True)
                self.group.addButton(checkbox)
                self.players_layout.addWidget(checkbox)
                self.checkboxes[army] = checkbox
            if separate_teams:
                self.players_layout.addSpacing(12)

    def on_toggled(self, button: QAbstractButton, checked: bool) -> None:
        with block_signals(self.group):
            if button is self.select_all:
                for checkbox in self.checkboxes.values():
                    checkbox.setChecked(checked)
            else:
                self.select_all.setChecked(all(box.isChecked() for box in self.checkboxes.values()))
        self.changed.emit()

    def visible(self) -> set[int]:
        return {army for army, checkbox in self.checkboxes.items() if checkbox.isChecked()}


class PlayerFilterPanel(QTabWidget):
    def __init__(self) -> None:
        super().__init__()
        self.filter = PlayerFilter()
        self.changed = self.filter.changed
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(self.filter)
        self.addTab(self.scroll, "Players")
        self.setUsesScrollButtons(False)

    def set_players(self, replay: ReplayParser, teams: list[list[int]]) -> None:
        self.filter.set_players(replay, teams)
        # a scroll area doesn't widen to its content by itself
        scrollbar = self.scroll.verticalScrollBar().sizeHint().width()
        content_width = self.filter.sizeHint().width() + scrollbar
        self.scroll.setMinimumWidth(max(FILTER_MIN_WIDTH, content_width))

    def visible(self) -> set[int]:
        return self.filter.visible()
