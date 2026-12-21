import math
import os
import sys
from collections import Counter
from functools import partial
from typing import NamedTuple
from typing import Self

from PyQt6.QtCore import QSize
from PyQt6.QtCore import Qt
from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QPixmap
from PyQt6.QtGui import QTransform
from PyQt6.QtWidgets import QCheckBox
from PyQt6.QtWidgets import QDoubleSpinBox
from PyQt6.QtWidgets import QGridLayout
from PyQt6.QtWidgets import QHBoxLayout
from PyQt6.QtWidgets import QLabel
from PyQt6.QtWidgets import QPushButton
from PyQt6.QtWidgets import QScrollArea
from PyQt6.QtWidgets import QSlider
from PyQt6.QtWidgets import QSpinBox
from PyQt6.QtWidgets import QTabWidget
from PyQt6.QtWidgets import QVBoxLayout
from PyQt6.QtWidgets import QWidget
lazy import pyqtgraph as pg

from src.config import Settings
from src.fa.maps import folderForMap
from src.fa.maps_.map_utils import get_scmap_file
from src.fa.maps_.preview import create_large_preview
from src.fa.maps_.props import read_map_props
from src.qt.utils import block_signals
from src.replays.replaydetails.helpers import ping_description
from src.replays.replaydetails.helpers import seconds_to_human
from src.replays.replaydetails.rangeslider import RangeSlider
from src.replays.replaydetails.replayformat import EUnitCommandType
from src.replays.replaydetails.replayformat import UnitRole
from src.replays.replaydetails.replayformat import cmdTypeToString
from src.replays.replaydetails.replayreader import ReplayParser
from src.replays.replaydetails.types import OrderPoint
from src.replays.replaydetails.utils import army_color

if getattr(sys, "frozen", False):
    lazy from scipy_ndimage.ndimage._filters import gaussian_filter
else:
    lazy from scipy.ndimage import gaussian_filter


ROLE_CHOICES = {
    "Army": UnitRole.ARMY,
    "Engineers": UnitRole.ENGINEER,
    "Factories and structures": UnitRole.FACTORY | UnitRole.STRUCTURE,
    "Factory rally points": UnitRole.RALLY,
}
ALL_ROLES = ~UnitRole(0)

PING_SYMBOLS = {
    "Attack": "crosshair",
    "Alert": "t1",
    "Move": "o",
    "Marker": "d",
    "nuke": "star",
}
LAUNCH_TARGETS = {
    EUnitCommandType.Nuke.value: ("Nuke launch", "p"),
    EUnitCommandType.Tactical.value: ("Tactical missile launch", "x"),
}


def create_colorbar_hist() -> pg.HistogramLUTWidget:
    hist = pg.HistogramLUTWidget()
    cmap_name = Settings.get("replaycard.heatmap/colormap", "preset-gradient:flame")
    if cmap_name.startswith("preset-gradient"):
        hist.item.gradient.loadPreset(cmap_name.split(":")[1])
    elif cmap_name:
        cmap = pg.colormap.get(cmap_name)
        hist.item.gradient.setColorMap(cmap)
        hist.item.gradient.showTicks(False)
    hist.item.gradient.menu.sigColorMapTriggered.connect(
        lambda colormap: Settings.set("replaycard.heatmap/colormap", colormap.name),
    )
    return hist


class HeatmapProperties(NamedTuple):
    width: int = 1024
    height: int = 1024

    def size(self) -> QSize:
        return QSize(self.width, self.height)

    def get_scale(self) -> int:
        """Relative size to the standard 256x256 dds pixmap"""
        return (self.height) // 256

    def resize(self, newsize: QSize) -> Self:
        return self._replace(width=newsize.width(), height=newsize.height())

    def smaller_than(self, size: QSize) -> bool:
        return max(self.width, self.height) < max(size.width(), size.height())


class Heatmap(QWidget):
    def __init__(self) -> None:
        QWidget.__init__(self)
        self.viewbox = pg.ViewBox()
        self.heatmap = pg.ImageItem()
        self.viewbox.addItem(self.heatmap)

        _graphics_layout = QGridLayout()
        _graphics_layout.setSpacing(6)
        _graphics_view = pg.GraphicsView()
        _graphics_view.setCentralItem(self.viewbox)

        _graphics_layout.addWidget(_graphics_view, 0, 0, 7, 1)

        self.hist = create_colorbar_hist()
        self.hist.setImageItem(self.heatmap)
        _graphics_layout.addWidget(self.hist, 0, 1)

        self.filter_tab_widget = QTabWidget()
        self.filter_tab_widget.setMaximumWidth(270)

        self.commands_scroll_area = QScrollArea()
        self.commands_scroll_area.setWidgetResizable(True)
        self.commands_scroll_area.setContentsMargins(0, 0, 0, 0)

        self.commands_tab = QWidget()
        self.commands_tab.setObjectName("overview_widget")
        commands_layout = QVBoxLayout(self.commands_tab)

        self.commands_scroll_area.setWidget(self.commands_tab)

        self.visible_commands = Settings.get(
            "replaycard.heatmap/visible_commands",
            default=[1] * len(cmdTypeToString),
            type=list,
        )

        self.all_cmds_checkbox = QCheckBox("Select All")
        self.all_cmds_checkbox.setChecked(all(self.visible_commands))
        self.all_cmds_checkbox.checkStateChanged.connect(self.on_select_all_cmds)

        commands_layout.addWidget(self.all_cmds_checkbox)
        commands_layout.addSpacing(6)

        self.cmds_checkboxes: dict[str, QCheckBox] = {}
        for index, cmd_type in enumerate(cmdTypeToString):
            if index == 0:
                continue
            checkbox = QCheckBox(cmd_type)
            checkbox.setObjectName(str(index))
            checkbox.setChecked(bool(self.visible_commands[index]))
            self.cmds_checkboxes[cmd_type] = checkbox
            checkbox.checkStateChanged.connect(partial(self.on_cmd_type_changed, box=checkbox))
        for _, box in sorted(self.cmds_checkboxes.items()):
            commands_layout.addWidget(box)

        self.players_scroll_area = QScrollArea()
        self.players_scroll_area.setWidgetResizable(True)
        self.players_scroll_area.setContentsMargins(0, 0, 0, 0)

        self.players_tab = QWidget()
        self.players_tab.setObjectName("overview_widget")
        players_layout = QVBoxLayout(self.players_tab)

        self.players_scroll_area.setWidget(self.players_tab)

        self.visible_players = [1] * 16

        self.all_players_checkbox = QCheckBox("Select All")
        self.all_players_checkbox.checkStateChanged.connect(self.on_select_all_players)

        players_layout.addWidget(self.all_players_checkbox)
        players_layout.addSpacing(6)

        self.players_checkboxes: dict[int, QCheckBox] = {}
        for i in range(16):
            checkbox = QCheckBox(str(i))
            checkbox.setObjectName(str(i))
            checkbox.setChecked(True)
            self.players_checkboxes[i] = checkbox
            checkbox.checkStateChanged.connect(partial(self.on_player_changed, box=checkbox))
            players_layout.addWidget(checkbox)
        players_layout.addStretch()

        self.pings_tab = QWidget()
        self.pings_tab.setObjectName("overview_widget")
        pings_layout = QVBoxLayout(self.pings_tab)

        hidden_pings = Settings.get_list("replaycard.heatmap/hidden_pings", default=[])
        self.ping_checkboxes: dict[str, QCheckBox] = {}
        for kind in PING_SYMBOLS:
            checkbox = QCheckBox(kind.capitalize())
            checkbox.setChecked(kind not in hidden_pings)
            checkbox.checkStateChanged.connect(self.update_pings)
            self.ping_checkboxes[kind] = checkbox
            pings_layout.addWidget(checkbox)
        pings_layout.addSpacing(6)
        pings_layout.addWidget(QLabel("Launch targets:"))
        for kind, _ in LAUNCH_TARGETS.values():
            checkbox = QCheckBox(kind)
            checkbox.setChecked(kind not in hidden_pings)
            checkbox.checkStateChanged.connect(self.update_pings)
            self.ping_checkboxes[kind] = checkbox
            pings_layout.addWidget(checkbox)
        pings_layout.addSpacing(6)
        pings_layout.addWidget(QLabel("Map drawings shared with allies:"))
        self.drawings_checkbox = QCheckBox("Drawings")
        self.drawings_checkbox.setChecked(
            Settings.get("replaycard.heatmap/show_drawings", default=True, type=bool),
        )
        self.drawings_checkbox.checkStateChanged.connect(self.update_drawings)
        pings_layout.addWidget(self.drawings_checkbox)
        pings_layout.addStretch()

        self.reclaim_tab = QWidget()
        self.reclaim_tab.setObjectName("overview_widget")
        reclaim_layout = QVBoxLayout(self.reclaim_tab)
        self.reclaim_checkbox = QCheckBox("Reclaimed props")
        self.reclaim_checkbox.setChecked(
            Settings.get("replaycard.heatmap/show_reclaims", default=True, type=bool),
        )
        self.reclaim_checkbox.checkStateChanged.connect(self.update_reclaims)
        reclaim_layout.addWidget(self.reclaim_checkbox)
        self.reclaim_status = QLabel()
        self.reclaim_status.setWordWrap(True)
        reclaim_layout.addWidget(self.reclaim_status)
        reclaim_layout.addStretch()

        self.units_tab = QWidget()
        self.units_tab.setObjectName("overview_widget")
        units_layout = QVBoxLayout(self.units_tab)
        units_layout.addWidget(QLabel("Show orders given to:"))
        self.visible_roles = UnitRole(
            Settings.get("replaycard.heatmap/visible_roles", default=int(ALL_ROLES), type=int),
        )
        self.role_checkboxes: dict[UnitRole, QCheckBox] = {}
        for label, role in ROLE_CHOICES.items():
            checkbox = QCheckBox(label)
            checkbox.setChecked(bool(role & self.visible_roles))
            checkbox.checkStateChanged.connect(self.on_roles_changed)
            self.role_checkboxes[role] = checkbox
            units_layout.addWidget(checkbox)
        units_layout.addStretch()

        self.filter_tab_widget.addTab(self.players_scroll_area, "Players")
        self.filter_tab_widget.addTab(self.commands_scroll_area, "Commands")
        self.filter_tab_widget.addTab(self.units_tab, "Units")
        self.filter_tab_widget.addTab(self.pings_tab, "Pings")
        self.filter_tab_widget.addTab(self.reclaim_tab, "Reclaim")

        _graphics_layout.addWidget(self.filter_tab_widget, 0, 2)

        self.foreground_control = QCheckBox("Foreground (map layer)")
        show_foreground = Settings.get("replaycard.heatmap/foreground", True, type=bool)
        self.foreground_control.setChecked(show_foreground)
        self.foreground_control.checkStateChanged.connect(self.on_foreground_checked)
        _graphics_layout.addWidget(self.foreground_control, 1, 2)

        _graphics_layout.addWidget(QLabel("Foreground opacity: "), 2, 2)

        foreground_opacity_layout = QHBoxLayout()

        self.opacity_spin_box = QDoubleSpinBox()
        self.opacity_spin_box.setMinimum(0)
        self.opacity_spin_box.setMaximum(1)
        self.opacity_spin_box.setSingleStep(0.01)
        self.opacity_spin_box.setMaximumWidth(50)
        opacity = Settings.get("replaycard.heatmap/foreground_opacity", 20, type=int)
        self.opacity_spin_box.setValue(opacity / 100)
        self.opacity_spin_box.valueChanged.connect(self.on_spinbox_opacity_changed)
        self.opacity_spin_box.setEnabled(show_foreground)

        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setMinimum(0)
        self.opacity_slider.setMaximum(100)
        self.opacity_slider.setValue(opacity)
        self.opacity_slider.setMaximumWidth(194)
        self.opacity_slider.valueChanged.connect(self.on_opacity_slider_changed)
        self.opacity_slider.setEnabled(show_foreground)
        foreground_opacity_layout.addWidget(self.opacity_slider, 3)
        foreground_opacity_layout.addWidget(self.opacity_spin_box)
        foreground_opacity_layout.setContentsMargins(0, 0, 0, 0)
        _graphics_layout.addLayout(foreground_opacity_layout, 3, 2)

        self.foreground_image = pg.QtWidgets.QGraphicsPixmapItem()
        self.foreground_image.setZValue(1)
        self.foreground_image.setOpacity(self.opacity_spin_box.value())
        visible = Settings.get("replaycard.heatmap/foreground", default=True, type=bool)
        self.foreground_image.setVisible(visible)
        self.rotate_transform = QTransform().scale(1, -1)
        self.viewbox.addItem(self.foreground_image)

        self.pings_scatter = pg.ScatterPlotItem(
            size=14, hoverable=True, tip=lambda x, y, data: data,
        )
        self.pings_scatter.setZValue(2)
        self.viewbox.addItem(self.pings_scatter)

        self.reclaim_scatter = pg.ScatterPlotItem(
            size=7, symbol="s", hoverable=True, tip=lambda x, y, data: data,
        )
        self.reclaim_scatter.setZValue(2)
        self.viewbox.addItem(self.reclaim_scatter)

        self.smooth_check_box = QCheckBox("Smoothing")
        smoothing = Settings.get("replaycard.heatmap/smoothing", True, type=bool)
        self.smooth_check_box.setChecked(smoothing)
        self.smooth_check_box.checkStateChanged.connect(self.generate_new_heatmap)
        self.smooth_check_box.checkStateChanged.connect(
            lambda state: Settings.set(
                "replaycard.heatmap/smoothing",
                state == Qt.CheckState.Checked,
            ),
        )
        _graphics_layout.addWidget(self.smooth_check_box, 1, 1)

        debounce_layout = QHBoxLayout()

        self.debounce_check_box = QCheckBox("Debounce:")
        debounce_tooltip = "Delay between selecting time range and applying smoothing"
        self.debounce_check_box.setToolTip(debounce_tooltip)
        debounce = Settings.get("replaycard.heatmap/debounce", True, type=bool)
        self.debounce_check_box.setChecked(debounce)
        self.debounce_check_box.checkStateChanged.connect(
            lambda state: Settings.set(
                "replaycard.heatmap/debounce",
                state == Qt.CheckState.Checked,
            ),
        )

        self.debounce_spin_box = QSpinBox()
        self.debounce_spin_box.setMinimum(0)
        self.debounce_spin_box.setMaximum(1000)
        debounce_time_ms = Settings.get("replaycard.heatmap/debounce_time_ms", 100, type=int)
        self.debounce_spin_box.setValue(debounce_time_ms)
        self.debounce_spin_box.setSuffix(" ms")
        self.debounce_spin_box.valueChanged.connect(
            lambda value: Settings.set("replaycard.heatmap/debounce_time_ms", value),
        )

        debounce_layout.addWidget(self.debounce_check_box)
        debounce_layout.addWidget(self.debounce_spin_box)
        _graphics_layout.addItem(debounce_layout, 2, 1)

        self.debounce_timer = QTimer()
        self.debounce_timer.setSingleShot(True)
        self.debounce_timer.timeout.connect(self.generate_new_heatmap)

        sigma_layout = QHBoxLayout()
        self.x_sigma = QSpinBox()
        self.x_sigma.setObjectName("x_sigma")
        self.y_sigma = QSpinBox()
        self.y_sigma.setObjectName("y_sigma")

        kernel_settings = (self.x_sigma, self.y_sigma)
        for setting in kernel_settings:
            name = setting.objectName()
            setting.setMinimum(0)
            setting.setMaximum(100)
            setting.setPrefix(f"{name.split('_')[0]}: ")
            setting.setValue(Settings.get(f"replaycard.heatmap/{name}", 2, type=int))
            sigma_layout.addWidget(setting)
        self.x_sigma.valueChanged.connect(
            lambda value: Settings.set("replaycard.heatmap/x_sigma", value),
        )
        self.y_sigma.valueChanged.connect(
            lambda value: Settings.set("replaycard.heatmap/y_sigma", value),
        )

        self.regen_button = QPushButton("Regenerate heatmap")
        self.regen_button.clicked.connect(self.generate_new_heatmap)

        _graphics_layout.addWidget(QLabel("Standard deviation for Gaussian kernel:"), 4, 1)
        _graphics_layout.addItem(sigma_layout, 5, 1)
        _graphics_layout.addWidget(self.regen_button, 6, 1)

        self.heatmapRangeSlider = RangeSlider()
        self.heatmapRangeSlider.set_page_step(1000)
        self.heatmapRangeSlider.setOrientation(Qt.Orientation.Horizontal)
        self.heatmapRangeSlider.sliderMoved.connect(self.debounce)
        self.heatmapSliderText = QLabel()
        self.heatmapSliderText.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.heatmapSliderText.setMaximumHeight(12)

        heatmapTabLayout = QVBoxLayout()

        heatmapTabLayout.addItem(_graphics_layout)
        heatmapTabLayout.addWidget(self.heatmapRangeSlider)
        heatmapTabLayout.addWidget(self.heatmapSliderText)

        self.setLayout(heatmapTabLayout)
        self.heatmap_properties = HeatmapProperties()

        self.pts_norm = []
        self.pings: list[tuple[int, str, int, dict]] = []
        self.reclaims: list[tuple[int, int, dict]] = []
        self.drawings: list[tuple[int, int, list[float], list[float]]] = []
        self.drawing_lines: dict[int, pg.PlotDataItem] = {}

    def initialize(self, replay: ReplayParser) -> None:
        self.set_pts(replay)
        self.set_pings(replay)
        self.set_drawings(replay)
        self.setup_players_filter(replay)
        self.create_heatmap(replay.ticks)
        self.set_map_foreground(replay)

    def setup_players_filter(self, replay: ReplayParser) -> None:
        self.all_players_checkbox.setChecked(True)
        for index, checkbox in self.players_checkboxes.items():
            try:
                checkbox.setText(replay.players[index])
                checkbox.show()
            except KeyError:
                checkbox.hide()

    def on_cmd_type_changed(self, state: Qt.CheckState, box: QCheckBox) -> None:
        show = state == Qt.CheckState.Checked
        self.visible_commands[int(box.objectName())] = show
        if not show:
            with block_signals(self.all_cmds_checkbox) as b:
                b.setChecked(False)
        self.generate_new_heatmap()

    def on_select_all_cmds(self, state: Qt.CheckState) -> None:
        show = state == Qt.CheckState.Checked
        for box in self.cmds_checkboxes.values():
            with block_signals(box) as b:
                b.setChecked(show)
                self.visible_commands[int(b.objectName())] = show
        self.generate_new_heatmap()

    def on_player_changed(self, state: Qt.CheckState, box: QCheckBox) -> None:
        show = state == Qt.CheckState.Checked
        self.visible_players[int(box.objectName())] = show
        if not show:
            with block_signals(self.all_players_checkbox) as b:
                b.setChecked(False)
        self.generate_new_heatmap()

    def on_roles_changed(self) -> None:
        self.visible_roles = UnitRole(0)
        for role, checkbox in self.role_checkboxes.items():
            if checkbox.isChecked():
                self.visible_roles |= role
        self.generate_new_heatmap()

    def on_select_all_players(self, state: Qt.CheckState) -> None:
        show = state == Qt.CheckState.Checked
        for box in self.players_checkboxes.values():
            with block_signals(box) as b:
                b.setChecked(show)
                self.visible_players[int(b.objectName())] = show
        self.generate_new_heatmap()

    def save_settings(self) -> None:
        with Settings.group("replaycard.heatmap") as group:
            group.setValue("foreground", self.foreground_control.isChecked())
            group.setValue("foreground_opacity", self.opacity_slider.value())
            group.setValue("visible_commands", self.visible_commands)
            group.setValue("visible_roles", int(self.visible_roles))
            group.setValue(
                "hidden_pings",
                [kind for kind, box in self.ping_checkboxes.items() if not box.isChecked()],
            )
            group.setValue("show_reclaims", self.reclaim_checkbox.isChecked())
            group.setValue("show_drawings", self.drawings_checkbox.isChecked())

    def on_foreground_checked(self, state: Qt.CheckState) -> None:
        show = state == Qt.CheckState.Checked
        self.foreground_image.setVisible(show)
        self.opacity_spin_box.setEnabled(show)
        self.opacity_slider.setEnabled(show)

    def on_spinbox_opacity_changed(self, value: float) -> None:
        self.foreground_image.setOpacity(value)
        with block_signals(self.opacity_slider) as slider:
            slider.setValue(int(value * 100))

    def on_opacity_slider_changed(self, value: int) -> None:
        self.foreground_image.setOpacity(value / 100)
        with block_signals(self.opacity_spin_box) as box:
            box.setValue(value / 100)

    def generate_new_heatmap(self) -> None:
        self.update_pings()
        self.update_reclaims()
        self.update_drawings()
        if len(self.pts_norm) == 0:
            return

        lowtick = self.heatmapRangeSlider.low()
        hightick = self.heatmapRangeSlider.high()
        filtered_pts = self.filter_points(lowtick, hightick)
        img = self.make_image_data(filtered_pts)

        if self.smooth_check_box.isChecked() and not self.debounce_timer.isActive():
            img = gaussian_filter(img, (self.x_sigma.value(), self.y_sigma.value()))
            self.heatmap.setImage(img)
        else:
            mx = max(filtered_pts.values() or [255])
            self.heatmap.setImage(img, levels=[0, mx])

        self.heatmapSliderText.setText(
            f"{seconds_to_human(lowtick // 10)}"
            f"({lowtick})"
            f"{seconds_to_human(hightick // 10)}"
            f"({hightick})",
        )

    def debounce(self) -> None:
        self.generate_new_heatmap()
        if self.debounce_check_box.isChecked():
            self.debounce_timer.start(self.debounce_spin_box.value())

    def set_pts(self, replay: ReplayParser) -> None:
        map_size = replay.map_pixel_size()
        if self.heatmap_properties.smaller_than(map_size):
            self.heatmap_properties = self.heatmap_properties.resize(map_size)
        self.pts_norm = self.points_normalized(replay.pts, map_size.width(), map_size.height())
        max_sigma = (len(replay.pts) + 1) // 6
        with block_signals(self.x_sigma) as x, block_signals(self.y_sigma) as y:
            x.setMaximum(max_sigma)
            y.setMaximum(max_sigma)

    def set_pings(self, replay: ReplayParser) -> None:
        map_size = replay.map_pixel_size()
        w = self.heatmap_properties.width - 1
        h = self.heatmap_properties.height - 1
        kinds = Counter()
        self.pings = []
        for ping in replay.pings:
            if ping["kind"] not in PING_SYMBOLS:
                continue
            kinds[ping["kind"]] += 1
            army = replay.army[ping["army"]]
            time = seconds_to_human(ping["tick"] // 10)
            spot = {
                "pos": (ping["x"] / map_size.width() * w, (1 - ping["y"] / map_size.height()) * h),
                "symbol": PING_SYMBOLS[ping["kind"]],
                "brush": pg.mkBrush(army_color(army)),
                "pen": pg.mkPen("w"),
                "data": f"{time} {army['PlayerName']}: {ping_description(ping)}",
            }
            self.pings.append((ping["tick"], ping["kind"], ping["army"], spot))
        for tick, x, y, cmd_type, source, _ in replay.pts:
            if (target := LAUNCH_TARGETS.get(cmd_type)) is None or source not in replay.army:
                continue
            kind, symbol = target
            kinds[kind] += 1
            army = replay.army[source]
            spot = {
                "pos": (x / map_size.width() * w, (1 - y / map_size.height()) * h),
                "symbol": symbol,
                "size": 18,
                "brush": pg.mkBrush(army_color(army)),
                "pen": pg.mkPen("w"),
                "data": f"{seconds_to_human(tick // 10)} {army['PlayerName']}: {kind} ordered",
            }
            self.pings.append((tick, kind, source, spot))
        for kind, checkbox in self.ping_checkboxes.items():
            checkbox.setText(f"{kind.capitalize()} ({kinds[kind]})")

    def update_pings(self) -> None:
        low, high = self.heatmapRangeSlider.low(), self.heatmapRangeSlider.high()
        self.pings_scatter.setData(
            spots=[
                spot
                for tick, kind, army, spot in self.pings
                if (
                    self.ping_checkboxes[kind].isChecked()
                    and (army >= len(self.visible_players) or self.visible_players[army])
                    and low < tick < high
                )
            ],
        )

    def points_normalized(
            self,
            pts: list[OrderPoint],
            max_x: float,
            max_y: float,
    ) -> list[tuple[int, int, int, int, int, int]]:
        pts.sort(key=lambda elem: elem[0])

        w = self.heatmap_properties.width - 1
        h = self.heatmap_properties.height - 1

        return [
            (
                tick,
                # minmaxing, because negative values were spotted (maybe offmapping)
                # example replay: 25037207
                min(max(0, round((x / max_x) * w)), w),
                min(max(0, round((1 - (y / max_y)) * h)), h),
                cmd_type,
                source,
                roles,
            )
            for tick, x, y, cmd_type, source, roles in pts
        ]

    def create_heatmap(self, ticks: int) -> None:
        self.heatmapRangeSlider.setMinimum(0)
        self.heatmapRangeSlider.setMaximum(ticks)
        self.heatmapRangeSlider.setLow(0)
        self.heatmapRangeSlider.setHigh(ticks)
        self.generate_new_heatmap()

    def set_map_foreground(self, replay: ReplayParser) -> None:
        folder = folderForMap(replay.map_folder_name())
        if folder is None or not os.path.exists(folder):
            self.foreground_image.setPixmap(QPixmap())
            self.set_reclaims(replay, None)
            return
        self.set_reclaims(replay, get_scmap_file(folder))
        scale = self.heatmap_properties.get_scale()
        pixmap = create_large_preview(folder, scale=scale).scaled(
            self.heatmap_properties.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.foreground_image.setPixmap(pixmap.transformed(self.rotate_transform))

    def set_drawings(self, replay: ReplayParser) -> None:
        for line in self.drawing_lines.values():
            self.viewbox.removeItem(line)
        self.drawing_lines = {}
        self.drawings = []

        map_size = replay.map_pixel_size()
        w = self.heatmap_properties.width - 1
        h = self.heatmap_properties.height - 1
        for drawing in replay.drawings:
            if (army := replay.army.get(drawing["source"])) is None:
                continue
            points = drawing["points"]
            xs = [x / map_size.width() * w for x in points[0::2]]
            ys = [(1 - z / map_size.height()) * h for z in points[1::2]]
            self.drawings.append((drawing["tick"], drawing["source"], xs, ys))
            if drawing["source"] not in self.drawing_lines:
                line = pg.PlotDataItem(pen=pg.mkPen(army_color(army), width=2), connect="finite")
                line.setZValue(2)
                self.viewbox.addItem(line)
                self.drawing_lines[drawing["source"]] = line
        self.drawings_checkbox.setText(f"Drawings ({len(self.drawings)})")
        self.update_drawings()

    def update_drawings(self) -> None:
        low, high = self.heatmapRangeSlider.low(), self.heatmapRangeSlider.high()
        lines: dict[int, tuple[list[float], list[float]]] = {
            source: ([], []) for source in self.drawing_lines
        }
        if self.drawings_checkbox.isChecked():
            for tick, source, xs, ys in self.drawings:
                visible = source >= len(self.visible_players) or self.visible_players[source]
                if visible and low < tick < high:
                    line_xs, line_ys = lines[source]
                    line_xs += [*xs, math.nan]
                    line_ys += [*ys, math.nan]
        for source, (xs, ys) in lines.items():
            self.drawing_lines[source].setData(xs, ys)

    def set_reclaims(self, replay: ReplayParser, scmap: str | None) -> None:
        self.reclaims = []
        props = None if scmap is None else read_map_props(scmap)
        if props is None:
            self.reclaim_status.setText("Shown once the map is downloaded.")
            self.update_reclaims()
            return

        map_size = replay.map_pixel_size()
        w = self.heatmap_properties.width - 1
        h = self.heatmap_properties.height - 1
        reclaimed = set()
        for reclaim in replay.reclaims:
            prop_id, source = reclaim["prop"], reclaim["source"]
            # props made during the game, such as wrecks, aren't in the map
            if prop_id >= len(props) or (prop_id, source) in reclaimed or source not in replay.army:
                continue
            reclaimed.add((prop_id, source))
            prop = props[prop_id]
            army = replay.army[source]
            name = os.path.basename(prop.blueprint).removesuffix(".bp")
            spot = {
                "pos": (prop.x / map_size.width() * w, (1 - prop.z / map_size.height()) * h),
                "brush": pg.mkBrush(army_color(army)),
                "pen": pg.mkPen("k"),
                "data": f"{seconds_to_human(reclaim['tick'] // 10)} {army['PlayerName']}: {name}",
            }
            self.reclaims.append((reclaim["tick"], source, spot))
        self.reclaim_status.setText(
            f"{len(self.reclaims)} props of the map were ordered to be reclaimed. "
            "Wrecks of units aren't shown.",
        )
        self.update_reclaims()

    def update_reclaims(self) -> None:
        low, high = self.heatmapRangeSlider.low(), self.heatmapRangeSlider.high()
        self.reclaim_scatter.setData(
            spots=[
                spot
                for tick, source, spot in self.reclaims
                if (
                    self.reclaim_checkbox.isChecked()
                    and (source >= len(self.visible_players) or self.visible_players[source])
                    and low < tick < high
                )
            ],
        )

    def make_image_data(self, pts: Counter[tuple[int, int]]) -> pg.numpy.ndarray:
        pixels = pg.numpy.zeros((self.heatmap_properties.width, self.heatmap_properties.height))
        for (x, y), count in pts.items():
            pixels[x][y] += count
        return pixels

    def filter_points(self, fromTick: int, toTick: int) -> Counter[tuple[int, int]]:
        all_roles = self.visible_roles == ALL_ROLES
        return Counter(
            (x, y)
            for (tick, x, y, cmd_type, source, roles) in self.pts_norm
            if (
                self.visible_commands[cmd_type]
                and self.visible_players[source]
                and fromTick < tick < toTick
                and (all_roles or roles & self.visible_roles)
            )
        )
