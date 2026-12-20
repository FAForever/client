import os
import sys
from collections.abc import Sequence

from PyQt6.QtCore import QRectF
from PyQt6.QtCore import Qt
from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QColor
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QCheckBox
from PyQt6.QtWidgets import QDoubleSpinBox
from PyQt6.QtWidgets import QFormLayout
from PyQt6.QtWidgets import QGraphicsPixmapItem
from PyQt6.QtWidgets import QHBoxLayout
from PyQt6.QtWidgets import QLabel
from PyQt6.QtWidgets import QPushButton
from PyQt6.QtWidgets import QSizePolicy
from PyQt6.QtWidgets import QSlider
from PyQt6.QtWidgets import QSpinBox
from PyQt6.QtWidgets import QStackedWidget
from PyQt6.QtWidgets import QTabWidget
from PyQt6.QtWidgets import QVBoxLayout
from PyQt6.QtWidgets import QWidget
lazy import numpy as np
lazy import pyqtgraph as pg

from src.config import Settings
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
SETTINGS = "replaycard.frontline"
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
    reach: float,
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
    # a front has the share `reach` of its team's orders behind it, away from the other base
    for team, quantile in ((0, reach), (1, 1 - reach)):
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
        self.front_line = pg.ImageItem()
        self.viewbox.addItem(self.front_line)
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
        self.smoothing = 2.5
        self.min_activity = 0.1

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
        territory, front_line = self.territory_images(selected)
        for item, image in ((self.territory, territory), (self.front_line, front_line)):
            item.setImage(image, autoLevels=False)
            item.setRect(QRectF(0, 0, *self.map_size))
        shown = selected if self.show_orders.isChecked() else []
        self.orders.setData(
            pos=[(x, y) for x, y, _ in shown],
            brush=[pg.mkBrush(self.colors[team]) for _, _, team in shown],
        )

    def territory_images(
        self,
        selected: list[tuple[float, float, int]],
    ) -> tuple[np.ndarray, np.ndarray]:
        width, height = self.map_size
        image = np.zeros((GRID, GRID, 4), dtype=np.ubyte)
        front_line = np.zeros((GRID, GRID, 4), dtype=np.ubyte)
        if not selected or not self.colors:
            return image, front_line

        densities = np.zeros((len(self.colors), GRID, GRID))
        for team in range(len(self.colors)):
            xs = [x for x, _, owner in selected if owner == team]
            ys = [y for _, y, owner in selected if owner == team]
            if xs:
                counts, _, _ = np.histogram2d(xs, ys, bins=GRID, range=[[0, width], [0, height]])
                densities[team] = gaussian_filter(counts, self.smoothing)

        total = densities.sum(axis=0)
        scale = np.percentile(total[total > 0], 90)
        # lone orders, such as a scout's, don't claim an area
        claimed = total >= self.min_activity * scale
        leader = densities.argmax(axis=0)

        palette = np.array([[color.red(), color.green(), color.blue()] for color in self.colors])
        image[..., :3] = palette[leader]
        image[..., 3] = np.where(claimed, np.clip(total / scale, 0.35, 1) * 255, 0)

        # the front line is where neighbouring claimed areas are led by different teams
        border = np.zeros((GRID, GRID), dtype=bool)
        border[1:] |= (leader[1:] != leader[:-1]) & claimed[1:] & claimed[:-1]
        border[:, 1:] |= (leader[:, 1:] != leader[:, :-1]) & claimed[:, 1:] & claimed[:, :-1]
        front_line[border] = (255, 255, 255, 230)
        return image, front_line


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
        self.reach = 0.75

    def set_replay(self, replay: ReplayParser, teams: list[list[int]]) -> None:
        self.replay = replay
        self.teams = teams
        self.redraw()

    def redraw(self) -> None:
        self.plot.clear()
        teams = [[army for army in team if army in self.visible] for team in self.teams]
        points = [point for point in self.replay.pts if point[4] in self.visible]
        window = self.window.value() * 600
        result = tug_of_war(points, teams, self.replay.ticks, window, self.roles, self.reach)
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


def explain(form: QFormLayout, control: QWidget, text: str) -> None:
    tooltip = f"<p>{text}</p>"
    control.setToolTip(tooltip)
    if (label := form.labelForField(control)) is not None:
        label.setToolTip(tooltip)


def percent_slider() -> QSlider:
    slider = QSlider(Qt.Orientation.Horizontal)
    slider.setRange(0, 100)
    return slider


def saved[T: QCheckBox | QSlider | QSpinBox | QDoubleSpinBox](
    control: T,
    key: str,
    default: bool | int | float,
) -> T:
    name = f"{SETTINGS}/{key}"
    if isinstance(control, QCheckBox):
        control.setChecked(Settings.get(name, default, type=bool))
        control.toggled.connect(lambda value: Settings.set(name, value))
    else:
        control.setValue(Settings.get(name, default, type=type(default)))
        control.valueChanged.connect(lambda value: Settings.set(name, value))
    return control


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
        view = self.view_settings()
        view.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.apply_view_settings()

        side = QVBoxLayout()
        side.addWidget(self.player_filter, 1)
        side.addWidget(view)
        content = QHBoxLayout()
        content.addWidget(self.views, 1)
        content.addLayout(side)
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

    def view_settings(self) -> QWidget:
        page = QWidget()
        page.setObjectName("overview_widget")
        form = QFormLayout(page)

        form.addRow(QLabel("<b>Territory</b>"))
        self.map_layer = saved(QCheckBox("Map layer"), "map_layer", True)
        form.addRow(self.map_layer)
        self.map_opacity = saved(percent_slider(), "map_opacity", 60)
        form.addRow("Map opacity", self.map_opacity)
        self.territory_opacity = saved(percent_slider(), "territory_opacity", 60)
        form.addRow("Territory opacity", self.territory_opacity)
        self.smoothing = QDoubleSpinBox()
        self.smoothing.setRange(0.5, 10)
        self.smoothing.setSingleStep(0.5)
        form.addRow("Smoothing", saved(self.smoothing, "smoothing", 2.5))
        explain(
            form, self.smoothing,
            "Each order is spread over the area around it, measured in 1/128 of the map. "
            "With higher values nearby orders are blended into larger, smoother areas, "
            "with lower values the areas stay small and detailed.",
        )
        self.min_activity = QSpinBox()
        self.min_activity.setRange(1, 50)
        self.min_activity.setSuffix(" %")
        form.addRow("Minimum activity", saved(self.min_activity, "min_activity", 10))
        explain(
            form, self.min_activity,
            "An area is claimed by a team only when its activity reaches this share of the "
            "busiest areas. With higher values areas with just a few orders, such as scouting, "
            "are left out, with lower values more of the map is coloured.",
        )
        self.borders = saved(QCheckBox("Front line"), "borders", True)
        form.addRow(self.borders)

        form.addRow(QLabel("<b>Tug of war</b>"))
        self.reach = QSpinBox()
        self.reach.setRange(50, 95)
        self.reach.setSuffix(" %")
        form.addRow("Reach", saved(self.reach, "reach", 75))
        explain(
            form, self.reach,
            "A team's front is placed where this share of its orders lies behind it, towards its "
            "own base. With higher values the front follows the team's furthest orders, with "
            "50 % it follows the median, which is the least moved by single scouting orders.",
        )

        for checkbox in (self.map_layer, self.borders):
            checkbox.toggled.connect(self.apply_view_settings)
        for control in (
            self.map_opacity, self.territory_opacity, self.smoothing,
            self.min_activity, self.reach,
        ):
            control.valueChanged.connect(self.apply_view_settings)
        for control in (self.smoothing, self.min_activity):
            control.valueChanged.connect(self.territory.redraw)
        self.reach.valueChanged.connect(self.tug_of_war.redraw)
        return page

    def apply_view_settings(self) -> None:
        territory = self.territory
        territory.background.setVisible(self.map_layer.isChecked())
        self.map_opacity.setEnabled(self.map_layer.isChecked())
        territory.background.setOpacity(self.map_opacity.value() / 100)
        territory.territory.setOpacity(self.territory_opacity.value() / 100)
        territory.smoothing = self.smoothing.value()
        territory.min_activity = self.min_activity.value() / 100
        territory.front_line.setVisible(self.borders.isChecked())
        self.tug_of_war.reach = self.reach.value() / 100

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
