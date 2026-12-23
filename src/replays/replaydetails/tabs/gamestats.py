from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QGridLayout
from PyQt6.QtWidgets import QLabel
from PyQt6.QtWidgets import QStackedWidget
from PyQt6.QtWidgets import QTabWidget
from PyQt6.QtWidgets import QVBoxLayout
from PyQt6.QtWidgets import QWidget
lazy import numpy as np
lazy import pyqtgraph as pg

from src.qt.graphics.labeledbargraphitem import LabeledBarGraphItem
from src.qt.graphics.plotstyle import PlotColors
from src.qt.graphics.plotstyle import apply_colors
from src.replays.replaydetails.replayreader import ReplayParser
from src.replays.replaydetails.tabs.gamestats_types import GameStats
from src.replays.replaydetails.tabs.gamestats_types import PlayerGameStats
from src.replays.replaydetails.tabs.gamesummary import SummaryView
from src.replays.replaydetails.tabs.gameunits import UnitsView

BAR_GROUP_WIDTH = 0.8


class PlotsUI:
    def setupUi(self, widget: QWidget) -> None:
        main_layout = QVBoxLayout(widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget()

        summary_tab = QWidget()
        summary_layout = QVBoxLayout(summary_tab)
        summary_layout.setContentsMargins(0, 6, 0, 0)
        note = QLabel(
            "Recorded at the end of the game. Click a column to sort players within their team.",
        )
        note.setWordWrap(True)
        summary_layout.addWidget(note)
        self.summary = SummaryView()
        summary_layout.addWidget(self.summary)
        self.tabs.addTab(summary_tab, "Summary")

        resource_tab = QWidget()
        self.resourceLayout = QGridLayout(resource_tab)
        self.resourceLayout.setContentsMargins(1, 6, 0, 0)
        self.tabs.addTab(resource_tab, "Resources")

        self.units = UnitsView()
        self.tabs.addTab(self.units, "Units")
        main_layout.addWidget(self.tabs)


def bar_shift(index: int, total_bars: int, bar_width: float) -> float:
    return (index - total_bars / 2 + 0.5) * bar_width


class PlotsWidget(QWidget):
    def __init__(self) -> None:
        QWidget.__init__(self)
        self.ui = PlotsUI()
        self.ui.setupUi(self)
        self.ui.tabs.currentChanged.connect(self.on_main_tab_changed)

        self.replay = ReplayParser()
        self.stats: tuple[PlayerGameStats, ...] = ()

        self.tab_history = set()
        self.tab_fillers = (
            lambda: None,  # the summary is filled when the replay is set
            self.add_resource_plots,
            lambda: self.ui.units.set_stats(self.replay, list(self.stats)),
        )

    def initialize(self, data: GameStats, replay: ReplayParser) -> None:
        self.replay = replay
        self.stats = tuple(data["stats"])
        self.ui.summary.set_stats(replay, list(self.stats))
        self.tab_history.add(0)

    def on_main_tab_changed(self, index: int) -> None:
        if index in self.tab_history:
            return
        self.tab_history.add(index)
        self.tab_fillers[index]()

    def _create_income_plots(self) -> list[pg.PlotWidget]:
        plots = []

        player_names = [player["name"] for player in self.stats]
        x_pos = np.arange(len(player_names))
        bar_width = BAR_GROUP_WIDTH / 3
        palette = PlotColors.from_theme().palette
        colors = {
            "mass": palette[0:3],
            "energy": palette[3:6],
        }
        for resource in ("mass", "energy"):
            plot = pg.PlotWidget(title=f"{resource.capitalize()}")
            plot.setLabel("left", resource)
            plot.addLegend()

            metrics = (
                (f"{resource}in", "total", "Collected"),
                (f"{resource}out", "total", "Spent"),
                (f"{resource}out", "excess", "Wasted"),
            )
            for i, (category, metric, name) in enumerate(metrics):
                values = [player["resources"][category][metric] for player in self.stats]
                bar = LabeledBarGraphItem(
                    categories=player_names,
                    x=x_pos + bar_shift(i, len(metrics), bar_width),
                    height=values,
                    width=bar_width,
                    brush=colors[resource][i],
                    name=name,
                )
                plot.addItem(bar.item)
            plot.getAxis("bottom").setTicks([[(i, name) for i, name in enumerate(player_names)]])
            apply_colors(plot)
            plots.append(plot)
        return plots

    def _create_income_breakdown_plots(self) -> list[pg.PlotWidget]:
        plots = []

        player_names = [player["name"] for player in self.stats]
        x_pos = np.arange(len(player_names))
        bar_width = BAR_GROUP_WIDTH / 2

        palette = PlotColors.from_theme().palette
        colors = {
            "mass": (palette[0], palette[5]),
            "energy": (palette[3], palette[4]),
        }
        for resource in ("mass", "energy"):
            plot = pg.PlotWidget(title=f"{resource.title()} Income Breakdown")
            plot.setLabel("left", resource)
            plot.addLegend()

            total = np.array(
                [player["resources"][f"{resource}in"]["total"] for player in self.stats],
            )
            reclaimed = np.array(
                [player["resources"][f"{resource}in"]["reclaimed"] for player in self.stats],
            )
            produced = total - reclaimed
            for i, (name, val) in enumerate(zip(("Produced", "Reclaimed"), (produced, reclaimed))):
                bar = LabeledBarGraphItem(
                    categories=player_names,
                    x=x_pos + bar_shift(i, 2, bar_width),
                    height=val,
                    width=bar_width,
                    brush=colors[resource][i],
                    name=name,
                )
                plot.addItem(bar.item)
            plot.getAxis("bottom").setTicks(
                [[(i, name) for i, name in enumerate(player_names)]],
            )
            apply_colors(plot)
            plots.append(plot)
        return plots

    def add_resource_plots(self) -> None:
        income_plots = self._create_income_plots()
        breakdown_plots = self._create_income_breakdown_plots()
        for index, plot in enumerate(income_plots + breakdown_plots):
            self.ui.resourceLayout.addWidget(plot, index // 2, index % 2)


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
        data = replay.game_stats
        if not data:
            return
        plots = PlotsWidget()
        self.ui.stack.addWidget(plots)
        plots.initialize(data, replay)
        self.ui.stack.setCurrentIndex(1)
