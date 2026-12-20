import os
import sys
from collections.abc import Sequence

from PyQt6.QtCore import QRectF
from PyQt6.QtCore import Qt
from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QColor
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QCheckBox
from PyQt6.QtWidgets import QGraphicsPixmapItem
from PyQt6.QtWidgets import QHBoxLayout
from PyQt6.QtWidgets import QLabel
from PyQt6.QtWidgets import QPushButton
from PyQt6.QtWidgets import QSlider
from PyQt6.QtWidgets import QSpinBox
from PyQt6.QtWidgets import QStackedWidget
from PyQt6.QtWidgets import QTabWidget
from PyQt6.QtWidgets import QVBoxLayout
from PyQt6.QtWidgets import QWidget
lazy import numpy as np
lazy import pyqtgraph as pg

from src.fa.maps import folderForMap
from src.fa.maps_.preview import create_large_preview
from src.qt.graphics.plotstyle import PlotColors
from src.qt.graphics.plotstyle import apply_colors
from src.replays.replaydetails.helpers import seconds_to_human
from src.replays.replaydetails.playerfilter import PlayerFilterPanel
from src.replays.replaydetails.replayformat import EUnitCommandType
from src.replays.replaydetails.replayformat import UnitRole
from src.replays.replaydetails.replayreader import ReplayParser
from src.replays.replaydetails.types import OrderPoint

if getattr(sys, "frozen", False):
    lazy from scipy_ndimage.ndimage._filters import gaussian_filter
else:
    lazy from scipy.ndimage import gaussian_filter

BUILD = EUnitCommandType.BuildMobile.value
MOVEMENT = frozenset(
    command.value for command in (
        EUnitCommandType.Move,
        EUnitCommandType.FormMove,
        EUnitCommandType.AggressiveMove,
        EUnitCommandType.Patrol,
        EUnitCommandType.Attack,
        EUnitCommandType.MovePreviouslyIssuedCommand,
    )
)
GRID = 128
SMOOTHING = 2.5
PLAYBACK_STEP = 10
PLAYBACK_INTERVAL = 120
TUG_STEP = 300
MIN_ORDERS = 3
ROLE_CHOICES = {
    "Army": UnitRole.ARMY,
    "Engineers": UnitRole.ENGINEER,
    "Factory rally points": UnitRole.RALLY,
}
DEFAULT_ROLES = UnitRole.ARMY | UnitRole.RALLY


def team_colors(count: int) -> list[QColor]:
    palette = PlotColors.from_theme().palette
    return [QColor(palette[index % len(palette)]) for index in range(count)]


def teams_legend(replay: ReplayParser, teams: list[list[int]], colors: list[QColor]) -> str:
    return "   ".join(
        f'<span style="color:{color.name()}">■</span> Team {number}: '
        + ", ".join(str(replay.army[army]["PlayerName"]) for army in team)
        for number, (color, team) in enumerate(zip(colors, teams), start=1)
    )


def base_positions(
    points: Sequence[OrderPoint],
    teams: list[list[int]],
) -> list[tuple[float, float]] | None:
    first_builds: dict[int, tuple[float, float]] = {}
    for _, x, y, cmd_type, source, _ in points:
        if cmd_type == BUILD:
            first_builds.setdefault(source, (x, y))
    bases = []
    for team in teams:
        spawns = [first_builds[army] for army in team if army in first_builds]
        if not spawns:
            return None
        bases.append((
            sum(x for x, _ in spawns) / len(spawns),
            sum(y for _, y in spawns) / len(spawns),
        ))
    return bases


def tug_of_war(
    points: Sequence[OrderPoint],
    teams: list[list[int]],
    ticks: int,
    window: int,
    roles: int,
) -> tuple[list[float], list[float], list[float]] | None:
    if len(teams) != 2 or (bases := base_positions(points, teams)) is None:
        return None
    (ax, ay), (bx, by) = bases
    dx, dy = bx - ax, by - ay
    if (length2 := dx * dx + dy * dy) == 0:
        return None

    team_of = {army: index for index, team in enumerate(teams) for army in team}
    progress: list[list[tuple[int, float]]] = [[], []]
    for tick, x, y, cmd_type, source, unit_roles in points:
        if cmd_type in MOVEMENT and unit_roles & roles and source in team_of:
            progress[team_of[source]].append((tick, ((x - ax) * dx + (y - ay) * dy) / length2))

    times = list(range(0, ticks + 1, TUG_STEP))
    fronts: tuple[list[float], list[float]] = ([], [])
    # the forward quarter of each team's orders, i.e. towards the other base
    for team, quantile in ((0, 0.75), (1, 0.25)):
        for time in times:
            recent = sorted(t for tick, t in progress[team] if time - window < tick <= time)
            if len(recent) < MIN_ORDERS:
                fronts[team].append(float("nan"))
            else:
                front = recent[round(quantile * (len(recent) - 1))]
                fronts[team].append(min(max(front, -0.1), 1.1))
    return [time / 600 for time in times], fronts[0], fronts[1]


class TerritoryMap(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.points: list[OrderPoint] = []
        self.team_of: dict[int, int] = {}
        self.colors: list[QColor] = []
        self.map_size = (1.0, 1.0)

        layout = QVBoxLayout(self)
        self.legend = QLabel()
        layout.addWidget(self.legend)

        self.view = pg.GraphicsView()
        self.viewbox = pg.ViewBox(lockAspect=True, invertY=True)
        self.view.setCentralItem(self.viewbox)
        self.background = QGraphicsPixmapItem()
        self.viewbox.addItem(self.background)
        self.territory = pg.ImageItem()
        self.viewbox.addItem(self.territory)
        self.orders = pg.ScatterPlotItem(size=4, pen=None)
        self.viewbox.addItem(self.orders)
        layout.addWidget(self.view, 1)

        controls = QHBoxLayout()
        self.play = QPushButton("Play")
        self.play.setCheckable(True)
        self.play.toggled.connect(self.on_play)
        controls.addWidget(self.play)
        self.time = QSlider(Qt.Orientation.Horizontal)
        self.time.valueChanged.connect(self.redraw)
        controls.addWidget(self.time, 1)
        self.time_label = QLabel()
        controls.addWidget(self.time_label)
        controls.addWidget(QLabel("Window"))
        self.window = QSpinBox()
        self.window.setRange(1, 15)
        self.window.setValue(3)
        self.window.setSuffix(" min")
        self.window.valueChanged.connect(self.redraw)
        controls.addWidget(self.window)
        self.count_builds = QCheckBox("Build orders")
        self.count_builds.setChecked(True)
        self.count_builds.toggled.connect(self.redraw)
        controls.addWidget(self.count_builds)
        self.show_orders = QCheckBox("Show orders")
        self.show_orders.setChecked(True)
        self.show_orders.toggled.connect(self.redraw)
        controls.addWidget(self.show_orders)
        layout.addLayout(controls)

        self.timer = QTimer(self)
        self.timer.setInterval(PLAYBACK_INTERVAL)
        self.timer.timeout.connect(self.step)
        self.visible: set[int] = set()
        self.roles = DEFAULT_ROLES

    def set_replay(self, replay: ReplayParser, teams: list[list[int]]) -> None:
        self.play.setChecked(False)
        self.points = list(replay.pts)
        self.team_of = {army: index for index, team in enumerate(teams) for army in team}
        self.colors = team_colors(len(teams))
        size = replay.map_pixel_size()
        self.map_size = (float(size.width()), float(size.height()))
        self.legend.setText(teams_legend(replay, teams, self.colors))
        self.time.setRange(0, replay.ticks // 10)
        self.time.setValue(replay.ticks // 20)
        self.viewbox.setRange(QRectF(0, 0, *self.map_size), padding=0.02)
        self.redraw()

    def set_map_background(self, replay: ReplayParser) -> None:
        folder = folderForMap(replay.map_folder_name())
        if folder is None or not os.path.exists(folder):
            self.background.setPixmap(QPixmap())
            return
        size = replay.map_pixel_size()
        preview = create_large_preview(folder, scale=max(1, size.height() // 256))
        self.background.setPixmap(
            preview.scaled(
                size,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            ),
        )

    def on_play(self, playing: bool) -> None:
        if playing and self.time.value() >= self.time.maximum():
            self.time.setValue(0)
        self.play.setText("Pause" if playing else "Play")
        if playing:
            self.timer.start()
        else:
            self.timer.stop()

    def step(self) -> None:
        if self.time.value() >= self.time.maximum():
            self.play.setChecked(False)
        else:
            self.time.setValue(self.time.value() + PLAYBACK_STEP)

    def redraw(self) -> None:
        end = self.time.value() * 10
        start = end - self.window.value() * 600
        shown_start, shown_end = seconds_to_human(max(start, 0) // 10), seconds_to_human(end // 10)
        self.time_label.setText(f"{shown_start} – {shown_end}")

        count_builds = self.count_builds.isChecked()
        selected = [
            (x, y, self.team_of[source])
            for tick, x, y, cmd_type, source, roles in self.points
            if start < tick <= end and source in self.team_of and source in self.visible
            and (
                count_builds if cmd_type == BUILD
                else cmd_type in MOVEMENT and roles & self.roles
            )
        ]
        self.territory.setImage(self.territory_image(selected), autoLevels=False)
        self.territory.setRect(QRectF(0, 0, *self.map_size))
        if self.show_orders.isChecked():
            self.orders.setData(
                pos=[(x, y) for x, y, _ in selected],
                brush=[pg.mkBrush(self.colors[team]) for _, _, team in selected],
            )
        else:
            self.orders.clear()

    def territory_image(self, selected: list[tuple[float, float, int]]) -> np.ndarray:
        width, height = self.map_size
        image = np.zeros((GRID, GRID, 4), dtype=np.ubyte)
        if not selected or not self.colors:
            return image

        densities = np.zeros((len(self.colors), GRID, GRID))
        for team in range(len(self.colors)):
            xs = [x for x, _, owner in selected if owner == team]
            ys = [y for _, y, owner in selected if owner == team]
            if xs:
                counts, _, _ = np.histogram2d(xs, ys, bins=GRID, range=[[0, width], [0, height]])
                densities[team] = gaussian_filter(counts, SMOOTHING)

        total = densities.sum(axis=0)
        scale = np.percentile(total[total > 0], 90)
        # lone orders, such as a scout's, don't claim an area
        claimed = total >= 0.1 * scale
        leader = densities.argmax(axis=0)

        palette = np.array([[color.red(), color.green(), color.blue()] for color in self.colors])
        image[..., :3] = palette[leader]
        image[..., 3] = np.where(claimed, np.clip(total / scale, 0.35, 1) * 150, 0)

        # the front line is where neighbouring claimed areas are led by different teams
        border = np.zeros((GRID, GRID), dtype=bool)
        border[1:] |= (leader[1:] != leader[:-1]) & claimed[1:] & claimed[:-1]
        border[:, 1:] |= (leader[:, 1:] != leader[:, :-1]) & claimed[:, 1:] & claimed[:, :-1]
        image[border] = (255, 255, 255, 230)
        return image


class TugOfWar(QWidget):
    def __init__(self) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack)

        self.message = QLabel(
            "This needs two teams with recorded orders. "
            "Orders of AI players aren't recorded in replays.",
        )
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stack.addWidget(self.message)

        chart = QWidget()
        chart_layout = QVBoxLayout(chart)
        self.legend = QLabel()
        chart_layout.addWidget(self.legend)
        self.plot = pg.PlotWidget()
        self.plot.setLabel("bottom", "Minutes")
        self.plot.setLabel("left", "Position between the bases")
        self.plot.getAxis("left").setWidth(110)
        apply_colors(self.plot)
        chart_layout.addWidget(self.plot, 1)
        controls = QHBoxLayout()
        controls.addWidget(QLabel("Window"))
        self.window = QSpinBox()
        self.window.setRange(1, 15)
        self.window.setValue(3)
        self.window.setSuffix(" min")
        self.window.valueChanged.connect(self.redraw)
        controls.addWidget(self.window)
        controls.addStretch()
        chart_layout.addLayout(controls)
        self.stack.addWidget(chart)

        self.replay = ReplayParser()
        self.teams: list[list[int]] = []
        self.visible: set[int] = set()
        self.roles = DEFAULT_ROLES

    def set_replay(self, replay: ReplayParser, teams: list[list[int]]) -> None:
        self.replay = replay
        self.teams = teams
        self.redraw()

    def redraw(self) -> None:
        self.plot.clear()
        teams = [[army for army in team if army in self.visible] for team in self.teams]
        points = [point for point in self.replay.pts if point[4] in self.visible]
        window = self.window.value() * 600
        result = tug_of_war(points, teams, self.replay.ticks, window, self.roles)
        if result is None:
            self.stack.setCurrentWidget(self.message)
            return
        self.stack.setCurrentIndex(1)

        minutes, front_a, front_b = result
        color_a, color_b = team_colors(2)
        for front, color, level in ((front_a, color_a, 0), (front_b, color_b, 1)):
            fill = QColor(color)
            fill.setAlpha(90)
            self.plot.plot(
                minutes, front, pen=pg.mkPen(color, width=2), brush=fill, fillLevel=level,
                connect="finite",
            )
        self.legend.setText(teams_legend(self.replay, teams, [color_a, color_b]))
        ticks = [(0, "Team 1 base"), (0.5, "Middle"), (1, "Team 2 base")]
        self.plot.getAxis("left").setTicks([ticks])
        self.plot.getPlotItem().setXRange(0, minutes[-1], padding=0)
        self.plot.getPlotItem().setYRange(-0.1, 1.1, padding=0)
        apply_colors(self.plot)


class FrontLineTab(QWidget):
    def __init__(self) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        note = QLabel(
            "Front lines are estimated from where orders were sent, not from where units were. "
            "Scouting and air orders are counted too, so the estimate is rough.",
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        self.territory = TerritoryMap()
        self.tug_of_war = TugOfWar()
        self.views = QTabWidget()
        self.views.addTab(self.territory, "Territory")
        self.views.addTab(self.tug_of_war, "Tug of war")

        self.player_filter = PlayerFilterPanel()
        self.player_filter.changed.connect(self.update_filters)
        roles = QWidget()
        roles.setObjectName("overview_widget")
        roles_layout = QVBoxLayout(roles)
        roles_layout.addWidget(QLabel("Count orders given to:"))
        self.role_checkboxes: dict[UnitRole, QCheckBox] = {}
        for label, role in ROLE_CHOICES.items():
            checkbox = QCheckBox(label)
            checkbox.setChecked(bool(role & DEFAULT_ROLES))
            checkbox.toggled.connect(self.update_filters)
            roles_layout.addWidget(checkbox)
            self.role_checkboxes[role] = checkbox
        roles_layout.addStretch()
        self.player_filter.addTab(roles, "Orders")
        content = QHBoxLayout()
        content.addWidget(self.views, 1)
        content.addWidget(self.player_filter)
        layout.addLayout(content)

    def initialize(self, replay: ReplayParser) -> None:
        teams = [
            [army for army in team if army in replay.commands] for team in replay.teams.values()
        ]
        teams = [team for team in teams if team]
        self.player_filter.set_players(replay, teams)
        self.set_filters()
        self.territory.set_replay(replay, teams)
        self.territory.set_map_background(replay)
        self.tug_of_war.set_replay(replay, teams)

    def set_map_background(self, replay: ReplayParser) -> None:
        self.territory.set_map_background(replay)

    def set_filters(self) -> None:
        roles = UnitRole(0)
        for role, checkbox in self.role_checkboxes.items():
            if checkbox.isChecked():
                roles |= role
        for view in (self.territory, self.tug_of_war):
            view.visible = self.player_filter.visible()
            view.roles = roles

    def update_filters(self) -> None:
        self.set_filters()
        self.territory.redraw()
        self.tug_of_war.redraw()
