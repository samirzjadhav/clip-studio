"""Drag a box around the webcam once per session. Fixed webcam overlays make this all the framing a clip needs."""
from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QRegion
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

GRAB = 10           # how close to an edge or corner the pointer must be to resize from it
HANDLE = 9          # the size of the corner squares
MIN = 10            # a box smaller than this is a stray click, not a webcam


class Picture(QLabel):
    """The frame with the webcam box on it. Drag inside the box to move it, drag an edge or a corner to resize it,
    drag anywhere else to draw a new one."""
    drawn = Signal()

    def __init__(self, pixmap):
        super().__init__()
        self.setPixmap(pixmap)
        self.setFixedSize(pixmap.size())
        self.setMouseTracking(True)         # so the pointer shows what a drag will do before pressing
        self.box = QRect()
        self.mode = None                    # "new", "move", or the edges being dragged, like "lt" or "b"
        self.origin = QPoint()
        self.start = QRect()

    def show_box(self, rect):
        self.box = rect.intersected(self.rect())
        self.update()
        self.drawn.emit()

    def edges_at(self, pos):
        """Which edges of the box the point is on: some of l, t, r, b, or "" for none."""
        if self.box.isNull():
            return ""
        b = self.box
        if not b.adjusted(-GRAB, -GRAB, GRAB, GRAB).contains(pos):
            return ""
        out = ""
        if abs(pos.x() - b.left()) <= GRAB:
            out += "l"
        elif abs(pos.x() - b.right()) <= GRAB:
            out += "r"
        if abs(pos.y() - b.top()) <= GRAB:
            out += "t"
        elif abs(pos.y() - b.bottom()) <= GRAB:
            out += "b"
        return out

    def cursor_for(self, pos):
        edges = self.edges_at(pos)
        if edges in ("lt", "rb"):
            return Qt.CursorShape.SizeFDiagCursor
        if edges in ("rt", "lb"):
            return Qt.CursorShape.SizeBDiagCursor
        if edges in ("l", "r"):
            return Qt.CursorShape.SizeHorCursor
        if edges in ("t", "b"):
            return Qt.CursorShape.SizeVerCursor
        if not self.box.isNull() and self.box.contains(pos):
            return Qt.CursorShape.SizeAllCursor
        return Qt.CursorShape.CrossCursor

    def mousePressEvent(self, event):
        pos = event.position().toPoint()
        self.origin, self.start = pos, QRect(self.box)
        edges = self.edges_at(pos)
        if edges:
            self.mode = edges
        elif not self.box.isNull() and self.box.contains(pos):
            self.mode = "move"
        else:
            self.mode = "new"

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        if not self.mode:
            self.setCursor(self.cursor_for(pos))
            return
        area = self.rect()
        if self.mode == "new":
            box = QRect(self.origin, pos).normalized()
        elif self.mode == "move":
            box = self.start.translated(pos - self.origin)
            box.moveLeft(min(max(box.left(), 0), area.width() - box.width()))
            box.moveTop(min(max(box.top(), 0), area.height() - box.height()))
        else:
            box = QRect(self.start)
            if "l" in self.mode:
                box.setLeft(min(pos.x(), box.right() - MIN))
            if "r" in self.mode:
                box.setRight(max(pos.x(), box.left() + MIN))
            if "t" in self.mode:
                box.setTop(min(pos.y(), box.bottom() - MIN))
            if "b" in self.mode:
                box.setBottom(max(pos.y(), box.top() + MIN))
        box = box.intersected(area)
        if self.mode != "new" or (box.width() >= MIN and box.height() >= MIN):
            self.box = box                  # a click outside the box never wipes it out
            self.update()
            self.drawn.emit()

    def mouseReleaseEvent(self, event):
        self.mode = None
        self.setCursor(self.cursor_for(event.position().toPoint()))

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.box.isNull():
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setClipRegion(QRegion(self.rect()).subtracted(QRegion(self.box)))
        p.fillRect(self.rect(), QColor(0, 0, 0, 120))       # dim everything that is not the webcam
        p.setClipping(False)
        p.setPen(QPen(QColor("#FFB020"), 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(self.box.adjusted(0, 0, -1, -1))
        p.setPen(QPen(QColor(0, 0, 0), 1))
        p.setBrush(QColor("#FFB020"))
        for corner in (self.box.topLeft(), self.box.topRight(), self.box.bottomLeft(), self.box.bottomRight()):
            p.drawRect(QRect(corner.x() - HANDLE // 2, corner.y() - HANDLE // 2, HANDLE, HANDLE))
        p.end()


class FacecamDialog(QDialog):
    def __init__(self, image_path, video_size, parent=None, box=None, finder=None):
        """box: the webcam box saved now, in video pixels, drawn so it can be checked or adjusted.
        finder: returns a box found automatically (video pixels) or None; it may take a few seconds."""
        super().__init__(parent)
        self.setWindowTitle("Mark your webcam")
        self.video_size = video_size
        self.cleared = False
        pixmap = QPixmap(image_path).scaledToWidth(960, Qt.TransformationMode.SmoothTransformation)
        self.picture = Picture(pixmap)
        self.finder = finder
        given = box             # the name box is reused for the layout below
        tip = QLabel("Drag a box around your webcam, or press Find my webcam. Drag inside the box to move it, drag "
                     "its edges or corners to resize it. Clips will stack it above the gameplay.")
        tip.setWordWrap(True)
        tip.setObjectName("mute")
        save = QPushButton("Save")
        save.setObjectName("primary")
        save.setEnabled(False)          # nothing to save until a box is drawn
        self.picture.drawn.connect(lambda: save.setEnabled(self.picture.box.width() >= 10 and
                                                           self.picture.box.height() >= 10))
        none = QPushButton("I have no webcam")
        self.auto = QPushButton("Find my webcam")
        self.auto.setToolTip("Looks for your face across the stream and boxes the webcam around it")
        self.auto.clicked.connect(self.find)
        self.auto.setVisible(finder is not None)
        save.clicked.connect(self.accept)
        none.clicked.connect(self._clear)
        row = QHBoxLayout()
        row.addWidget(self.auto)
        row.addStretch()
        row.addWidget(none)
        row.addWidget(save)
        box = QVBoxLayout(self)
        box.addWidget(tip)
        box.addWidget(self.picture)
        box.addLayout(row)
        if given:
            self.picture.show_box(self.to_screen(given))

    def to_screen(self, box):
        k = self.picture.width() / self.video_size[0]
        return QRect(*(int(round(v * k)) for v in box))

    def find(self):
        self.auto.setEnabled(False)
        self.auto.setText("Looking for your face...")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        QApplication.processEvents()
        try:
            found = self.finder()
        except Exception:
            found = None
        finally:
            QApplication.restoreOverrideCursor()
        self.auto.setEnabled(True)
        if found:
            self.picture.show_box(self.to_screen(found))
            self.auto.setText("Found it. Adjust or Save")
        else:
            self.auto.setText("No face found. Drag a box")

    def _clear(self):
        self.cleared = True
        self.accept()

    def value(self):
        """The rectangle in real video pixels, as text for the library, or "" for none."""
        rect = self.picture.box
        if self.cleared or rect.isNull():
            return ""
        if rect.width() < 10 or rect.height() < 10:
            return ""
        scale = self.video_size[0] / self.picture.width()
        return ",".join(str(int(v * scale)) for v in (rect.x(), rect.y(), rect.width(), rect.height()))
