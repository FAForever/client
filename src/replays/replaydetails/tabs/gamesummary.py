from collections.abc import Callable
from collections.abc import Iterable
from typing import NamedTuple

from PyQt6.QtCore import Qt
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtGui import QResizeEvent
from PyQt6.QtWidgets import QAbstractItemView
from PyQt6.QtWidgets import QButtonGroup
from PyQt6.QtWidgets import QHBoxLayout
from PyQt6.QtWidgets import QHeaderView
from PyQt6.QtWidgets import QRadioButton
from PyQt6.QtWidgets import QSplitter
from PyQt6.QtWidgets import QTableWidget
from PyQt6.QtWidgets import QTableWidgetItem
from PyQt6.QtWidgets import QToolTip
from PyQt6.QtWidgets import QVBoxLayout
from PyQt6.QtWidgets import QWidget
lazy import pyqtgraph as pg
lazy from pyqtgraph.GraphicsScene.mouseEvents import HoverEvent

from src.qt.graphics.plotstyle import PlotColors
from src.qt.graphics.plotstyle import apply_colors
from src.replays.replaydetails.helpers import seconds_to_human
from src.replays.replaydetails.playerfilter import color_icon
from src.replays.replaydetails.replayreader import ReplayParser
from src.replays.replaydetails.tabs.gamestats_types import PlayerGameStats
from src.replays.replaydetails.utils import army_color


class Totals(NamedTuple):
    score: float
    mass_in: float
    mass_reclaimed: float
    mass_out: float
    mass_wasted: float
    energy_in: float
    energy_reclaimed: float
    energy_out: float
    energy_wasted: float
    built: float
    lost: float
    killed: float
    mass_killed: float
    mass_lost: float
    out_at: int | None = None


def player_totals(stats: PlayerGameStats, end: int) -> Totals:
    general, resources = stats["general"], stats["resources"]
    last = general["lastupdatetick"]
    return Totals(
        score=general["score"],
        mass_in=resources["massin"]["total"],
        mass_reclaimed=resources["massin"]["reclaimed"],
        mass_out=resources["massout"]["total"],
        mass_wasted=resources["massout"]["excess"],
        energy_in=resources["energyin"]["total"],
        energy_reclaimed=resources["energyin"]["reclaimed"],
        energy_out=resources["energyout"]["total"],
        energy_wasted=resources["energyout"]["excess"],
        built=general["built"]["count"],
        lost=general["lost"]["count"],
        killed=general["kills"]["count"],
        mass_killed=general["kills"]["mass"],
        mass_lost=general["lost"]["mass"],
        out_at=last if last < end else None,
    )


def team_totals(players: list[Totals]) -> Totals:
    return Totals(*(sum(values) for values in list(zip(*players))[:-1]))


def share(part: float, whole: float) -> float | None:
    return part / whole if whole else None


def short(value: float) -> str:
    size = abs(value)
    if size < 1_000:
        return f"{value:.0f}"
    if size < 10_000:
        return f"{value / 1_000:.1f}k"
    if size < 1_000_000:
        return f"{value / 1_000:.0f}k"
    return f"{value / 1_000_000:.1f}M"


def percent(value: float) -> str:
    return f"{value:.1%}" if value < 0.1 else f"{value:.0%}"


class Column(NamedTuple):
    title: str
    tooltip: str
    value: Callable[[Totals], float | None]
    text: Callable[[float], str]
    detail: Callable[[Totals], str]
    stacked: bool = True


TRADE = Column(
    "Trade", "Mass killed / mass lost",
    lambda t: share(t.mass_killed, t.mass_lost), lambda value: f"{value:.2f}",
    lambda t: f"{t.mass_killed:,.0f} mass killed, {t.mass_lost:,.0f} mass lost",
    stacked=False,
)
OUT_AT = Column(
    "Out at", "When defeated or left, up to a minute late",
    lambda t: t.out_at, lambda tick: seconds_to_human(int(tick) // 10),
    lambda t: "" if t.out_at is None else f"tick {t.out_at}",
    stacked=False,
)

COLUMNS = (
    Column(
        "Score", "",
        lambda t: t.score, short, lambda t: f"{t.score:,.0f}",
    ),
    Column(
        "Mass collected", "Produced and reclaimed",
        lambda t: t.mass_in, short, lambda t: f"{t.mass_in:,.0f} mass",
    ),
    Column(
        "Mass reclaim", "Share of collected mass",
        lambda t: share(t.mass_reclaimed, t.mass_in), percent,
        lambda t: f"{t.mass_reclaimed:,.0f} of {t.mass_in:,.0f} mass reclaimed",
        stacked=False,
    ),
    Column(
        "Mass spent", "",
        lambda t: t.mass_out, short, lambda t: f"{t.mass_out:,.0f} mass",
    ),
    Column(
        "Mass wasted", "Share of collected mass",
        lambda t: share(t.mass_wasted, t.mass_in), percent,
        lambda t: f"{t.mass_wasted:,.0f} of {t.mass_in:,.0f} mass wasted",
        stacked=False,
    ),
    Column(
        "Energy collected", "Produced and reclaimed",
        lambda t: t.energy_in, short, lambda t: f"{t.energy_in:,.0f} energy",
    ),
    Column(
        "Energy reclaim", "Share of collected energy",
        lambda t: share(t.energy_reclaimed, t.energy_in), percent,
        lambda t: f"{t.energy_reclaimed:,.0f} of {t.energy_in:,.0f} energy reclaimed",
        stacked=False,
    ),
    Column(
        "Energy spent", "",
        lambda t: t.energy_out, short, lambda t: f"{t.energy_out:,.0f} energy",
    ),
    Column(
        "Energy wasted", "Share of collected energy",
        lambda t: share(t.energy_wasted, t.energy_in), percent,
        lambda t: f"{t.energy_wasted:,.0f} of {t.energy_in:,.0f} energy wasted",
        stacked=False,
    ),
    Column(
        "Built", "Including structures",
        lambda t: t.built, short, lambda t: f"{t.built:,.0f} built",
    ),
    Column(
        "Lost", "Including structures",
        lambda t: t.lost, short, lambda t: f"{t.lost:,.0f} lost",
    ),
    Column(
        "Killed", "Including structures",
        lambda t: t.killed, short, lambda t: f"{t.killed:,.0f} killed",
    ),
    TRADE,
    OUT_AT,
)
CHARTED = tuple(column for column in COLUMNS if column is not OUT_AT)


type Teams[T] = list[tuple[str, list[tuple[int, T]]]]


def stats_by_team(replay: ReplayParser, stats: list[PlayerGameStats]) -> Teams[PlayerGameStats]:
    armies = {str(data["PlayerName"]): army for army, data in replay.army.items()}
    by_army = {armies[player["name"]]: player for player in stats if player["name"] in armies}
    teams = [
        [(army, by_army[army]) for army in team if army in by_army]
        for team in replay.teams.values()
    ]
    if any(len(team) > 1 for team in teams):
        return [(f"Team {index + 1}", team) for index, team in enumerate(filter(None, teams))]
    return [("", [player for team in teams for player in team])]


def highlight_row(table: QTableWidget, row: int) -> None:
    color = QColor(PlotColors.from_theme().axis)
    for column in range(table.columnCount()):
        if (item := table.item(row, column)) is not None:
            font = item.font()
            font.setBold(True)
            item.setFont(font)
            item.setBackground(color)


class SummaryTable(QTableWidget):
    column_clicked = pyqtSignal(int)

    def __init__(self) -> None:
        super().__init__()
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.verticalHeader().hide()
        self.setColumnCount(len(COLUMNS) + 1)
        for index, (title, tooltip) in enumerate(
            [("Player", ""), *((column.title, column.tooltip) for column in COLUMNS)],
        ):
            item = QTableWidgetItem(title.replace(" ", "\n"))
            item.setToolTip(tooltip)
            self.setHorizontalHeaderItem(index, item)
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSortIndicatorShown(True)
        header.setSortIndicator(-1, Qt.SortOrder.DescendingOrder)
        header.sectionClicked.connect(self.on_header_clicked)

        self.replay = ReplayParser()
        self.teams: Teams[Totals] = []
        self.sort_column: int | None = None
        self.descending = True

    def set_stats(self, replay: ReplayParser, stats: list[PlayerGameStats]) -> None:
        self.replay = replay
        end = max((player["general"]["lastupdatetick"] for player in stats), default=0)
        self.teams = [
            (team, [(army, player_totals(player, end)) for army, player in players])
            for team, players in stats_by_team(replay, stats)
        ]
        self.sort_column = None
        self.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.DescendingOrder)
        self.refill()

    def on_header_clicked(self, section: int) -> None:
        if section == self.sort_column:
            self.descending = not self.descending
        else:
            self.sort_column, self.descending = section, section != 0
        order = Qt.SortOrder.DescendingOrder if self.descending else Qt.SortOrder.AscendingOrder
        self.horizontalHeader().setSortIndicator(section, order)
        self.refill()
        self.column_clicked.emit(section)

    def sorted_players(self, team: list[tuple[int, Totals]]) -> list[tuple[int, Totals]]:
        if self.sort_column is None:
            return team
        if self.sort_column == 0:
            def name(player: tuple[int, Totals]) -> str:
                return str(self.replay.army[player[0]]["PlayerName"]).lower()
            return sorted(team, key=name, reverse=self.descending)
        column = COLUMNS[self.sort_column - 1]
        present = [player for player in team if column.value(player[1]) is not None]
        missing = [player for player in team if column.value(player[1]) is None]
        present.sort(key=lambda player: column.value(player[1]) or 0, reverse=self.descending)
        return present + missing

    def groups(self) -> Teams[Totals]:
        return [(team, self.sorted_players(players)) for team, players in self.teams]

    def refill(self) -> None:
        groups = self.groups()
        self.clearContents()
        self.setRowCount(sum(len(players) + bool(team) for team, players in groups))
        row = 0
        for team, players in groups:
            for army, totals in players:
                name = QTableWidgetItem(str(self.replay.army[army]["PlayerName"]))
                name.setIcon(color_icon(self.replay, army))
                self.fill_row(row, name, totals)
                row += 1
            if team:
                label = QTableWidgetItem(team)
                self.fill_row(row, label, team_totals([totals for _, totals in players]))
                highlight_row(self, row)
                row += 1

    def fill_row(self, row: int, name: QTableWidgetItem, totals: Totals) -> None:
        self.setItem(row, 0, name)
        for index, column in enumerate(COLUMNS, start=1):
            value = column.value(totals)
            item = QTableWidgetItem("" if value is None else column.text(value))
            item.setToolTip(column.detail(totals))
            item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.setItem(row, index, item)


class Bar(NamedTuple):
    value: float
    color: str
    tooltip: str


type Rows = list[tuple[str, list[Bar]]]

BAR_HEIGHT = 0.7


class BarChart:
    def __init__(self) -> None:
        self.text: Callable[[float], str] = short
        axis = pg.AxisItem("bottom")
        axis.enableAutoSIPrefix(False)
        axis.tickStrings = self.tick_strings
        self.plot = pg.PlotWidget(axisItems={"bottom": axis})
        self.plot.setMenuEnabled(False)
        self.plot.setMouseEnabled(x=True, y=False)
        self.plot.hideButtons()
        self.plot.getPlotItem().invertY(True)
        self.colors = PlotColors.from_theme()

    def tick_strings(self, values: list[float], scale: float, spacing: float) -> list[str]:
        if len({self.text(index * spacing + min(values, default=0)) for index in range(5)}) == 5:
            return [self.text(value) for value in values]
        # too close to each other for the short form
        if self.text is percent:
            return [f"{value * 100:.4g}%" for value in values]
        return [f"{value:,.10g}" for value in values]

    def show_bars(
        self,
        title: str,
        rows: Rows,
        text: Callable[[float], str],
        reference: float | None = None,
        longest: float = 0,
    ) -> None:
        plot = self.plot
        plot.clear()
        self.text = text
        starts, positions, widths, brushes, tooltips = [], [], [], [], []
        for y, (_, bars) in enumerate(rows):
            end = 0.0
            for bar in bars:
                starts.append(end)
                positions.append(y)
                widths.append(bar.value)
                brushes.append(pg.mkBrush(bar.color))
                tooltips.append(bar.tooltip)
                end += bar.value
            if bars:
                label = pg.TextItem(f" {text(end)}", color=self.colors.text, anchor=(0, 0.5))
                label.setPos(end, y)
                plot.addItem(label)
            longest = max(longest, end)
        if widths:
            item = pg.BarGraphItem(
                x0=starts, y=positions, width=widths, height=BAR_HEIGHT, brushes=brushes,
                pen=pg.mkPen(self.colors.background),
            )
            places = list(zip(starts, positions, widths, tooltips))
            item.hoverEvent = lambda event: self.on_hover(event, item, places)
            plot.addItem(item)
        if reference is not None:
            line = pg.InfiniteLine(
                reference, angle=90, pen=pg.mkPen(self.colors.text, style=Qt.PenStyle.DashLine),
            )
            plot.addItem(line)
            longest = max(longest, reference)
        plot.getAxis("left").setTicks([[(y, label) for y, (label, _) in enumerate(rows) if label]])
        width = (longest or 1) * 1.2
        plot.setLimits(xMin=0, xMax=width, minXRange=width / 1000)
        plot.setXRange(0, width, padding=0)
        plot.setYRange(-0.6, len(rows) - 0.4, padding=0)
        plot.setTitle(title)
        apply_colors(plot)

    def on_hover(
        self,
        event: HoverEvent,
        item: pg.BarGraphItem,
        places: list[tuple[float, int, float, str]],
    ) -> None:
        text = ""
        if not event.isExit():
            x, y = event.pos()
            for start, position, width, tooltip in places:
                if start <= x <= start + width and abs(y - position) <= BAR_HEIGHT / 2:
                    text = tooltip
        # Qt replaces the shown tooltip with the item's own after a moment
        item.setToolTip(text)
        if text:
            QToolTip.showText(event.screenPos().toPoint(), text, self.plot)
        else:
            QToolTip.hideText()


class RadioPanel(QWidget):
    def __init__(self, titles: Iterable[str]) -> None:
        super().__init__()
        self.setObjectName("overview_widget")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        layout = QVBoxLayout(self)
        self.buttons = QButtonGroup(self)
        for index, title in enumerate(titles):
            button = QRadioButton(title)
            button.setChecked(index == 0)
            self.buttons.addButton(button, index)
            layout.addWidget(button)
        layout.addStretch()


class SummaryView(QSplitter):
    def __init__(self) -> None:
        super().__init__(Qt.Orientation.Vertical)
        self.table = SummaryTable()
        self.table.column_clicked.connect(self.on_column_clicked)
        self.addWidget(self.table)

        self.players_chart = BarChart()
        self.teams_chart = BarChart()
        charts = QWidget()
        layout = QHBoxLayout(charts)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.players_chart.plot, 3)
        layout.addWidget(self.teams_chart.plot, 2)
        panel = RadioPanel(column.title for column in CHARTED)
        self.buttons = panel.buttons
        for button, column in zip(self.buttons.buttons(), CHARTED):
            button.setToolTip(column.tooltip)
        self.buttons.buttonClicked.connect(self.update_charts)
        layout.addWidget(panel)
        self.addWidget(charts)
        self.table_fitted = True

    def set_stats(self, replay: ReplayParser, stats: list[PlayerGameStats]) -> None:
        self.table.set_stats(replay, stats)
        self.update_charts()
        self.table_fitted = False
        self.fit_table()

    def resizeEvent(self, event: QResizeEvent | None) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self.fit_table()

    def fit_table(self) -> None:
        if self.table_fitted or self.height() <= 0 or not self.isVisible():
            return
        self.table_fitted = True
        table = self.table
        rows = sum(table.rowHeight(row) for row in range(table.rowCount()))
        wanted = rows + table.horizontalHeader().height() + 2 * table.frameWidth() + 4
        size = min(wanted, self.height() // 2)
        self.setSizes([size, self.height() - size])

    def on_column_clicked(self, section: int) -> None:
        if section > 0 and COLUMNS[section - 1] in CHARTED:
            self.buttons.button(CHARTED.index(COLUMNS[section - 1])).setChecked(True)
        self.update_charts()

    def update_charts(self) -> None:
        column, replay = CHARTED[self.buttons.checkedId()], self.table.replay
        groups = self.table.groups()

        def bars(name: str, color: str, totals: Totals) -> list[Bar]:
            value = column.value(totals)
            tooltip = f"{name}: {column.detail(totals)}"
            return [] if value is None else [Bar(value, color, tooltip)]

        def player_bars(army: int, totals: Totals) -> list[Bar]:
            data = replay.army[army]
            return bars(str(data["PlayerName"]), army_color(data), totals)

        rows: Rows = []
        for team, players in groups:
            if rows:
                rows.append(("", []))
            rows.extend(
                (str(replay.army[army]["PlayerName"]), player_bars(army, totals))
                for army, totals in players
            )
        reference = 1.0 if column is TRADE else None
        longest = 0.05 if column.text is percent else 0
        self.players_chart.show_bars(
            f"{column.title} by player", rows, column.text, reference, longest,
        )

        self.teams_chart.plot.setVisible(len(groups) > 1)
        team_rows: Rows = []
        for team, players in groups:
            if column.stacked:
                shares = [bar for army, totals in players for bar in player_bars(army, totals)]
            else:
                totals = team_totals([totals for _, totals in players])
                shares = bars(team, PlotColors.from_theme().palette[0], totals)
            team_rows.append((team, shares))
        title = "players' shares" if column.stacked else "team value"
        self.teams_chart.show_bars(
            f"{column.title} by team, {title}", team_rows, column.text, reference, longest,
        )
