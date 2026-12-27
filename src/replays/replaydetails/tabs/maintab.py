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

import os
from functools import partial

from PyQt6.QtCore import Qt
from PyQt6.QtCore import QUrl
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QGridLayout
from PyQt6.QtWidgets import QHBoxLayout
from PyQt6.QtWidgets import QLabel
from PyQt6.QtWidgets import QPushButton
from PyQt6.QtWidgets import QTextBrowser
from PyQt6.QtWidgets import QWidget
lazy import numpy as np

from src import util
from src.fa.maps import downloadMap
from src.fa.maps import folderForMap
from src.fa.maps import isMapAvailable
from src.fa.maps_.preview import create_large_preview
from src.fa.maps_.preview import largest_preview_scale
from src.fa.maps_.previewdialog import show_map_preview
from src.mapGenerator.mapgenManager import MapGeneratorManager
from src.mapGenerator.mapgenUtils import isGeneratedMap
from src.qt.widgets.clickablelabel import ClickableLabel
from src.replays.replaydetails.pixmaps import enhancement_pixmap
from src.replays.replaydetails.replayreader import ReplayParser
from src.replays.replaydetails.utils import army_color


class ReplayInfoTabUI:
    def setupUi(self, widget: QWidget) -> None:
        self.replayInfo = QTextBrowser()
        self.replayInfo.setText(
            "<h2>No replay loaded</h2>"
            "<p>To load a replay click <b>File</b> menu <b>Load</b> option</p>",
        )
        self.replayInfo.setReadOnly(True)

        self.mapPreview = ClickableLabel()
        self.mapPreview.setMinimumHeight(256)
        self.mapPreview.setMinimumWidth(256)
        self.mapPreview.setMaximumWidth(256)
        self.mapPreview.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.mapDescription = QLabel()
        self.mapDescription.setWordWrap(True)
        self.mapDescription.setMaximumWidth(256)
        interaction_flag = Qt.TextInteractionFlag.TextSelectableByMouse
        self.mapDescription.setTextInteractionFlags(interaction_flag)

        map_layout = QHBoxLayout()
        map_layout.setSpacing(6)
        map_layout.addWidget(self.mapPreview)
        map_layout.addWidget(self.mapDescription)

        self.lobbyOptions = QTextBrowser()
        self.lobbyOptions.setReadOnly(True)
        self.lobbyOptions.setVisible(False)

        self.getMapButton = QPushButton("Generate map")
        self.getMapButton.setVisible(False)

        caveat_label = QLabel("CAVEAT: start spots may be wrong when TeamSpawn is not 'fixed'")
        caveat_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        main_layout = QGridLayout(widget)
        main_layout.addWidget(self.replayInfo, 0, 0, 4, 1)
        main_layout.addWidget(caveat_label, 0, 1)
        main_layout.addLayout(map_layout, 1, 1)
        main_layout.addWidget(self.getMapButton, 2, 1)
        main_layout.addWidget(self.lobbyOptions, 3, 1)


class ReplayInfoTab(QWidget):
    map_obtained = pyqtSignal(object)

    def __init__(self, mapgen_manager: MapGeneratorManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("replay_info_tab")
        self.ui = ReplayInfoTabUI()
        self.ui.setupUi(self)
        self.ui.mapPreview.clicked.connect(self.on_map_clicked)
        self.ui.getMapButton.clicked.connect(self.obtain_map)
        self.replay = ReplayParser()
        self.generator = mapgen_manager

    def initialize(self, replay: ReplayParser) -> None:
        self.replay = replay
        self.set_main_info()
        self.update_lobby_options()
        self.update_map_description()
        self.update_map_pixmap()
        self.update_get_map_button()

    def set_main_info(self) -> None:
        document = self.ui.replayInfo.document()
        assert document is not None
        for _, end_dct in self.replay.acu_enhancements.items():
            for _, (_, faction, picname) in end_dct.items():
                document.addResource(
                    document.ResourceType.ImageResource,
                    QUrl(f"{faction}_{picname}"),
                    enhancement_pixmap(faction, picname),
                )
        self.ui.replayInfo.setText(self.replay.get_info())

    def update_lobby_options(self) -> None:
        self.ui.lobbyOptions.setVisible(True)
        self.ui.lobbyOptions.setText(self.replay.get_settings())

    def update_map_description(self) -> None:
        self.ui.mapDescription.setToolTip(self.replay.map_display_name())
        self.ui.mapDescription.setText(self.replay.luaScenarioInfo["description"].strip())

    def on_map_clicked(self, event: QMouseEvent) -> None:
        event.accept()
        scale = largest_preview_scale(self.screen())
        show_map_preview(
            partial(replay_map_preview, self.replay, scale=scale),
            folderForMap(self.replay.map_folder_name()),
            self,
            replay_armies(self.replay),
        )

    def update_map_pixmap(self) -> None:
        self.ui.mapPreview.setPixmap(replay_map_preview(self.replay))

    def update_get_map_button(self) -> None:
        map_folder = self.replay.map_folder_name()
        self.ui.getMapButton.setVisible(not isMapAvailable(map_folder))
        text = "Generate map" if isGeneratedMap(map_folder) else "Download map"
        self.ui.getMapButton.setText(text)

    def obtain_map(self) -> None:
        map_folder = self.replay.map_folder_name()
        if isGeneratedMap(map_folder):
            self.generator.generateMap(map_folder)
        else:
            downloadMap(map_folder)
        self.update_map_pixmap()
        self.update_get_map_button()
        self.map_obtained.emit(self.replay)


def replay_armies(replay: ReplayParser) -> dict[str, dict]:
    armies = {army["ArmyName"]: army for army in replay.army.values()}
    for army in armies.values():
        army["hexcolor"] = army_color(army)
    return armies


def replay_map_preview(
        replay: ReplayParser,
        *,
        scale: int = 1,
        relief: np.ndarray | None = None,
) -> QPixmap:
    nomap = QPixmap(os.path.join(util.COMMON_DIR, "games", "unknown_map.png"))
    folder_path = folderForMap(replay.map_folder_name())
    if folder_path is None or not os.path.exists(folder_path):
        return nomap
    return create_large_preview(folder_path, replay_armies(replay), scale=scale, relief=relief)
