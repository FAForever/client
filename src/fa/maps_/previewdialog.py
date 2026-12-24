from collections.abc import Callable

from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QCheckBox
from PyQt6.QtWidgets import QDialog
from PyQt6.QtWidgets import QLabel
from PyQt6.QtWidgets import QVBoxLayout
from PyQt6.QtWidgets import QWidget

from src import config
from src.util import THEME

HILLSHADE_SETTING = "mapPreview/hillshade"


class MapPreviewDialog(QDialog):
    def __init__(self, render: Callable[..., QPixmap], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._render = render
        self.setWindowTitle("Map Preview")
        layout = QVBoxLayout()
        layout.setContentsMargins(2, 2, 2, 2)
        self.preview_label = QLabel()
        layout.addWidget(self.preview_label)
        self.hillshade_checkbox = QCheckBox("Show terrain relief")
        self.hillshade_checkbox.setChecked(config.Settings.get(HILLSHADE_SETTING, True, type=bool))
        self.hillshade_checkbox.toggled.connect(self.on_hillshade_toggled)
        layout.addWidget(self.hillshade_checkbox)
        self.setLayout(layout)
        self.setStyleSheet(THEME.stylesheet)
        self.update_preview()

    def update_preview(self) -> None:
        self.preview_label.setPixmap(self._render(hillshade=self.hillshade_checkbox.isChecked()))

    def on_hillshade_toggled(self, checked: bool) -> None:
        config.Settings.set(HILLSHADE_SETTING, checked)
        self.update_preview()
