import os

from PyQt6.QtCore import QRectF
from PyQt6.QtCore import Qt
from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QCheckBox
from PyQt6.QtWidgets import QDoubleSpinBox
from PyQt6.QtWidgets import QFormLayout
from PyQt6.QtWidgets import QGraphicsPixmapItem
from PyQt6.QtWidgets import QHBoxLayout
from PyQt6.QtWidgets import QLabel
from PyQt6.QtWidgets import QPushButton
from PyQt6.QtWidgets import QSlider
from PyQt6.QtWidgets import QSpinBox
from PyQt6.QtWidgets import QVBoxLayout
from PyQt6.QtWidgets import QWidget
lazy import pyqtgraph as pg

from src.config import Settings
from src.fa.maps import folderForMap
from src.fa.maps_.preview import create_large_preview
from src.replays.replaydetails.helpers import seconds_to_human
from src.replays.replaydetails.replayreader import ReplayParser

PLAYBACK_INTERVAL = 120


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
    name: str,
    default: bool | int | float,
) -> T:
    if isinstance(control, QCheckBox):
        control.setChecked(Settings.get(name, default, type=bool))
        control.toggled.connect(lambda value: Settings.set(name, value))
    else:
        control.setValue(Settings.get(name, default, type=type(default)))
        control.valueChanged.connect(lambda value: Settings.set(name, value))
    return control


class PlaybackMap(QWidget):
    def __init__(
        self,
        window_unit: int,
        window_suffix: str,
        window_range: tuple[int, int],
        window: int,
        step: int,
    ) -> None:
        super().__init__()
        self.window_unit = window_unit
        self.step_seconds = step
        self.map_size = (1.0, 1.0)

        layout = QVBoxLayout(self)
        self.legend = QLabel()
        layout.addWidget(self.legend)

        self.view = pg.GraphicsView()
        self.viewbox = pg.ViewBox(lockAspect=True, invertY=True)
        self.view.setCentralItem(self.viewbox)
        self.background = QGraphicsPixmapItem()
        self.viewbox.addItem(self.background)
        layout.addWidget(self.view, 1)

        self.controls = QHBoxLayout()
        self.play = QPushButton("Play")
        self.play.setCheckable(True)
        self.play.toggled.connect(self.on_play)
        self.controls.addWidget(self.play)
        self.time = QSlider(Qt.Orientation.Horizontal)
        self.time.valueChanged.connect(self.redraw)
        self.controls.addWidget(self.time, 1)
        self.time_label = QLabel()
        self.controls.addWidget(self.time_label)
        self.controls.addWidget(QLabel("Window"))
        self.window = QSpinBox()
        self.window.setRange(*window_range)
        self.window.setValue(window)
        self.window.setSuffix(window_suffix)
        self.window.valueChanged.connect(self.redraw)
        self.controls.addWidget(self.window)
        layout.addLayout(self.controls)

        self.timer = QTimer(self)
        self.timer.setInterval(PLAYBACK_INTERVAL)
        self.timer.timeout.connect(self.step)

    def set_time(self, replay: ReplayParser, at: int) -> None:
        self.play.setChecked(False)
        size = replay.map_pixel_size()
        self.map_size = (float(size.width()), float(size.height()))
        self.time.setRange(0, -(-replay.ticks // 10))
        self.time.setValue(at // 10)
        self.viewbox.setRange(QRectF(0, 0, *self.map_size), padding=0.02)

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
            self.time.setValue(self.time.value() + self.step_seconds)

    def time_window(self) -> tuple[int, int]:
        end = self.time.value() * 10
        start = end - self.window.value() * self.window_unit
        shown_start, shown_end = seconds_to_human(max(start, 0) // 10), seconds_to_human(end // 10)
        self.time_label.setText(f"{shown_start} – {shown_end}")
        return start, end

    def redraw(self) -> None:
        raise NotImplementedError
