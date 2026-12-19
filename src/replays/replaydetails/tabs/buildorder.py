import json
import os
from collections.abc import Callable
from collections.abc import Sequence

from PyQt6.QtGui import QColor
from PyQt6.QtGui import QIcon
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QAbstractItemView
from PyQt6.QtWidgets import QHeaderView
from PyQt6.QtWidgets import QLabel
from PyQt6.QtWidgets import QTableWidget
from PyQt6.QtWidgets import QTableWidgetItem
from PyQt6.QtWidgets import QVBoxLayout
from PyQt6.QtWidgets import QWidget
lazy import pyqtgraph as pg

from src import util
from src.qt.graphics.plotstyle import apply_colors
from src.replays.replaydetails.helpers import seconds_to_human
from src.replays.replaydetails.replayformat import EUnitCommandType
from src.replays.replaydetails.replayreader import ReplayParser
from src.replays.replaydetails.types import _ConvertedCommands
from src.replays.replaydetails.utils import PLAYER_COLORS

BUILD = EUnitCommandType.BuildMobile.value
UPGRADE = EUnitCommandType.Upgrade.value

MILESTONES: dict[str, tuple[int, Callable[[str], bool]]] = {
    "Land factory": (BUILD, lambda name: name == "T1 Land Factory"),
    "Air factory": (BUILD, lambda name: name == "T1 Air Factory"),
    "Naval factory": (BUILD, lambda name: name == "T1 Naval Factory"),
    "T2 HQ": (UPGRADE, lambda name: name.startswith("T2 ") and name.endswith("Factory HQ")),
    "T3 HQ": (UPGRADE, lambda name: name.startswith("T3 ") and name.endswith("Factory HQ")),
    "T2 mex": (UPGRADE, lambda name: name == "T2 Mass Extractor"),
    "T3 mex": (UPGRADE, lambda name: name == "T3 Mass Extractor"),
    "Experimental": (BUILD, lambda name: name.startswith("EX ")),
}


def unit_type(names: dict[str, str], blueprint: str) -> str:
    return names.get(blueprint, "").split(":")[0]


def first_orders(
    commands: Sequence[_ConvertedCommands],
    names: dict[str, str],
) -> dict[str, _ConvertedCommands]:
    found: dict[str, _ConvertedCommands] = {}
    for command in commands:
        for milestone, (cmd_type, matches) in MILESTONES.items():
            if (
                milestone not in found
                and command["cmd_type"] == cmd_type
                and matches(unit_type(names, command["blueprint"]))
            ):
                found[milestone] = command
    return found


def mex_spot_ticks(
    commands: Sequence[_ConvertedCommands],
    points: Sequence[tuple[int, float, float, int, int]],
    army: int,
    names: dict[str, str],
) -> list[int] | None:
    builds = [command for command in commands if command["cmd_type"] == BUILD]
    positions = [(x, y) for _, x, y, cmd, source in points if cmd == BUILD and source == army]
    if len(builds) != len(positions):
        return None

    spots: set[tuple[float, float]] = set()
    ticks = []
    for command, spot in zip(builds, positions):
        if unit_type(names, command["blueprint"]).endswith("Mass Extractor") and spot not in spots:
            spots.add(spot)
            ticks.append(command["tick"])
    return ticks


class BuildOrderTab(QWidget):
    def __init__(self) -> None:
        super().__init__()
        db_path = os.path.join(util.COMMON_DIR, "unitdb", "unitdb.json")
        with open(db_path) as file:
            self.unit_names: dict[str, str] = json.loads(file.read())

        layout = QVBoxLayout(self)
        layout.addWidget(
            QLabel(
                "Times show when each order was given, not when it finished. "
                "Cancelled orders count too. The earliest time in each column is bold.",
            ),
        )

        self.table = QTableWidget(0, len(MILESTONES) + 1)
        self.table.setHorizontalHeaderLabels(["Player", *MILESTONES])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table, 1)

        self.mex_plot = pg.PlotWidget(title="Mass extractor spots ordered")
        self.mex_plot.setLabel("left", "Spots")
        self.mex_plot.setLabel("bottom", "Minutes")
        self.mex_plot.addLegend(offset=(-10, -10))
        apply_colors(self.mex_plot)
        layout.addWidget(self.mex_plot, 2)

    def initialize(self, replay: ReplayParser) -> None:
        teams = replay.teams.values()
        armies = [army for team in teams for army in team if army in replay.commands]
        self.fill_table(replay, armies)
        self.plot_mex_spots(replay, armies)

    def fill_table(self, replay: ReplayParser, armies: list[int]) -> None:
        self.table.setRowCount(len(armies))
        cells: dict[str, list[tuple[int, QTableWidgetItem]]] = {name: [] for name in MILESTONES}
        for row, army in enumerate(armies):
            player = QTableWidgetItem(str(replay.army[army]["PlayerName"]))
            player.setIcon(self.color_icon(replay, army))
            self.table.setItem(row, 0, player)

            orders = first_orders(replay.commands[army], self.unit_names)
            for column, milestone in enumerate(MILESTONES, start=1):
                if (command := orders.get(milestone)) is None:
                    self.table.setItem(row, column, QTableWidgetItem("–"))
                    continue
                item = QTableWidgetItem(seconds_to_human(command["tick"] // 10))
                item.setToolTip(self.unit_names[command["blueprint"]])
                self.table.setItem(row, column, item)
                cells[milestone].append((command["tick"], item))

        for column_cells in cells.values():
            if column_cells:
                _, earliest = min(column_cells, key=lambda cell: cell[0])
                font = earliest.font()
                font.setBold(True)
                earliest.setFont(font)

    def plot_mex_spots(self, replay: ReplayParser, armies: list[int]) -> None:
        self.mex_plot.clear()
        end = replay.ticks / 600
        for army in armies:
            ticks = mex_spot_ticks(replay.commands[army], replay.pts, army, self.unit_names)
            if ticks is None:
                continue
            xs, ys = [0.0], [0]
            for count, tick in enumerate(ticks, start=1):
                xs += [tick / 600, tick / 600]
                ys += [count - 1, count]
            xs.append(end)
            ys.append(len(ticks))
            self.mex_plot.plot(
                xs, ys,
                pen=pg.mkPen(self.color(replay, army), width=2),
                name=str(replay.army[army]["PlayerName"]),
            )
        apply_colors(self.mex_plot)

    @staticmethod
    def color(replay: ReplayParser, army: int) -> str:
        return PLAYER_COLORS[int(replay.army[army]["PlayerColor"]) - 1]

    def color_icon(self, replay: ReplayParser, army: int) -> QIcon:
        pixmap = QPixmap(10, 10)
        pixmap.fill(QColor(self.color(replay, army)))
        return QIcon(pixmap)
