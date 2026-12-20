import json
import os
from collections.abc import Callable
from collections.abc import Sequence

from PyQt6.QtCore import QSize
from PyQt6.QtCore import Qt
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtGui import QIcon
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QAbstractButton
from PyQt6.QtWidgets import QAbstractItemView
from PyQt6.QtWidgets import QButtonGroup
from PyQt6.QtWidgets import QCheckBox
from PyQt6.QtWidgets import QComboBox
from PyQt6.QtWidgets import QGraphicsSceneWheelEvent
from PyQt6.QtWidgets import QHBoxLayout
from PyQt6.QtWidgets import QHeaderView
from PyQt6.QtWidgets import QLabel
from PyQt6.QtWidgets import QScrollArea
from PyQt6.QtWidgets import QSpinBox
from PyQt6.QtWidgets import QTableWidget
from PyQt6.QtWidgets import QTableWidgetItem
from PyQt6.QtWidgets import QTabWidget
from PyQt6.QtWidgets import QVBoxLayout
from PyQt6.QtWidgets import QWidget
lazy import pyqtgraph as pg

from src import util
from src.qt.graphics.plotstyle import PlotColors
from src.qt.graphics.plotstyle import apply_colors
from src.qt.utils import block_signals
from src.replays.replaydetails.helpers import seconds_to_human
from src.replays.replaydetails.pixmaps import units_pixmaps
from src.replays.replaydetails.replayformat import EUnitCommandType
from src.replays.replaydetails.replayreader import ReplayParser
from src.replays.replaydetails.types import _ConvertedCommands
from src.replays.replaydetails.utils import PLAYER_COLORS

BUILD = EUnitCommandType.BuildMobile.value
FACTORY_BUILD = EUnitCommandType.BuildFactory.value
UPGRADE = EUnitCommandType.Upgrade.value

type SpotOrder = tuple[_ConvertedCommands, tuple[float, float]]

ORDER_KINDS = {FACTORY_BUILD: "Factory units", BUILD: "Engineer builds", UPGRADE: "Upgrades"}
TECH_PALETTE_INDEX = {"T1": 0, "T2": 2, "T3": 3, "EX": 1}
SEGMENT_GAP = 600
ROW_HEIGHT = 22
OPENING_MERGE_GAP = 300
FILTER_MIN_WIDTH = 220

CATEGORIES = (
    "Engineers", "Economy", "Land", "Air", "Naval", "Experimental", "Defence & artillery", "Other",
)
DOMAIN_CATEGORIES = {"l": "Land", "a": "Air", "s": "Naval"}
ECONOMY_TYPES = ("Mass ", "Energy Storage", "Power Generator", "Hydrocarbon")
DEFENCE_TYPES = (
    "Defense", "Anti-Air", "Artillery Installation", "Shield Generator", "Missile", "Torpedo",
    "Wall",
)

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
                and command["count"] > 0
                and matches(unit_type(names, command["blueprint"]))
            ):
                found[milestone] = command
    return found


def engineer_orders(
    commands: Sequence[_ConvertedCommands],
    points: Sequence[tuple[int, float, float, int, int]],
    army: int,
) -> list[SpotOrder] | None:
    builds = [command for command in commands if command["cmd_type"] == BUILD]
    positions = [(x, y) for _, x, y, cmd, source in points if cmd == BUILD and source == army]
    if len(builds) != len(positions):
        return None

    orders = {}
    for command, spot in zip(builds, positions):
        if command["count"] > 0:
            orders.setdefault((command["blueprint"], spot), (command, spot))
    return list(orders.values())


def mex_spot_ticks(
    orders: list[SpotOrder],
    names: dict[str, str],
) -> list[int]:
    spots: set[tuple[float, float]] = set()
    ticks = []
    for command, spot in orders:
        if unit_type(names, command["blueprint"]).endswith("Mass Extractor") and spot not in spots:
            spots.add(spot)
            ticks.append(command["tick"])
    return ticks


def player_color(replay: ReplayParser, army: int) -> str:
    return PLAYER_COLORS[int(replay.army[army]["PlayerColor"]) - 1]


def color_icon(replay: ReplayParser, army: int) -> QIcon:
    pixmap = QPixmap(10, 10)
    pixmap.fill(QColor(player_color(replay, army)))
    return QIcon(pixmap)


def unit_label(names: dict[str, str], blueprint: str) -> str:
    base, _, preset = blueprint.partition("_")
    if (name := names.get(blueprint)) is None and base in names:
        name = f"{names[base]} ({preset.upper()})"
    return name.replace("EX Experimental ", "EX ", 1) if name else blueprint


def zoom_with_ctrl_wheel(plot: pg.PlotWidget) -> None:
    view_box = plot.getViewBox()
    zoom = view_box.wheelEvent

    def wheel_event(event: QGraphicsSceneWheelEvent, axis: int | None = None) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            zoom(event, axis)
        else:
            event.ignore()

    view_box.wheelEvent = wheel_event


def unit_icon(blueprint: str) -> QIcon | None:
    icons = units_pixmaps()
    pixmap = icons.get(blueprint, icons.get(blueprint.partition("_")[0]))
    return None if pixmap is None else QIcon(pixmap)


def unit_category(label: str, blueprint: str) -> str:
    # the third letter of a blueprint id is its domain, e.g. uaa0303 is an air unit
    domain = blueprint[2:3]
    if label.startswith("EX "):
        return "Experimental"
    if "Engineer" in label or "Command Unit" in label:
        return "Engineers"
    if domain == "b":
        if any(unit_type in label for unit_type in ECONOMY_TYPES):
            return "Economy"
        if any(unit_type in label for unit_type in DEFENCE_TYPES):
            return "Defence & artillery"
        return "Other"
    return DOMAIN_CATEGORIES.get(domain, "Other")


def category_colors() -> dict[str, QColor]:
    colors = PlotColors.from_theme()
    palette = [QColor(color) for color in colors.palette]
    text = QColor(colors.text)
    picked = dict(zip(CATEGORIES[1:-1], (3, 2, 5, 0, 1, 4)))
    return {
        "Engineers": text,
        **{category: palette[index % len(palette)] for category, index in picked.items()},
        "Other": text.darker(200),
    }


def opening_steps(
    orders: list[tuple[str, _ConvertedCommands]],
    names: dict[str, str],
    until: int,
) -> list[tuple[int, str, int]]:
    # orders of the same unit close in time collapse into one step: (tick, blueprint, count)
    steps: list[tuple[int, str, int]] = []
    open_steps: dict[str, tuple[int, int]] = {}
    for _, command in sorted(orders, key=lambda order: order[1]["tick"]):
        tick, blueprint = command["tick"], command["blueprint"]
        if tick > until:
            break
        label = unit_label(names, blueprint)
        if (step := open_steps.get(label)) is not None and tick - step[1] <= OPENING_MERGE_GAP:
            index = step[0]
            first_tick, first_blueprint, count = steps[index]
            steps[index] = (first_tick, first_blueprint, count + 1)
        else:
            index = len(steps)
            steps.append((tick, blueprint, 1))
        open_steps[label] = (index, tick)
    return steps


def player_orders(
    commands: Sequence[_ConvertedCommands],
    engineer_builds: list[SpotOrder] | None,
) -> list[tuple[str, _ConvertedCommands]]:
    orders = [
        (ORDER_KINDS[command["cmd_type"]], command)
        for command in commands
        if command["cmd_type"] in (FACTORY_BUILD, UPGRADE) and command["count"] > 0
    ]
    orders += [(ORDER_KINDS[BUILD], command) for command, _ in engineer_builds or ()]
    return orders


def order_segments(ticks: list[int]) -> list[list[int]]:
    segments: list[list[int]] = []
    for tick in sorted(ticks):
        if segments and tick - segments[-1][-1] <= SEGMENT_GAP:
            segments[-1].append(tick)
        else:
            segments.append([tick])
    return segments


class OrderTimeline(QWidget):
    def __init__(self, unit_names: dict[str, str]) -> None:
        super().__init__()
        self.unit_names = unit_names
        self.orders: dict[int, list[tuple[str, _ConvertedCommands]]] = {}
        self.end = 0.0

        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.player = QComboBox()
        self.player.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.player.currentIndexChanged.connect(self.redraw)
        controls.addWidget(self.player)
        self.kinds: dict[str, QCheckBox] = {}
        for kind in ORDER_KINDS.values():
            self.kinds[kind] = QCheckBox(kind)
            self.kinds[kind].setChecked(True)
            self.kinds[kind].toggled.connect(self.redraw)
            controls.addWidget(self.kinds[kind])
        controls.addStretch()
        controls.addWidget(QLabel("Ctrl+wheel to zoom, drag to pan"))
        layout.addLayout(controls)

        self.plot = pg.PlotWidget()
        self.plot.setMouseEnabled(x=True, y=False)
        zoom_with_ctrl_wheel(self.plot)
        self.plot.invertY(True)
        self.plot.showAxis("top")
        self.plot.setLabel("bottom", "Minutes")
        self.plot.setLabel("left", "Unit")
        apply_colors(self.plot)
        top_axis = self.plot.getAxis("top")
        top_axis.setPen(self.plot.getAxis("bottom").pen())
        top_axis.setTextPen(self.plot.getAxis("bottom").textPen())

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.plot)
        layout.addWidget(scroll)

    def set_orders(
        self,
        replay: ReplayParser,
        armies: list[int],
        orders: dict[int, list[tuple[str, _ConvertedCommands]]],
    ) -> None:
        self.orders = orders
        self.end = replay.ticks / 600
        with block_signals(self.player):
            selected = self.player.currentData()
            self.player.clear()
            for army in armies:
                self.player.addItem(
                    color_icon(replay, army), str(replay.army[army]["PlayerName"]), army,
                )
            self.player.setCurrentIndex(max(self.player.findData(selected), 0))
        self.redraw()

    def redraw(self) -> None:
        self.plot.clear()
        if (army := self.player.currentData()) is None:
            return
        kinds = {kind for kind, checkbox in self.kinds.items() if checkbox.isChecked()}
        rows: dict[str, list[int]] = {}
        for kind, command in self.orders[army]:
            if kind in kinds:
                rows.setdefault(unit_label(self.unit_names, command["blueprint"]), []).append(
                    command["tick"],
                )
        ordered_rows = sorted(rows.items(), key=lambda row: min(row[1]))

        palette = PlotColors.from_theme().palette
        bars: dict[str, list[float]] = {"x0": [], "width": [], "y": []}
        brushes, spots = [], []
        for y, (name, ticks) in enumerate(ordered_rows):
            color = palette[TECH_PALETTE_INDEX.get(name[:2], 4) % len(palette)]
            for segment in order_segments(ticks):
                start, end = segment[0], segment[-1]
                bars["x0"].append(start / 600)
                bars["width"].append(max((end - start) / 600, 0.2))
                bars["y"].append(y)
                brushes.append(pg.mkBrush(QColor(color).darker(150)))
                tip = (
                    f"{name}\n{len(segment)} ordered, "
                    f"{seconds_to_human(start // 10)} – {seconds_to_human(end // 10)}"
                )
                spots += [
                    {"pos": (tick / 600, y), "data": tip, "pen": pg.mkPen(color, width=2)}
                    for tick in segment
                ]
        if spots:
            self.plot.addItem(pg.BarGraphItem(**bars, height=0.6, brushes=brushes, pen=None))
            self.plot.addItem(
                pg.ScatterPlotItem(
                    spots=spots, symbol="|", size=12, hoverable=True, tip=lambda x, y, data: data,
                ),
            )

        labels = [(y, f"{name}  ×{len(ticks)}") for y, (name, ticks) in enumerate(ordered_rows)]
        self.plot.getAxis("left").setTicks([labels])
        self.plot.setLimits(xMin=0, xMax=self.end)
        self.plot.setXRange(0, self.end, padding=0.01)
        self.plot.setYRange(-0.5, max(len(ordered_rows), 1) - 0.5, padding=0)
        self.plot.setMinimumHeight(len(ordered_rows) * ROW_HEIGHT + 80)


class CategoryAreas(QWidget):
    def __init__(self, unit_names: dict[str, str]) -> None:
        super().__init__()
        self.unit_names = unit_names
        self.colors = category_colors()

        layout = QVBoxLayout(self)
        legend = QLabel(
            "   ".join(
                f'<span style="color:{self.colors[category].name()}">■</span> {category}'
                for category in CATEGORIES
            ),
        )
        layout.addWidget(legend)
        note = QLabel("Every order is counted the same")
        layout.addWidget(note)

        self.plots = QWidget()
        self.plots_layout = QVBoxLayout(self.plots)
        self.plot_by_army: dict[int, pg.PlotWidget] = {}
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.plots)
        layout.addWidget(scroll)

    def set_orders(
        self,
        replay: ReplayParser,
        armies: list[int],
        orders: dict[int, list[tuple[str, _ConvertedCommands]]],
    ) -> None:
        self.plot_by_army = {}
        while (item := self.plots_layout.takeAt(0)) is not None:
            if (widget := item.widget()) is not None:
                widget.hide()
                widget.deleteLater()

        minutes = replay.ticks // 600 + 1
        counts = {}
        for army in armies:
            counts[army] = {category: [0] * minutes for category in CATEGORIES}
            for _, command in orders[army]:
                label = unit_label(self.unit_names, command["blueprint"])
                minute = min(command["tick"] // 600, minutes - 1)
                counts[army][unit_category(label, command["blueprint"])][minute] += 1
        per_minute = (map(sum, zip(*army_counts.values())) for army_counts in counts.values())
        highest = max((total for totals in per_minute for total in totals), default=1)

        edges = list(range(minutes + 1))
        first_plot = None
        for army in armies:
            plot = pg.PlotWidget()
            zoom_with_ctrl_wheel(plot)
            plot.setLabel("left", "Orders / min")
            plot.setLabel("bottom", "Minutes")
            plot.setFixedHeight(200)
            plot.setLimits(xMin=0, xMax=minutes, yMin=0)
            if first_plot is None:
                first_plot = plot
            else:
                plot.setXLink(first_plot)
            totals = [0] * minutes
            stacked = []
            for category in CATEGORIES:
                totals = [total + count for total, count in zip(totals, counts[army][category])]
                stacked.append((category, totals))
            for category, values in reversed(stacked):
                plot.plot(
                    edges, values, stepMode="center", fillLevel=0,
                    brush=self.colors[category], pen=None,
                )
            plot.setXRange(0, minutes, padding=0)
            plot.setYRange(0, highest * 1.05, padding=0)
            plot.setTitle(
                f'<span style="color:{player_color(replay, army)}">■</span> '
                f"{replay.army[army]['PlayerName']}",
            )
            apply_colors(plot)
            self.plots_layout.addWidget(plot)
            self.plot_by_army[army] = plot
        self.plots_layout.addStretch()

    def show_players(self, armies: set[int]) -> None:
        for army, plot in self.plot_by_army.items():
            plot.setVisible(army in armies)


class OpeningOrders(QWidget):
    def __init__(self, unit_names: dict[str, str]) -> None:
        super().__init__()
        self.unit_names = unit_names
        self.armies: list[int] = []
        self.orders: dict[int, list[tuple[str, _ConvertedCommands]]] = {}

        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        controls.addWidget(QLabel("Show the first"))
        self.minutes = QSpinBox()
        self.minutes.setRange(1, 30)
        self.minutes.setValue(5)
        self.minutes.setSuffix(" min")
        self.minutes.valueChanged.connect(self.refill)
        controls.addWidget(self.minutes)
        controls.addWidget(QLabel("Repeated orders close in time are merged into one line."))
        controls.addStretch()
        layout.addLayout(controls)

        self.table = QTableWidget()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setIconSize(QSize(24, 24))
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.table)

    def set_orders(
        self,
        replay: ReplayParser,
        armies: list[int],
        orders: dict[int, list[tuple[str, _ConvertedCommands]]],
    ) -> None:
        self.armies, self.orders = armies, orders
        self.table.setColumnCount(len(armies))
        for column, army in enumerate(armies):
            header = QTableWidgetItem(str(replay.army[army]["PlayerName"]))
            header.setIcon(color_icon(replay, army))
            self.table.setHorizontalHeaderItem(column, header)
        self.refill()

    def refill(self) -> None:
        until = self.minutes.value() * 600
        steps = [opening_steps(self.orders[army], self.unit_names, until) for army in self.armies]
        self.table.clearContents()
        self.table.setRowCount(max(map(len, steps), default=0))
        for column, army_steps in enumerate(steps):
            for row, (tick, blueprint, count) in enumerate(army_steps):
                label = unit_label(self.unit_names, blueprint)
                amount = f"{count}× " if count > 1 else ""
                item = QTableWidgetItem(f"{seconds_to_human(tick // 10)}   {amount}{label}")
                if (icon := unit_icon(blueprint)) is not None:
                    item.setIcon(icon)
                self.table.setItem(row, column, item)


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


class BuildOrderTab(QWidget):
    def __init__(self) -> None:
        super().__init__()
        db_path = os.path.join(util.COMMON_DIR, "unitdb", "unitdb.json")
        with open(db_path) as file:
            self.unit_names: dict[str, str] = json.loads(file.read())

        layout = QVBoxLayout(self)
        label = QLabel(
            "Only orders are counted, not finished units, and cancelled orders are excluded. "
            "Units made by a factory on repeat are counted once. "
            "Engineer builds are counted once per spot. "
            "The earliest time in each milestone column is shown in bold.",
        )
        label.setWordWrap(True)
        layout.addWidget(label)

        self.table = QTableWidget(0, len(MILESTONES) + 1)
        self.table.setHorizontalHeaderLabels(["Player", *MILESTONES])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)

        self.mex_plot = pg.PlotWidget(title="Mass extractor spots ordered")
        self.mex_plot.setLabel("left", "Spots")
        self.mex_plot.setLabel("bottom", "Minutes")
        self.mex_plot.addLegend(offset=(-10, -10))
        apply_colors(self.mex_plot)

        self.opening = OpeningOrders(self.unit_names)
        self.categories = CategoryAreas(self.unit_names)
        self.timeline = OrderTimeline(self.unit_names)

        self.details = QTabWidget()
        self.details.addTab(self.table, "Milestones")
        self.details.addTab(self.opening, "Opening")
        self.details.addTab(self.categories, "By category")
        self.details.addTab(self.mex_plot, "Mass extractors")
        self.details.addTab(self.timeline, "Timeline")

        self.player_filter = PlayerFilter()
        self.player_filter.changed.connect(self.show_players)
        self.filter_scroll = QScrollArea()
        self.filter_scroll.setWidgetResizable(True)
        self.filter_scroll.setWidget(self.player_filter)
        filter_tabs = QTabWidget()
        filter_tabs.addTab(self.filter_scroll, "Players")
        content = QHBoxLayout()
        content.addWidget(self.details, 1)
        content.addWidget(filter_tabs)
        layout.addLayout(content)

        self.replay = ReplayParser()
        self.armies: list[int] = []
        self.engineer_builds: dict[int, list[SpotOrder] | None] = {}
        self.orders: dict[int, list[tuple[str, _ConvertedCommands]]] = {}

    def initialize(self, replay: ReplayParser) -> None:
        self.replay = replay
        teams = [
            [army for army in team if army in replay.commands] for team in replay.teams.values()
        ]
        self.armies = [army for team in teams for army in team]
        self.engineer_builds = {
            army: engineer_orders(replay.commands[army], replay.pts, army) for army in self.armies
        }
        self.orders = {
            army: player_orders(replay.commands[army], self.engineer_builds[army])
            for army in self.armies
        }
        self.player_filter.set_players(replay, [team for team in teams if team])
        # a scroll area doesn't widen to its content by itself
        scrollbar = self.filter_scroll.verticalScrollBar().sizeHint().width()
        content_width = self.player_filter.sizeHint().width() + scrollbar
        self.filter_scroll.setMinimumWidth(max(FILTER_MIN_WIDTH, content_width))
        self.categories.set_orders(replay, self.armies, self.orders)
        self.show_players()

    def show_players(self) -> None:
        visible = self.player_filter.visible()
        armies = [army for army in self.armies if army in visible]
        self.fill_table(self.replay, armies)
        self.plot_mex_spots(self.replay, armies, self.engineer_builds)
        self.opening.set_orders(self.replay, armies, self.orders)
        self.categories.show_players(visible)
        self.timeline.set_orders(self.replay, armies, self.orders)

    def fill_table(self, replay: ReplayParser, armies: list[int]) -> None:
        self.table.setRowCount(len(armies))
        cells: dict[str, list[tuple[int, QTableWidgetItem]]] = {name: [] for name in MILESTONES}
        for row, army in enumerate(armies):
            player = QTableWidgetItem(str(replay.army[army]["PlayerName"]))
            player.setIcon(color_icon(replay, army))
            self.table.setItem(row, 0, player)

            orders = first_orders(replay.commands[army], self.unit_names)
            for column, milestone in enumerate(MILESTONES, start=1):
                if (command := orders.get(milestone)) is None:
                    self.table.setItem(row, column, QTableWidgetItem("–"))
                    continue
                item = QTableWidgetItem(seconds_to_human(command["tick"] // 10))
                item.setToolTip(unit_label(self.unit_names, command["blueprint"]))
                self.table.setItem(row, column, item)
                cells[milestone].append((command["tick"], item))

        for column_cells in cells.values():
            if column_cells:
                _, earliest = min(column_cells, key=lambda cell: cell[0])
                font = earliest.font()
                font.setBold(True)
                earliest.setFont(font)

    def plot_mex_spots(
        self,
        replay: ReplayParser,
        armies: list[int],
        orders_by_army: dict[int, list[SpotOrder] | None],
    ) -> None:
        self.mex_plot.clear()
        end = replay.ticks / 600
        for army in armies:
            if (army_orders := orders_by_army[army]) is None:
                continue
            ticks = mex_spot_ticks(army_orders, self.unit_names)
            xs, ys = [0.0], [0]
            for count, tick in enumerate(ticks, start=1):
                xs += [tick / 600, tick / 600]
                ys += [count - 1, count]
            xs.append(end)
            ys.append(len(ticks))
            self.mex_plot.plot(
                xs, ys,
                pen=pg.mkPen(player_color(replay, army), width=2),
                name=str(replay.army[army]["PlayerName"]),
            )
        apply_colors(self.mex_plot)
