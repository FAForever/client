"""MIT License

Copyright (c) 2020 fafafaf

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE."""
import html
import json
import os
import re
from bisect import bisect_left
from collections import Counter

from PyQt6.QtCore import QEvent
from PyQt6.QtCore import QObject
from PyQt6.QtCore import QPointF
from PyQt6.QtCore import QRectF
from PyQt6.QtCore import Qt
from PyQt6.QtCore import QTimer
from PyQt6.QtCore import QUrl
from PyQt6.QtGui import QColor
from PyQt6.QtGui import QFontMetrics
from PyQt6.QtGui import QHelpEvent
from PyQt6.QtGui import QPainter
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QHBoxLayout
from PyQt6.QtWidgets import QLabel
from PyQt6.QtWidgets import QTextBrowser
from PyQt6.QtWidgets import QToolTip
from PyQt6.QtWidgets import QVBoxLayout
from PyQt6.QtWidgets import QWidget
lazy import numpy as np
lazy import pyqtgraph as pg
lazy from pyqtgraph.GraphicsScene.mouseEvents import MouseClickEvent

from src import util
from src.qt.graphics.plotstyle import PlotColors
from src.qt.graphics.plotstyle import apply_colors
from src.replays.replaydetails.helpers import seconds_to_human
from src.replays.replaydetails.pixmaps import color_square
from src.replays.replaydetails.pixmaps import units_pixmaps
from src.replays.replaydetails.playerfilter import PlayerFilterPanel
from src.replays.replaydetails.replayformat import cmdTypeToString
from src.replays.replaydetails.replayreader import ReplayParser
from src.replays.replaydetails.tabs.buildorder import unit_label
from src.replays.replaydetails.tabs.buildorder import zoom_with_ctrl_wheel
from src.replays.replaydetails.utils import army_color

WINDOW = 600
BUILDS = ("BuildFactory", "BuildMobile", "Upgrade")
ICON_SIZE = 36
SQUARE_SIZE = 10
CELL_PADDING = 4
COLUMNS = (
    ("Player", "left"), ("Commands", "right"), ("Units ordered", "left"), ("Other orders", "left"),
)
ORDER_NAMES = {
    "FormMove": "Move",
    "FormAttack": "Attack",
    "FormPatrol": "Patrol",
    "AggressiveMove": "Attack move",
    "FormAggressiveMove": "Attack move",
    "Guard": "Assist",
    "AssistCommander": "Assist",
    "BuildSiloTactical": "Build missile",
    "BuildSiloNuke": "Build nuke",
    "Nuke": "Nuke launch",
    "Tactical": "Missile launch",
    "TransportLoadUnits": "Load",
    "TransportReverseLoadUnits": "Load",
    "TransportUnloadUnits": "Unload",
    "TransportUnloadSpecificUnits": "Unload",
    "DetachFromTransport": "Detach",
    "OverCharge": "Overcharge",
    "KillSelf": "Self-destruct",
    "DestroySelf": "Self-destruct",
    "MovePreviouslyIssuedCommand": "Queued order moved",
}


def spaced(name: str) -> str:
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)


def counted_icon(pixmap: QPixmap, count: int) -> QPixmap:
    icon = pixmap.scaled(
        ICON_SIZE, ICON_SIZE,
        Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation,
    )
    if count < 2:
        return icon
    painter = QPainter(icon)
    font = painter.font()
    font.setPixelSize(12)
    font.setBold(True)
    painter.setFont(font)
    text = str(count)
    width = painter.fontMetrics().horizontalAdvance(text) + 5
    corner = QRectF(icon.width() - width, icon.height() - 14, width, 14)
    painter.fillRect(corner, QColor(0, 0, 0, 200))
    painter.setPen(QColor("white"))
    painter.drawText(corner, Qt.AlignmentFlag.AlignCenter, text)
    painter.end()
    return icon


def per_minute(ticks: list[int], length: int) -> np.ndarray:
    counts = np.bincount(np.asarray(ticks, dtype=np.int64), minlength=length + WINDOW)
    totals = np.concatenate(([0], np.cumsum(counts)))
    return totals[WINDOW:WINDOW + length] - totals[:length]


class ChartsTab(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.replay = ReplayParser()
        with open(os.path.join(util.COMMON_DIR, "unitdb", "unitdb.json")) as file:
            self.unit_names: dict[str, str] = json.load(file)
        self.curves: dict[int, pg.PlotDataItem] = {}
        self.commands_per_minute: dict[int, np.ndarray] = {}
        self.order_ticks: dict[int, list[int]] = {}
        self.teams: list[list[int]] = []
        self.shown_start: int | None = None
        self.pinned = False
        self.icon_titles: dict[str, str] = {}
        self.table_width = 0
        self.colors = PlotColors.from_theme()

        layout = QHBoxLayout(self)
        charts = QVBoxLayout()
        hint = QLabel(
            "Click to pin the minute, Ctrl+wheel to zoom, over an axis to zoom only that axis; "
            "drag to pan",
        )
        hint.setAlignment(Qt.AlignmentFlag.AlignRight)
        charts.addWidget(hint)
        self.plot = pg.PlotWidget()
        self.plot.setLabel("left", "Commands / min")
        self.plot.setLabel("bottom", "Minutes")
        self.plot.setFixedHeight(300)
        self.plot.setMenuEnabled(False)
        zoom_with_ctrl_wheel(self.plot)
        band = pg.mkColor(self.colors.text)
        band.setAlpha(40)
        self.band_brush = pg.mkBrush(band)
        band.setAlpha(90)
        self.pinned_brush = pg.mkBrush(band)
        self.window = pg.LinearRegionItem(
            values=(0, 1), movable=False, brush=self.band_brush, pen=pg.mkPen(None),
        )
        self.plot.addItem(self.window)
        apply_colors(self.plot)
        self.mouse_proxy = pg.SignalProxy(
            self.plot.scene().sigMouseMoved, rateLimit=30, slot=self.on_mouse_moved,
        )
        self.plot.scene().sigMouseClicked.connect(self.on_mouse_clicked)
        charts.addWidget(self.plot)

        self.orders = QTextBrowser()
        viewport = self.orders.viewport()
        assert viewport is not None
        viewport.installEventFilter(self)
        self.resize_timer = QTimer(self)
        self.resize_timer.setSingleShot(True)
        self.resize_timer.setInterval(50)
        self.resize_timer.timeout.connect(self.on_resized)
        charts.addWidget(self.orders, 1)
        layout.addLayout(charts, 1)

        self.player_filter = PlayerFilterPanel()
        self.player_filter.changed.connect(self.update_players)
        layout.addWidget(self.player_filter)

    def initialize(self, replay: ReplayParser) -> None:
        self.replay = replay
        teams = [
            [army for army in team if army in replay.cpmChart] for team in replay.teams.values()
        ]
        self.teams = [team for team in teams if team]
        self.player_filter.set_players(replay, self.teams)
        document = self.orders.document()
        assert document is not None
        document.clear()
        self.icon_titles = {}
        for army, data in replay.army.items():
            self.add_image(f"player:{army}", color_square(army_color(data), SQUARE_SIZE))

        for curve in self.curves.values():
            self.plot.removeItem(curve)
        self.curves = {}
        self.commands_per_minute = {
            army: per_minute(ticks, replay.ticks) for army, ticks in replay.cpmChart.items()
        }
        self.order_ticks = {
            army: [command["tick"] for command in commands]
            for army, commands in replay.commands.items()
        }
        minutes = (np.arange(replay.ticks) + WINDOW / 2) / WINDOW
        for army, values in self.commands_per_minute.items():
            curve = self.plot.plot(minutes, values, pen=pg.mkPen(army_color(replay.army[army])))
            curve.setDownsampling(auto=True, method="peak")
            curve.setClipToView(True)
            self.curves[army] = curve
        highest = max(
            (int(values.max()) for values in self.commands_per_minute.values() if len(values)),
            default=1,
        )
        length = replay.ticks / WINDOW
        self.plot.setLimits(xMin=0, xMax=length, yMin=0, yMax=highest * 1.05)
        self.plot.setXRange(0, length, padding=0)
        self.plot.setYRange(0, highest * 1.05, padding=0)
        self.shown_start = None
        self.pinned = False
        self.window.setBrush(self.band_brush)
        self.show_minute(0)
        self.update_players()

    def update_players(self) -> None:
        visible = self.player_filter.visible()
        for army, curve in self.curves.items():
            curve.setVisible(army in visible)
        self.show_minute(self.shown_start or 0, force=True)

    def on_mouse_moved(self, event: tuple) -> None:
        position = event[0]
        if self.pinned or not self.plot.sceneBoundingRect().contains(position):
            return
        self.show_minute(self.minute_start(position))

    def on_mouse_clicked(self, event: MouseClickEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self.pinned = not self.pinned
        self.window.setBrush(self.pinned_brush if self.pinned else self.band_brush)
        self.show_minute(self.minute_start(event.scenePos()), force=True)

    def minute_start(self, position: QPointF) -> int:
        minute = self.plot.getViewBox().mapSceneToView(position).x()
        return round((minute - 0.5) * WINDOW)

    def show_minute(self, start: int, force: bool = False) -> None:
        start = max(0, min(start, self.replay.ticks - WINDOW + 1))
        if start == self.shown_start and not force:
            return
        self.shown_start = start
        self.window.setRegion((start / WINDOW, (start + WINDOW) / WINDOW))
        scrollbar = self.orders.verticalScrollBar()
        position = scrollbar.value() if scrollbar is not None else 0
        self.orders.setHtml(self.orders_html(start))
        if scrollbar is not None:
            scrollbar.setValue(position)

    def orders_html(self, start: int) -> str:
        end = start + WINDOW
        shown_end = min(end, self.replay.ticks)
        pinned = " (pinned, click the chart to release)" if self.pinned else ""
        rows = [
            f"<p>{seconds_to_human(start // 10)} – {seconds_to_human(shown_end // 10)}{pinned}</p>",
            f"<table cellspacing='0' cellpadding='{CELL_PADDING}'>",
            f"<tr bgcolor='{self.colors.axis}'>"
            + "".join(
                f"<th align='{align}' width='{width}'>{title}</th>"
                for (title, align), width in zip(COLUMNS, self.column_widths())
            )
            + "</tr>",
        ]
        visible = self.player_filter.visible()
        for index, team in enumerate(self.teams):
            shown = [army for army in team if army in visible]
            if not shown:
                continue
            if len(self.teams) > 1:
                rows.append(f"<tr><td colspan='4'><small>Team {index + 1}</small></td></tr>")
            rows.extend(self.player_row(army, start, end) for army in shown)
        rows.append("</table>")
        return "".join(rows)

    def player_row(self, army: int, start: int, end: int) -> str:
        ticks = self.order_ticks.get(army, [])
        orders = self.replay.commands.get(army, [])
        orders = orders[bisect_left(ticks, start):bisect_left(ticks, end)]
        counts = self.commands_per_minute[army]
        commands = int(counts[start]) if start < len(counts) else 0
        orders_given = ""
        if len(orders) != commands:
            orders_given = f"<br/><small>{len(orders)} orders</small>"

        units: Counter[str] = Counter()
        other_orders: Counter[str] = Counter()
        for order in orders:
            kind = cmdTypeToString[order["cmd_type"]]
            if kind in BUILDS:
                if (count := order["count"] if kind != "Upgrade" else 1) > 0:
                    units[order["blueprint"]] += count
            elif kind == "Script":
                lua = order["upgrades"] or {}
                if enhancement := lua.get("Enhancement"):
                    other_orders[f"Enhancement {spaced(enhancement)}"] += 1
                elif task := lua.get("TaskName"):
                    other_orders[spaced(task)] += 1
            elif kind != "NONE":
                other_orders[ORDER_NAMES.get(kind) or spaced(kind).capitalize()] += 1

        icons = "".join(
            self.unit_icon(blueprint, count) for blueprint, count in units.most_common()
        )
        other = " · ".join(
            html.escape(f"{order} {count}").replace(" ", "&nbsp;")
            for order, count in other_orders.most_common()
        )
        name = html.escape(str(self.replay.army[army]["PlayerName"]))
        return (
            f"<tr><td valign='top' nowrap>"
            f"<img src='player:{army}' style='vertical-align: middle'/> {name}</td>"
            f"<td valign='top' align='right'>{commands}{orders_given}</td>"
            f"<td valign='top'>{icons}</td><td valign='top'>{other}</td></tr>"
        )

    def unit_icon(self, blueprint: str, count: int) -> str:
        source = f"unit:{blueprint}:{count}"
        label = unit_label(self.unit_names, blueprint)
        if source not in self.icon_titles:
            pixmaps = units_pixmaps()
            pixmap = pixmaps.get(blueprint, pixmaps.get(blueprint.partition("_")[0]))
            if pixmap is None:
                return f"{html.escape(label)} {count} "
            self.add_image(source, counted_icon(pixmap, count))
            self.icon_titles[source] = f"{label} ×{count}"
        return f"<img src='{source}'/> "

    def add_image(self, name: str, pixmap: QPixmap) -> None:
        document = self.orders.document()
        assert document is not None
        document.addResource(document.ResourceType.ImageResource, QUrl(name), pixmap)

    def column_widths(self) -> list[int]:
        metrics = self.orders.fontMetrics()
        bold = self.orders.font()
        bold.setBold(True)
        bold_metrics = QFontMetrics(bold)
        space = metrics.horizontalAdvance(" ")
        names = (str(self.replay.army[army]["PlayerName"]) for team in self.teams for army in team)
        player = max(
            (metrics.horizontalAdvance(name) + SQUARE_SIZE + space for name in names),
            default=0,
        )
        padding = 2 * CELL_PADDING + space
        player = max(player, bold_metrics.horizontalAdvance(COLUMNS[0][0])) + padding
        commands = max(
            bold_metrics.horizontalAdvance(COLUMNS[1][0]), metrics.horizontalAdvance("9999 orders"),
        ) + padding
        document = self.orders.document()
        assert document is not None
        viewport = self.orders.viewport()
        assert viewport is not None
        self.table_width = viewport.width()
        rest = max(0, int(viewport.width() - 2 * document.documentMargin()) - player - commands)
        units = rest * 3 // 5
        return [player, commands, units, rest - units]

    def on_resized(self) -> None:
        viewport = self.orders.viewport()
        if self.shown_start is not None and viewport is not None:
            if viewport.width() != self.table_width:
                self.show_minute(self.shown_start, force=True)

    def eventFilter(self, watched: QObject | None, event: QEvent | None) -> bool:
        if watched is self.orders.viewport() and event is not None:
            if event.type() == QEvent.Type.Resize:
                self.resize_timer.start()
            if event.type() == QEvent.Type.ToolTip:
                assert isinstance(event, QHelpEvent)
                self.show_icon_tooltip(event)
                return True
        return super().eventFilter(watched, event)

    def show_icon_tooltip(self, event: QHelpEvent) -> None:
        document = self.orders.document()
        assert document is not None
        layout = document.documentLayout()
        offset = QPointF(
            self.orders.horizontalScrollBar().value(), self.orders.verticalScrollBar().value(),
        )
        image = layout.imageAt(QPointF(event.pos()) + offset) if layout is not None else ""
        if title := self.icon_titles.get(image):
            QToolTip.showText(event.globalPos(), title, self.orders)
        else:
            QToolTip.hideText()
