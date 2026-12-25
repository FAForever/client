import logging
import os
import struct
from collections.abc import Callable

from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QCheckBox
from PyQt6.QtWidgets import QDialog
from PyQt6.QtWidgets import QHBoxLayout
from PyQt6.QtWidgets import QLabel
from PyQt6.QtWidgets import QMessageBox
from PyQt6.QtWidgets import QPushButton
from PyQt6.QtWidgets import QVBoxLayout
from PyQt6.QtWidgets import QWidget

from src import config
from src.fa.maps_.heightmap import read_terrain
from src.fa.maps_.map_utils import get_scmap_file
from src.util import THEME
lazy from src.fa.maps_.viewer3d import MapViewer3D

logger = logging.getLogger(__name__)

HILLSHADE_SETTING = "mapPreview/hillshade"


class MapPreviewDialog(QDialog):
    def __init__(
        self,
        render: Callable[..., QPixmap],
        mapdir: str | None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._render = render
        self._scmap = get_scmap_file(mapdir) if mapdir and os.path.isdir(mapdir) else None
        self._viewer: MapViewer3D | None = None
        self.setWindowTitle("Map Preview")
        layout = QVBoxLayout()
        layout.setContentsMargins(2, 2, 2, 2)
        self.preview_label = QLabel()
        layout.addWidget(self.preview_label)
        self.hillshade_checkbox = QCheckBox("Show terrain relief")
        self.hillshade_checkbox.setChecked(config.Settings.get(HILLSHADE_SETTING, True, type=bool))
        self.hillshade_checkbox.toggled.connect(self.on_hillshade_toggled)
        self.view_3d_button = QPushButton("3D view")
        self.view_3d_button.setVisible(self._scmap is not None)
        self.view_3d_button.clicked.connect(self.show_3d_view)
        controls = QHBoxLayout()
        controls.addWidget(self.hillshade_checkbox)
        controls.addStretch()
        controls.addWidget(self.view_3d_button)
        layout.addLayout(controls)
        self.setLayout(layout)
        self.setStyleSheet(THEME.stylesheet)
        self.finished.connect(self.close_3d_view)
        self.update_preview()

    def update_preview(self) -> None:
        self.preview_label.setPixmap(self._render(hillshade=self.hillshade_checkbox.isChecked()))

    def on_hillshade_toggled(self, checked: bool) -> None:
        config.Settings.set(HILLSHADE_SETTING, checked)
        self.update_preview()

    def show_3d_view(self) -> None:
        assert self._scmap is not None
        if self._viewer is not None:
            self._viewer.show()
            self._viewer.raise_()
            return
        try:
            terrain = read_terrain(self._scmap)
        except (OSError, ValueError, struct.error) as e:
            logger.warning("Could not read terrain for 3D view: %s", e)
            QMessageBox.warning(self, "3D view", "Could not read this map's terrain.")
            return
        texture = self._render(hillshade=False).toImage()
        viewer = MapViewer3D(terrain, texture, self.windowHandle())
        if not viewer.loaded():
            viewer.deleteLater()
            QMessageBox.warning(self, "3D view", "3D view is not available, see the log.")
            return
        self._viewer = viewer
        viewer.show()

    def close_3d_view(self) -> None:
        if self._viewer is not None:
            self._viewer.close()
            self._viewer.deleteLater()
            self._viewer = None
