from collections import Counter
from typing import NamedTuple

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QAbstractItemView
from PyQt6.QtWidgets import QAbstractScrollArea
from PyQt6.QtWidgets import QHBoxLayout
from PyQt6.QtWidgets import QLabel
from PyQt6.QtWidgets import QStackedWidget
from PyQt6.QtWidgets import QTableWidget
from PyQt6.QtWidgets import QTableWidgetItem
from PyQt6.QtWidgets import QVBoxLayout
from PyQt6.QtWidgets import QWidget
lazy import pyqtgraph as pg

from src.qt.graphics.plotstyle import apply_colors
from src.replays.replaydetails.helpers import seconds_to_human
from src.replays.replaydetails.playerfilter import color_icon
from src.replays.replaydetails.playerfilter import player_color
from src.replays.replaydetails.replayreader import ReplayParser

KINDS = {
    "energy": ("t1", "▲", "energy"),
    "mass": ("s", "■", "mass"),
    "both": ("d", "◆", "mass and energy"),
    "units": ("o", "●", "units"),
}


class Gift(NamedTuple):
    tick: int
    giver: int
    receiver: int
    kind: str
    description: str


def replay_gifts(replay: ReplayParser) -> list[Gift]:
    gifts = []
    for gift in replay.resource_gifts:
        shares = [
            f"{share:.0%} of stored {resource}"
            for resource, share in (("mass", gift["mass"]), ("energy", gift["energy"]))
            if share > 0
        ]
        kind = "both" if len(shares) == 2 else "mass" if gift["mass"] > 0 else "energy"
        gifts.append(Gift(gift["tick"], gift["army"], gift["to"], kind, " and ".join(shares)))
    for gift in replay.unit_gifts:
        units = f"{gift['units']} unit{'s' if gift['units'] != 1 else ''}"
        gifts.append(Gift(gift["tick"], gift["army"], gift["to"], "units", units))
    return sorted(gifts)


class SharingTab(QWidget):
    def __init__(self) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        note = QLabel(
            "Resources are given as shares of what the giver had stored at that moment, "
            "the amounts aren't recorded. Units are counted as they were offered.",
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addWidget(
            QLabel(
                "   ".join(f"{mark} {name}" for _, mark, name in KINDS.values())
                + "      Rows give to columns, the timeline's marks have the receiver's colour.",
            ),
        )

        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)
        self.empty = QLabel("No resources or units were given in this game.")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stack.addWidget(self.empty)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        self.tables = QWidget()
        self.tables_layout = QHBoxLayout(self.tables)
        self.tables_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.addWidget(self.tables)

        self.plot = pg.PlotWidget()
        self.plot.setMouseEnabled(x=True, y=False)
        self.plot.invertY(True)
        self.plot.setLabel("bottom", "Minutes")
        self.plot.setLabel("left", "Given by")
        self.gift_marks = pg.ScatterPlotItem(size=11, hoverable=True, tip=lambda x, y, data: data)
        self.plot.addItem(self.gift_marks)
        apply_colors(self.plot)
        content_layout.addWidget(self.plot, 1)
        self.stack.addWidget(content)

    def initialize(self, replay: ReplayParser) -> None:
        gifts = replay_gifts(replay)
        teams = [
            [army for army in team if army in replay.army] for team in replay.teams.values()
        ]
        teams = [team for team in teams if len(team) > 1]
        if not gifts or not teams:
            self.stack.setCurrentWidget(self.empty)
            return
        self.stack.setCurrentIndex(1)

        while (item := self.tables_layout.takeAt(0)) is not None:
            if (widget := item.widget()) is not None:
                widget.hide()
                widget.deleteLater()
        for number, team in enumerate(teams, start=1):
            self.tables_layout.addWidget(self.team_table(replay, number, team, gifts))
        self.tables_layout.addStretch()
        self.plot_timeline(replay, [army for team in teams for army in team], gifts)

    def team_table(
        self,
        replay: ReplayParser,
        number: int,
        team: list[int],
        gifts: list[Gift],
    ) -> QWidget:
        box = QWidget()
        box_layout = QVBoxLayout(box)
        box_layout.setContentsMargins(0, 0, 0, 0)
        box_layout.addWidget(QLabel(f"Team {number}"))

        table = QTableWidget(len(team), len(team))
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        for index, army in enumerate(team):
            for header, setter in (
                (QTableWidgetItem(), table.setVerticalHeaderItem),
                (QTableWidgetItem(), table.setHorizontalHeaderItem),
            ):
                header.setText(str(replay.army[army]["PlayerName"]))
                header.setIcon(color_icon(replay, army))
                setter(index, header)

        for row, giver in enumerate(team):
            for column, receiver in enumerate(team):
                given = [gift for gift in gifts if (gift.giver, gift.receiver) == (giver, receiver)]
                kinds = Counter(gift.kind for gift in given)
                marks = " ".join(f"{KINDS[kind][1]}{kinds[kind]}" for kind in KINDS if kinds[kind])
                item = QTableWidgetItem("–" if giver == receiver else marks)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if given:
                    item.setToolTip(
                        "\n".join(
                            f"{seconds_to_human(gift.tick // 10)}  {gift.description}"
                            for gift in given
                        ),
                    )
                table.setItem(row, column, item)

        table.resizeColumnsToContents()
        table.setSizeAdjustPolicy(QAbstractScrollArea.SizeAdjustPolicy.AdjustToContents)
        box_layout.addWidget(table)
        return box

    def plot_timeline(self, replay: ReplayParser, armies: list[int], gifts: list[Gift]) -> None:
        row_of = {army: row for row, army in enumerate(armies)}
        spots = []
        for gift in gifts:
            if gift.giver not in row_of or gift.receiver not in replay.army:
                continue
            giver = replay.army[gift.giver]["PlayerName"]
            receiver = replay.army[gift.receiver]["PlayerName"]
            spots.append({
                "pos": (gift.tick / 600, row_of[gift.giver]),
                "symbol": KINDS[gift.kind][0],
                "brush": pg.mkBrush(player_color(replay, gift.receiver)),
                "pen": pg.mkPen("w"),
                "data": (
                    f"{seconds_to_human(gift.tick // 10)} {giver} to {receiver}: {gift.description}"
                ),
            })
        self.gift_marks.setData(spots=spots)

        ticks = [(row, str(replay.army[army]["PlayerName"])) for row, army in enumerate(armies)]
        self.plot.getAxis("left").setTicks([ticks])
        end = replay.ticks / 600
        self.plot.setLimits(xMin=0, xMax=end)
        self.plot.getPlotItem().setXRange(0, end, padding=0.01)
        self.plot.getPlotItem().setYRange(-0.5, len(armies) - 0.5, padding=0)
