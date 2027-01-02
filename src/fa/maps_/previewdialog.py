import logging
import os
import struct
from collections.abc import Callable

from PyQt6.QtCore import QEvent
from PyQt6.QtCore import QObject
from PyQt6.QtCore import QPointF
from PyQt6.QtCore import Qt
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtGui import QPixmap
from PyQt6.QtGui import QWindow
from PyQt6.QtWidgets import QApplication
from PyQt6.QtWidgets import QCheckBox
from PyQt6.QtWidgets import QDialog
from PyQt6.QtWidgets import QHBoxLayout
from PyQt6.QtWidgets import QLabel
from PyQt6.QtWidgets import QMessageBox
from PyQt6.QtWidgets import QPushButton
from PyQt6.QtWidgets import QVBoxLayout
from PyQt6.QtWidgets import QWidget

from src import config
from src.fa.maps_._preview import parse_positions
from src.fa.maps_.heightmap import Terrain
from src.fa.maps_.heightmap import read_terrain
from src.fa.maps_.map_utils import get_save_file
from src.fa.maps_.map_utils import get_scmap_file
from src.fa.maps_.props import read_map_props
from src.fa.maps_.wrecks import Wreck
from src.fa.maps_.wrecks import read_map_wrecks
from src.util import THEME
lazy from src.fa.maps_.terraindetail import TerrainSource
lazy from src.fa.maps_.viewer3d import MapViewer3D
lazy from src.fa.maps_.viewer3d import map_markers

logger = logging.getLogger(__name__)

HILLSHADE_SETTING = "mapPreview/hillshade"
COORDINATES_SETTING = "mapPreview/coordinates"
FROM_WATER_SETTING = "mapPreview/heightsFromWater"
OPEN_3D_SETTING = "mapPreview/open3d"


def levels_text(height: float, water_elevation: float | None, from_water: bool) -> str:
    if water_elevation is None:
        return f"height {height:.1f}"
    depth = water_elevation - height
    if not from_water:
        return f"height {height:.1f}" + (f"   depth {depth:.1f}" if depth > 0 else "")
    if depth > 0:
        return f"depth {depth:.1f}"
    return f"height +{height - water_elevation:.1f}"


class MapPreviewDialog(QDialog):
    view_3d_closed = pyqtSignal()

    def __init__(
        self,
        render: Callable[..., QPixmap],
        mapdir: str | None,
        parent: QWidget | None = None,
        armies: dict[str, dict] | None = None,
    ) -> None:
        super().__init__(parent)
        self._render = render
        self._armies = armies
        mapdir = mapdir if mapdir and os.path.isdir(mapdir) else None
        self._scmap = get_scmap_file(mapdir) if mapdir else None
        self._savefile = get_save_file(mapdir) if mapdir else None
        self._terrain: Terrain | None = None
        self._terrain_read = False
        self._viewer: MapViewer3D | None = None
        self.setWindowTitle("Map Preview")
        layout = QVBoxLayout()
        layout.setContentsMargins(2, 2, 2, 2)
        self.preview_label = QLabel()
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.preview_label.setMouseTracking(True)
        self.preview_label.installEventFilter(self)
        layout.addWidget(self.preview_label)

        self.hillshade_checkbox = QCheckBox("Show terrain relief")
        self.hillshade_checkbox.setChecked(config.Settings.get(HILLSHADE_SETTING, True, type=bool))
        self.hillshade_checkbox.toggled.connect(self.on_hillshade_toggled)
        self.coordinates_checkbox = QCheckBox("Coordinates")
        self.coordinates_checkbox.setChecked(
            config.Settings.get(COORDINATES_SETTING, True, type=bool),
        )
        self.coordinates_checkbox.toggled.connect(self.on_coordinates_toggled)
        self.from_water_checkbox = QCheckBox("From water")
        self.from_water_checkbox.setChecked(
            config.Settings.get(FROM_WATER_SETTING, False, type=bool),
        )
        self.from_water_checkbox.toggled.connect(
            lambda checked: config.Settings.set(FROM_WATER_SETTING, checked),
        )
        self.readout_label = QLabel(self.preview_label)
        self.readout_label.setObjectName("mapReadout")
        self.readout_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.readout_label.hide()
        self.view_3d_button = QPushButton("3D view")
        self.view_3d_button.setToolTip(
            "To open it directly when clicking a map, see Options → Forged Alliance → Vaults",
        )
        self.view_3d_button.clicked.connect(self.show_3d_view)
        for widget in (self.coordinates_checkbox, self.from_water_checkbox, self.view_3d_button):
            widget.setVisible(self._scmap is not None)

        controls = QHBoxLayout()
        controls.addWidget(self.hillshade_checkbox)
        controls.addWidget(self.coordinates_checkbox)
        controls.addWidget(self.from_water_checkbox)
        controls.addStretch()
        controls.addWidget(self.view_3d_button)
        layout.addLayout(controls)
        self.setLayout(layout)
        self.setStyleSheet(THEME.stylesheet)
        self.finished.connect(self.close_3d_view)
        self.update_preview()
        self.on_coordinates_toggled(self.coordinates_checkbox.isChecked(), save=False)

    def update_preview(self) -> None:
        terrain = self.load_terrain() if self.hillshade_checkbox.isChecked() else None
        relief = terrain.heights if terrain is not None else None
        self.preview_label.setPixmap(self._render(relief=relief))

    def on_hillshade_toggled(self, checked: bool) -> None:
        config.Settings.set(HILLSHADE_SETTING, checked)
        self.update_preview()

    def load_terrain(self) -> Terrain | None:
        if not self._terrain_read and self._scmap is not None:
            self._terrain_read = True
            try:
                self._terrain = read_terrain(self._scmap)
            except (OSError, ValueError, struct.error) as e:
                logger.warning("Could not read terrain of %s: %s", self._scmap, e)
        return self._terrain

    def on_coordinates_toggled(self, checked: bool, *, save: bool = True) -> None:
        if save:
            config.Settings.set(COORDINATES_SETTING, checked)
        terrain = self.load_terrain() if checked else None
        has_water = terrain is not None and terrain.water_elevation is not None
        self.from_water_checkbox.setEnabled(has_water)
        self.show_readout("")
        cursor = Qt.CursorShape.CrossCursor if terrain is not None else Qt.CursorShape.ArrowCursor
        self.preview_label.setCursor(cursor)

    def eventFilter(self, watched: QObject | None, event: QEvent | None) -> bool:
        if watched is self.preview_label and event is not None:
            if event.type() == QEvent.Type.MouseMove:
                assert isinstance(event, QMouseEvent)
                self.show_readout(self.readout_at(event.position()))
            elif event.type() == QEvent.Type.Leave:
                self.show_readout("")
        return super().eventFilter(watched, event)

    def show_readout(self, text: str) -> None:
        self.readout_label.setText(text)
        self.readout_label.setVisible(bool(text))
        if text:
            self.readout_label.adjustSize()
            corner = self.preview_label.contentsRect().topLeft()
            preview_height = self.preview_label.pixmap().deviceIndependentSize().height()
            bottom = corner.y() + round(preview_height)
            self.readout_label.move(corner.x() + 6, bottom - self.readout_label.height() - 6)

    def readout_at(self, position: QPointF) -> str:
        pixmap = self.preview_label.pixmap()
        if not self.coordinates_checkbox.isChecked() or self._terrain is None or pixmap.isNull():
            return ""
        size = pixmap.deviceIndependentSize()
        offset = position - QPointF(self.preview_label.contentsRect().topLeft())
        u, v = offset.x() / size.width(), offset.y() / size.height()
        if not (0 <= u <= 1 and 0 <= v <= 1):
            return ""
        heights = self._terrain.heights
        x, z = u * (heights.shape[1] - 1), v * (heights.shape[0] - 1)
        height = float(heights[round(z), round(x)])
        water = self._terrain.water_elevation
        from_water = self.from_water_checkbox.isEnabled() and self.from_water_checkbox.isChecked()
        return f"x {x:.0f}   z {z:.0f}   {levels_text(height, water, from_water)}"

    def load_wrecks(self) -> list[Wreck]:
        if self._savefile is None:
            return []
        try:
            return read_map_wrecks(self._savefile)
        except (OSError, ValueError) as e:
            logger.warning("Could not read wrecks of %s: %s", self._savefile, e)
            return []

    def load_positions(self) -> dict[str, dict[str, QPointF]]:
        if self._savefile is None:
            return {}
        try:
            return parse_positions(self._savefile)
        except (OSError, ValueError) as e:
            logger.warning("Could not read markers of %s: %s", self._savefile, e)
            return {}

    def show_3d_view(self) -> None:
        if (error := self.open_3d_view(self.windowHandle())) is not None:
            QMessageBox.warning(self, "3D view", error)

    def open_3d_view(self, transient_parent: QWindow | None) -> str | None:
        if self._viewer is not None:
            self._viewer.show()
            self._viewer.raise_()
            return None
        if self._scmap is None or (terrain := self.load_terrain()) is None:
            return "Could not read this map's terrain."
        props = read_map_props(self._scmap)
        source = TerrainSource(self._scmap, terrain)
        markers = map_markers(self.load_positions(), self._armies, terrain.heights)
        viewer = MapViewer3D(
            terrain, source.preview, transient_parent, props, self.load_wrecks(), source, markers,
        )
        if not viewer.loaded():
            viewer.deleteLater()
            return "3D view is not available, see the log."
        viewer.closing.connect(self.release_3d_view)
        self._viewer = viewer
        viewer.show()
        return None

    def release_3d_view(self) -> None:
        if self._viewer is not None:
            self._viewer.deleteLater()
            self._viewer = None
            self.view_3d_closed.emit()

    def close_3d_view(self) -> None:
        if self._viewer is not None:
            self._viewer.close()
        self.release_3d_view()


_dialogs_of_open_3d_views: set[MapPreviewDialog] = set()


class _CloseViewWithWindow(QObject):
    """Closes a dialog's 3D view when the window it was opened from closes."""

    def __init__(self, dialog: MapPreviewDialog) -> None:
        super().__init__(dialog)
        self._dialog = dialog

    def eventFilter(self, watched: QObject | None, event: QEvent | None) -> bool:
        if (
            event is not None
            and event.type() == QEvent.Type.Hide
            and not event.spontaneous()
            and isinstance(watched, QWidget)
            and not watched.isMinimized()
        ):
            self._dialog.close_3d_view()
        return False


def top_window(widget: QWidget) -> QWidget:
    window = widget.window()
    while (parent := window.parentWidget()) is not None:
        window = parent.window()
    return window


def show_map_preview(
    render: Callable[..., QPixmap],
    mapdir: str | None,
    parent: QWidget | None = None,
    armies: dict[str, dict] | None = None,
) -> None:
    """armies: the game's by army name, with their PlayerName and hexcolor, to mark spawns."""
    if config.Settings.get(OPEN_3D_SETTING, False, type=bool):
        dialog = MapPreviewDialog(render, mapdir, armies=armies)
        # a modal window blocks input to other windows, the view has to belong to it then;
        # otherwise it's a window of its own, not kept above the client
        modal = QApplication.activeModalWidget()
        owner = modal or (top_window(parent) if parent is not None else None)
        if dialog.open_3d_view(modal.windowHandle() if modal is not None else None) is None:
            _dialogs_of_open_3d_views.add(dialog)
            dialog.view_3d_closed.connect(lambda: _forget_dialog(dialog))
            # an open view would keep the client running, or outlive its modal owner
            if owner is not None:
                owner.installEventFilter(_CloseViewWithWindow(dialog))
            return
        dialog.deleteLater()
    dialog = MapPreviewDialog(render, mapdir, parent, armies)
    dialog.exec()
    dialog.deleteLater()


def _forget_dialog(dialog: MapPreviewDialog) -> None:
    _dialogs_of_open_3d_views.discard(dialog)
    dialog.deleteLater()
