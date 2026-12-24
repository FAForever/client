from PyQt6.QtCore import Qt
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QPainter
from PyQt6.QtGui import QPalette
from PyQt6.QtWidgets import QListView


class ChatterListView(QListView):
    """
    Used to let chatter list delegate fit its width to list view's width.
    """
    resized = pyqtSignal(object)

    def __init__(self, *args, **kwargs):
        QListView.__init__(self, *args, **kwargs)
        self._loading = False

    def resizeEvent(self, event):
        QListView.resizeEvent(self, event)
        self.resized.emit(self.maximumViewportSize())
        self.updateGeometries()

    def set_loading(self, loading: bool) -> None:
        self._loading = loading
        self.viewport().update()

    def paintEvent(self, event):
        QListView.paintEvent(self, event)
        if not self._loading:
            return
        painter = QPainter(self.viewport())
        rect = self.viewport().rect()
        if self.model() is not None and self.model().rowCount() > 0:
            rect.setTop(rect.bottom() - 2 * self.fontMetrics().height())
            painter.fillRect(rect, self.palette().color(QPalette.ColorRole.Base))
        painter.setPen(self.palette().color(QPalette.ColorRole.PlaceholderText))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "Loading chatters…")
