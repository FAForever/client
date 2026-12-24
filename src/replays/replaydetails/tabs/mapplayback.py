from collections import Counter
from typing import NamedTuple

from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QCheckBox
from PyQt6.QtWidgets import QFormLayout
from PyQt6.QtWidgets import QHBoxLayout
from PyQt6.QtWidgets import QLabel
from PyQt6.QtWidgets import QSizePolicy
from PyQt6.QtWidgets import QSpinBox
from PyQt6.QtWidgets import QVBoxLayout
from PyQt6.QtWidgets import QWidget
lazy import pyqtgraph as pg

from src.config import Settings
from src.replays.replaydetails.helpers import ping_description
from src.replays.replaydetails.helpers import seconds_to_human
from src.replays.replaydetails.playbackmap import PlaybackMap
from src.replays.replaydetails.playbackmap import percent_slider
from src.replays.replaydetails.playbackmap import saved
from src.replays.replaydetails.playerfilter import PlayerFilterPanel
from src.replays.replaydetails.replayformat import EUnitCommandType
from src.replays.replaydetails.replayreader import ReplayParser
from src.replays.replaydetails.utils import army_color

PING_SYMBOLS = {
    "Attack": "crosshair",
    "Alert": "t1",
    "Move": "o",
    "Marker": "d",
    "nuke": "star",
}
LAUNCHES = ("Nuke launch", "Tactical missile launch")
DROPS = ("Transport drop",)
ORDER_MARKS = {
    EUnitCommandType.Nuke.value: ("Nuke launch", "p"),
    EUnitCommandType.Tactical.value: ("Tactical missile launch", "x"),
    EUnitCommandType.TransportUnloadUnits.value: ("Transport drop", "t"),
    EUnitCommandType.TransportUnloadSpecificUnits.value: ("Transport drop", "t"),
}
SYMBOLS = {**PING_SYMBOLS, **dict(ORDER_MARKS.values())}
DRAWINGS = "Drawings"
SETTINGS = "replaycard.mapplayback"
HIDDEN_KINDS = f"{SETTINGS}/hidden_kinds"


class Mark(NamedTuple):
    tick: int
    army: int
    kind: str
    x: float
    y: float
    symbol: str
    description: str


class Stroke(NamedTuple):
    tick: int
    army: int
    xs: list[float]
    ys: list[float]


def faded(color: str, age: float) -> QColor:
    # age is the share of the window of time that has passed since
    faded_color = QColor(color)
    faded_color.setAlpha(int(255 * (1 - 0.7 * age)))
    return faded_color


class MarkerMap(PlaybackMap):
    def __init__(self) -> None:
        super().__init__(
            window_unit=10, window_suffix=" s", window_range=(5, 600), window=30, step=2,
        )
        self.ticks = 0
        self.marks: list[Mark] = []
        self.strokes: list[Stroke] = []
        self.colors: dict[int, str] = {}
        self.visible: set[int] = set()
        self.kinds: set[str] = set()
        self.fade = True
        self.marker_size = 14
        self.line_width = 2

        self.whole_game = saved(QCheckBox("Whole game"), f"{SETTINGS}/whole_game", False)
        self.whole_game.setToolTip("Show everything from the whole game together")
        self.whole_game.toggled.connect(self.on_whole_game)
        self.controls.addWidget(self.whole_game)

        self.scatter = pg.ScatterPlotItem(hoverable=True, tip=lambda x, y, data: data)
        self.scatter.setZValue(2)
        self.viewbox.addItem(self.scatter)
        self.stroke_lines: list[pg.PlotDataItem] = []

        self.show_legend = True
        self.symbol_legend = pg.LegendItem(
            offset=(10, 10),
            brush=pg.mkBrush(0, 0, 0, 170),
            pen=pg.mkPen(255, 255, 255, 60),
            labelTextColor="w",
        )
        self.symbol_legend.setParentItem(self.viewbox)

    def set_replay(self, replay: ReplayParser) -> None:
        self.ticks = replay.ticks
        self.colors = {army: army_color(data) for army, data in replay.army.items()}
        names = {army: data["PlayerName"] for army, data in replay.army.items()}
        self.marks = []
        for ping in replay.pings:
            if ping["kind"] in PING_SYMBOLS and (army := ping["army"]) in replay.army:
                self.marks.append(
                    Mark(
                        ping["tick"], army, ping["kind"], ping["x"], ping["y"],
                        PING_SYMBOLS[ping["kind"]], f"{names[army]}: {ping_description(ping)}",
                    ),
                )
        for tick, x, y, cmd_type, source, _ in replay.pts:
            if (target := ORDER_MARKS.get(cmd_type)) is not None and source in replay.army:
                kind, symbol = target
                description = f"{names[source]}: {kind} ordered"
                self.marks.append(Mark(tick, source, kind, x, y, symbol, description))
        self.strokes = [
            Stroke(
                drawing["tick"], drawing["source"],
                list(drawing["points"][0::2]), list(drawing["points"][1::2]),
            )
            for drawing in replay.drawings if drawing["source"] in replay.army
        ]
        first = min((item.tick for item in [*self.marks, *self.strokes]), default=0)
        self.set_time(replay, first)
        self.on_whole_game(self.whole_game.isChecked())
        self.update_legend()

    def kind_counts(self) -> Counter[str]:
        counts = Counter(mark.kind for mark in self.marks)
        counts[DRAWINGS] = len(self.strokes)
        return counts

    def update_legend(self) -> None:
        self.symbol_legend.clear()
        counts = self.kind_counts()
        for kind, symbol in SYMBOLS.items():
            if kind in self.kinds and counts[kind]:
                label = f"{kind.capitalize()} ping" if kind in PING_SYMBOLS else kind
                sample = pg.ScatterPlotItem(symbol=symbol, size=12, brush="#888", pen="w")
                self.symbol_legend.addItem(sample, label)
        if DRAWINGS in self.kinds and counts[DRAWINGS]:
            self.symbol_legend.addItem(pg.PlotDataItem(pen=pg.mkPen("w", width=2)), DRAWINGS)
        self.symbol_legend.setVisible(self.show_legend and bool(self.symbol_legend.items))

    def on_whole_game(self, whole_game: bool) -> None:
        self.play.setChecked(False)
        for control in (self.play, self.time, self.window):
            control.setEnabled(not whole_game)
        self.redraw()

    def redraw(self) -> None:
        if self.whole_game.isChecked():
            start, end = -1, self.ticks
            self.time_label.setText("Whole game")
        else:
            start, end = self.time_window()
        fade = self.fade and not self.whole_game.isChecked()

        def age(tick: int) -> float:
            return (end - tick) / (end - start) if fade else 0

        self.scatter.setData(
            size=self.marker_size, spots=[
                {
                    "pos": (mark.x, mark.y),
                    "symbol": mark.symbol,
                    "brush": pg.mkBrush(faded(self.colors[mark.army], age(mark.tick))),
                    "pen": pg.mkPen(faded("white", age(mark.tick))),
                    "data": f"{seconds_to_human(mark.tick // 10)} {mark.description}",
                }
                for mark in self.marks
                if (
                    start < mark.tick <= end
                    and mark.army in self.visible
                    and mark.kind in self.kinds
                )
            ],
        )

        for line in self.stroke_lines:
            self.viewbox.removeItem(line)
        self.stroke_lines = []
        if DRAWINGS not in self.kinds:
            return
        for stroke in self.strokes:
            if start < stroke.tick <= end and stroke.army in self.visible:
                color = faded(self.colors[stroke.army], age(stroke.tick))
                pen = pg.mkPen(color, width=self.line_width)
                line = pg.PlotDataItem(stroke.xs, stroke.ys, pen=pen)
                line.setZValue(2)
                self.viewbox.addItem(line)
                self.stroke_lines.append(line)


class MapPlaybackTab(QWidget):
    def __init__(self) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        self.map = MarkerMap()
        self.map.legend.setText(
            "Pings, launch and drop orders and map drawings are shown as they happened, each for "
            "the chosen window of time, or all together for the whole game. How long they stayed "
            "on players' screens isn't recorded.",
        )
        self.map.legend.setWordWrap(True)
        self.player_filter = PlayerFilterPanel()
        self.player_filter.changed.connect(self.update_filters)

        hidden = Settings.get_list(HIDDEN_KINDS, default=[])
        show = QWidget()
        show.setObjectName("overview_widget")
        show_layout = QVBoxLayout(show)
        self.kind_checkboxes: dict[str, QCheckBox] = {}
        sections = (
            ("Pings:", tuple(PING_SYMBOLS)),
            ("Launch targets:", LAUNCHES),
            ("Transports:", DROPS),
            ("Map drawings shared with allies:", (DRAWINGS,)),
        )
        for title, kinds in sections:
            show_layout.addWidget(QLabel(title))
            for kind in kinds:
                checkbox = QCheckBox(kind.capitalize())
                checkbox.setChecked(kind not in hidden)
                checkbox.toggled.connect(self.update_filters)
                show_layout.addWidget(checkbox)
                self.kind_checkboxes[kind] = checkbox
            show_layout.addSpacing(6)
        show_layout.addStretch()
        self.player_filter.addTab(show, "Show")
        view = self.view_settings()
        view.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.apply_view_settings()

        side = QVBoxLayout()
        side.addWidget(self.player_filter, 1)
        side.addWidget(view)
        content = QHBoxLayout()
        content.addWidget(self.map, 1)
        content.addLayout(side)
        layout.addLayout(content)

    def view_settings(self) -> QWidget:
        page = QWidget()
        page.setObjectName("overview_widget")
        form = QFormLayout(page)
        self.map_layer = saved(QCheckBox("Map layer"), f"{SETTINGS}/map_layer", True)
        form.addRow(self.map_layer)
        self.map_opacity = saved(percent_slider(), f"{SETTINGS}/map_opacity", 100)
        form.addRow("Map opacity", self.map_opacity)
        self.fade = saved(QCheckBox("Fade older marks"), f"{SETTINGS}/fade", True)
        self.fade.setToolTip(
            "<p>Marks and drawings are faded the longer ago they were made within the window of "
            "time. They aren't faded when the whole game is shown.</p>",
        )
        form.addRow(self.fade)
        self.marker_size = QSpinBox()
        self.marker_size.setRange(6, 30)
        form.addRow("Marker size", saved(self.marker_size, f"{SETTINGS}/marker_size", 14))
        self.line_width = QSpinBox()
        self.line_width.setRange(1, 6)
        form.addRow("Line width", saved(self.line_width, f"{SETTINGS}/line_width", 2))
        self.show_legend = saved(QCheckBox("Legend"), f"{SETTINGS}/legend", True)
        form.addRow(self.show_legend)

        for checkbox in (self.map_layer, self.fade, self.show_legend):
            checkbox.toggled.connect(self.apply_view_settings)
        for control in (self.map_opacity, self.marker_size, self.line_width):
            control.valueChanged.connect(self.apply_view_settings)
        return page

    def apply_view_settings(self) -> None:
        self.map.background.setVisible(self.map_layer.isChecked())
        self.map_opacity.setEnabled(self.map_layer.isChecked())
        self.map.background.setOpacity(self.map_opacity.value() / 100)
        self.map.fade = self.fade.isChecked()
        self.map.marker_size = self.marker_size.value()
        self.map.line_width = self.line_width.value()
        self.map.show_legend = self.show_legend.isChecked()
        self.map.update_legend()
        self.map.redraw()

    def initialize(self, replay: ReplayParser) -> None:
        teams = [[army for army in team if army in replay.army] for team in replay.teams.values()]
        self.player_filter.set_players(replay, [team for team in teams if team])
        self.set_filters()
        self.map.set_replay(replay)
        self.map.set_map_background(replay)
        counts = self.map.kind_counts()
        for kind, checkbox in self.kind_checkboxes.items():
            checkbox.setText(f"{kind.capitalize()} ({counts[kind]})")

    def set_map_background(self, replay: ReplayParser) -> None:
        self.map.set_map_background(replay)

    def set_filters(self) -> None:
        self.map.visible = self.player_filter.visible()
        self.map.kinds = {kind for kind, box in self.kind_checkboxes.items() if box.isChecked()}

    def update_filters(self) -> None:
        self.set_filters()
        hidden = [kind for kind, box in self.kind_checkboxes.items() if not box.isChecked()]
        Settings.set(HIDDEN_KINDS, hidden)
        self.map.update_legend()
        self.map.redraw()
