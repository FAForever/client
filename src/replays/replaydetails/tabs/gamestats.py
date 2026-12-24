from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QLabel
from PyQt6.QtWidgets import QStackedWidget
from PyQt6.QtWidgets import QTabWidget
from PyQt6.QtWidgets import QVBoxLayout
from PyQt6.QtWidgets import QWidget

from src.replays.replaydetails.replayreader import ReplayParser
from src.replays.replaydetails.tabs.gamestats_types import PlayerGameStats
from src.replays.replaydetails.tabs.gamesummary import SummaryView
from src.replays.replaydetails.tabs.gameunits import UnitsView


class StatsPages(QTabWidget):
    def __init__(self, replay: ReplayParser, stats: list[PlayerGameStats]) -> None:
        super().__init__()
        summary_tab = QWidget()
        summary_layout = QVBoxLayout(summary_tab)
        summary_layout.setContentsMargins(0, 6, 0, 0)
        note = QLabel(
            "Recorded at the end of the game. Click a column to sort players within their team.",
        )
        note.setWordWrap(True)
        summary_layout.addWidget(note)
        self.summary = SummaryView()
        self.summary.set_stats(replay, stats)
        summary_layout.addWidget(self.summary)
        self.addTab(summary_tab, "Summary")

        self.units = UnitsView()
        self.units.set_stats(replay, stats)
        self.addTab(self.units, "Units")


class GameStatsUI:
    def _no_data(self) -> QLabel:
        label = QLabel("No game stats found")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        font = label.font()
        font.setBold(True)
        font.setPointSize(20)
        label.setFont(font)
        return label

    def setupUi(self, widget: QWidget) -> None:
        layout = QVBoxLayout(widget)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack)
        self.stack.addWidget(self._no_data())


class GameStatsWidget(QWidget):
    def __init__(self) -> None:
        QWidget.__init__(self)
        self.ui = GameStatsUI()
        self.ui.setupUi(self)

    def initialize(self, replay: ReplayParser) -> None:
        self._remove_old_plots()
        self.draw_stats(replay)

    def _remove_old_plots(self) -> None:
        while self.ui.stack.count() > 1:
            w = self.ui.stack.widget(1)
            assert w is not None
            self.ui.stack.removeWidget(w)
            w.deleteLater()

    def draw_stats(self, replay: ReplayParser) -> None:
        if not replay.game_stats:
            return
        self.ui.stack.addWidget(StatsPages(replay, list(replay.game_stats["stats"])))
        self.ui.stack.setCurrentIndex(1)
