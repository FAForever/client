import json
import os

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QAbstractItemView
from PyQt6.QtWidgets import QButtonGroup
from PyQt6.QtWidgets import QHBoxLayout
from PyQt6.QtWidgets import QHeaderView
from PyQt6.QtWidgets import QLabel
from PyQt6.QtWidgets import QRadioButton
from PyQt6.QtWidgets import QTableWidget
from PyQt6.QtWidgets import QTableWidgetItem
from PyQt6.QtWidgets import QTabWidget
from PyQt6.QtWidgets import QVBoxLayout
from PyQt6.QtWidgets import QWidget

from src import util
from src.replays.replaydetails.playerfilter import color_icon
from src.replays.replaydetails.replayreader import ReplayParser
from src.replays.replaydetails.tabs.buildorder import unit_label
from src.replays.replaydetails.tabs.gamestats_types import PlayerGameStats
from src.replays.replaydetails.tabs.gamesummary import Bar
from src.replays.replaydetails.tabs.gamesummary import BarChart
from src.replays.replaydetails.tabs.gamesummary import Rows
from src.replays.replaydetails.tabs.gamesummary import Teams
from src.replays.replaydetails.tabs.gamesummary import highlight_row
from src.replays.replaydetails.tabs.gamesummary import short
from src.replays.replaydetails.tabs.gamesummary import stats_by_team
from src.replays.replaydetails.utils import army_color

MEASURES = {"built": "Built", "lost": "Lost", "kills": "Enemy units killed"}
ALL_UNITS = "All units"
ALL_MASS = "All units, by mass"
CATEGORIES = {
    "Land": "land",
    "Air": "air",
    "Naval": "naval",
    "Structures": "structures",
    "Engineers": "engineer",
    "Transports": "transportation",
    "Tech 1": "tech1",
    "Tech 2": "tech2",
    "Tech 3": "tech3",
    "Experimental": "experimental",
    "SACUs": "sacu",
}
EQUIVALENTS = {
    **dict.fromkeys(("ual0001", "url0001", "uel0001", "xsl0001"), "ACU"),
    **dict.fromkeys(("uaa0303", "ura0303", "uea0303", "xsa0303"), "T3 fighters"),
}


def category_value(player: PlayerGameStats, category: str, measure: str) -> float:
    if category == ALL_UNITS:
        return player["general"][measure]["count"]
    if category == ALL_MASS:
        return player["general"][measure]["mass"]
    return player["units"][CATEGORIES[category]][measure]


class CategoryCharts(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.replay = ReplayParser()
        self.teams: Teams[PlayerGameStats] = []
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 0)
        self.charts = {measure: BarChart() for measure in MEASURES}
        for index, chart in enumerate(self.charts.values()):
            layout.addWidget(chart.plot, 4 if index else 5)
            if index:
                chart.plot.setXLink(self.charts["built"].plot)

        panel = QWidget()
        panel.setObjectName("overview_widget")
        panel_layout = QVBoxLayout(panel)
        self.buttons = QButtonGroup(self)
        for category in (ALL_UNITS, ALL_MASS, *CATEGORIES):
            button = QRadioButton(category)
            button.setChecked(category == ALL_UNITS)
            self.buttons.addButton(button)
            panel_layout.addWidget(button)
        panel_layout.addStretch()
        self.buttons.buttonClicked.connect(self.update_charts)
        layout.addWidget(panel)

    def set_stats(self, replay: ReplayParser, teams: Teams[PlayerGameStats]) -> None:
        self.replay, self.teams = replay, teams
        self.update_charts()

    def update_charts(self) -> None:
        category = self.buttons.checkedButton().text()
        values: dict[str, Teams[float]] = {
            measure: [
                (
                    team,
                    [(army, category_value(stats, category, measure)) for army, stats in players],
                )
                for team, players in self.teams
            ]
            for measure in MEASURES
        }
        highest = max(
            (value for teams in values.values() for _, players in teams for _, value in players),
            default=0,
        )
        for index, (measure, teams) in enumerate(values.items()):
            rows: Rows = []
            for _, players in teams:
                if rows:
                    rows.append(("", []))
                for army, value in players:
                    data = self.replay.army[army]
                    name = str(data["PlayerName"])
                    bar = Bar(value, army_color(data), f"{name}: {value:,.0f}")
                    rows.append(("" if index else name, [bar]))
            totals = ", ".join(
                f"{team}: {short(sum(value for _, value in players))}"
                for team, players in teams if team
            )
            title = MEASURES[measure] + (f"<br/><small>{totals}</small>" if totals else "")
            self.charts[measure].show_bars(title, rows, short, longest=highest)


class KeyUnitsTable(QTableWidget):
    def __init__(self) -> None:
        super().__init__()
        with open(os.path.join(util.COMMON_DIR, "unitdb", "unitdb.json")) as file:
            self.unit_names: dict[str, str] = json.load(file)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.verticalHeader().hide()
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)

    def unit_name(self, blueprint: str) -> str:
        return EQUIVALENTS.get(blueprint) or unit_label(self.unit_names, blueprint)

    def counts(self, player: PlayerGameStats) -> dict[str, tuple[int, ...]]:
        counts: dict[str, tuple[int, ...]] = {}
        for blueprint, stat in player["blueprints"].items():
            name = self.unit_name(blueprint)
            values = tuple(stat[measure] for measure in MEASURES)
            counts[name] = tuple(map(sum, zip(counts.get(name, (0, 0, 0)), values)))
        return counts

    def set_stats(self, replay: ReplayParser, teams: Teams[PlayerGameStats]) -> None:
        players = [stats for _, team in teams for _, stats in team]
        totals = self.team_counts([self.counts(stats) for stats in players])
        shared = [name for name in dict.fromkeys(EQUIVALENTS.values()) if name in totals]
        others = sorted(totals.keys() - set(shared), key=lambda name: (-totals[name][0], name))
        units = [name for name in (*shared, *others) if any(totals[name])]

        self.clear()
        self.setColumnCount(len(units) + 2)
        self.setHorizontalHeaderItem(0, QTableWidgetItem("Player"))
        health = QTableWidgetItem("Lowest\nACU health")
        health.setToolTip("Not always 0 for a lost ACU")
        self.setHorizontalHeaderItem(1, health)
        for column, name in enumerate(units, start=2):
            # e.g. EX Assault Bot: Galactic Colossus
            item = QTableWidgetItem(name.rpartition(": ")[2].replace(" ", "\n"))
            item.setToolTip(name)
            self.setHorizontalHeaderItem(column, item)

        self.setRowCount(sum(len(team) + bool(label) for label, team in teams))
        row = 0
        for label, team in teams:
            for army, stats in team:
                name = QTableWidgetItem(str(replay.army[army]["PlayerName"]))
                name.setIcon(color_icon(replay, army))
                self.fill_row(row, name, units, self.counts(stats))
                self.set_cell(row, 1, self.lowest_health(stats))
                row += 1
            if label:
                counts = self.team_counts([self.counts(stats) for _, stats in team])
                self.fill_row(row, QTableWidgetItem(label), units, counts)
                self.set_cell(row, 1, "")
                highlight_row(self, row)
                row += 1

    @staticmethod
    def team_counts(players: list[dict[str, tuple[int, ...]]]) -> dict[str, tuple[int, ...]]:
        names = {name for counts in players for name in counts}
        return {
            name: tuple(map(sum, zip(*(counts[name] for counts in players if name in counts))))
            for name in names
        }

    @staticmethod
    def lowest_health(player: PlayerGameStats) -> str:
        health = [
            stat["lowest_health"] for stat in player["blueprints"].values()
            if stat["built"] and stat.get("lowest_health") is not None
        ]
        return f"{min(health):,.0f}" if health else ""

    def fill_row(
        self,
        row: int,
        name: QTableWidgetItem,
        units: list[str],
        counts: dict[str, tuple[int, ...]],
    ) -> None:
        self.setItem(row, 0, name)
        for column, unit in enumerate(units, start=2):
            values = counts.get(unit, ())
            self.set_cell(row, column, " / ".join(map(str, values)) if any(values) else "")

    def set_cell(self, row: int, column: int, text: str) -> None:
        item = QTableWidgetItem(text)
        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setItem(row, column, item)


class UnitsView(QTabWidget):
    def __init__(self) -> None:
        super().__init__()
        self.categories = CategoryCharts()
        self.addTab(self.categories, "By category")

        key_units = QWidget()
        layout = QVBoxLayout(key_units)
        layout.setContentsMargins(0, 6, 0, 0)
        note = QLabel(
            "Built / lost / killed. "
            "Only ACUs, T3 fighters and most experimentals are recorded.",
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.key_units = KeyUnitsTable()
        layout.addWidget(self.key_units)
        self.addTab(key_units, "Key units")

    def set_stats(self, replay: ReplayParser, stats: list[PlayerGameStats]) -> None:
        teams = stats_by_team(replay, stats)
        self.categories.set_stats(replay, teams)
        self.key_units.set_stats(replay, teams)
