"""The long video section: the whole stream on a timeline, with what stays, what is jump-cut away and why, where the
game zooms and where the static goes.

Everything can be changed before the video is made: keep a part that was cut, cut a part that was kept, split a part
to keep only half, switch a zoom or a burst of static off, or add a zoom. "Play the edit" plays it the way it will
come out, skipping the cuts and showing the zooms. Every change is an edit decision (editor/model.py): saved as it
happens, undoable even after the app is closed, and the video is made from it. The inspector shows any decision's
time, action, reason, confidence and context, and accepts, rejects or restores it.
"""
import os
import time

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QKeySequence, QPainter, QPen, QPixmap, QPolygonF, QShortcut
from PySide6.QtMultimedia import QMediaPlayer, QVideoSink
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QPlainTextEdit,
                               QProgressBar, QSizePolicy, QSplitter, QToolTip, QVBoxLayout, QWidget)

from .. import longform
from ..editor import convert, signals
from ..editor import model as decisions_model
from ..worker import long_decisions, parse_facecam
from . import theme as T
from .audio import PreviewAudio
from .fx import Button, Segmented, Toggle, alpha, font

KEEP = QColor("#34d399")
CUT = QColor("#f87171")
FAST = QColor("#2dd4bf")          # a sped-up (COMPRESS) stretch
GOLD = QColor("#facc15")          # what you keep in a golden excerpt
EXCERPT_LENGTHS = [("3 minutes", 180), ("5 minutes", 300), ("8 minutes", 480)]
ZOOM = QColor("#fbbf24")
STATIC = QColor("#e5e7eb")
CHAPTER = QColor("#60a5fa")
DETAIL = 120            # seconds the close-up strip of the timeline shows
FPS = 30
LENGTHS = [("Keep every good part", 0), ("About 15 minutes", 15), ("About 30 minutes", 30),
           ("About 45 minutes", 45)]
SHOW = [("Everything", ""), ("Kept", "keep"), ("Cut", "cut"), ("Zooms", "zoom"), ("Static", "glitch")]
JUMP = 5
ORDER = ("kill", "death", "clutch", "assist", "death screen", "boss bar", "laugh", "shout", "cheer", "chat burst",
         "teammate talk", "speech", "footsteps", "scary music", "creak", "thump or bang", "door", "growl",
         "breathing", "heartbeat", "whoosh", "sound effect", "still screen", "webcam movement", "loud jump", "gunfire", "explosion", "silence")
EVENT_COLORS = {"teammate talk": QColor("#38bdf8"), "footsteps": QColor("#d6d3d1"), "scary music": QColor("#be123c"),
                "creak": QColor("#a8a29e"), "thump or bang": QColor("#f59e0b"), "growl": QColor("#b91c1c"), "speech": QColor("#9ca3af"), "laugh": QColor("#fbbf24"), "shout": QColor("#fb923c"),
                "cheer": QColor("#fde047"), "kill": QColor("#34d399"), "death": QColor("#f87171"),
                "death screen": QColor("#f87171"), "clutch": QColor("#34d399"), "assist": QColor("#6ee7b7"),
                "boss bar": QColor("#c084fc"), "still screen": QColor("#60a5fa"), "scene change": QColor("#e5e7eb"),
                "webcam movement": QColor("#a78bfa"), "chat burst": QColor("#22d3ee"), "loud jump": QColor("#f97316")}
EVENT_NAMES = {"footsteps": "footsteps", "scary music": "scary music", "creak": "creak",
               "thump or bang": "thump or bang", "door": "door", "breathing": "breathing", "heartbeat": "heartbeat",
               "growl": "growl", "whoosh": "whoosh", "sound effect": "sound effect", "teammate talk": "teammate talk", "speech": "talk", "silence": "silence", "laugh": "laugh", "shout": "shout", "cheer": "cheering",
               "gunfire": "gunfire (YAMNet)", "explosion": "explosion (YAMNet)", "loud jump": "loud jump",
               "death screen": "death screen", "boss bar": "boss bar", "kill": "kill", "death": "death",
               "clutch": "clutch", "assist": "assist", "chat burst": "chat burst", "still screen": "still screen",
               "webcam movement": "webcam movement", "scene change": "scene change"}


def stamp(t):
    t = int(max(t, 0))
    return "%d:%02d:%02d" % (t // 3600, t // 60 % 60, t % 60) if t >= 3600 else "%d:%02d" % (t // 60, t % 60)


def span(seconds):
    seconds = int(round(seconds))
    if seconds < 60:
        return "%d s" % seconds
    return stamp(seconds)


def zoom_on(edit, t):
    """The zoom showing at stream time t, the way the video zooms: from just before it to a second after."""
    for z in edit["zooms"] if edit else ():
        if z["on"] and z["t"] - .3 <= t <= z["t"] + 1.2:
            return z
    return None


def static_on(edit, t):
    for g in edit["glitches"] if edit else ():
        if g["on"] and g["t"] <= t <= g["t"] + max(longform.GLITCH, .5):     # held a little longer to be seen
            return g
    return None



def mark_icon(color):
    """A small rounded square of a decision's colour, for its row in the list."""
    pix = QPixmap(12, 12)
    pix.fill(QColor(0, 0, 0, 0))
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    p.drawRoundedRect(1, 1, 10, 10, 3, 3)
    p.end()
    return QIcon(pix)

class LongPreview(QWidget):
    """The stream in 16:9 as the long video shows it: zoomed on the game with the webcam left as it is, static over
    a death, and the cut parts dimmed in red unless the edit is playing."""
    tapped = Signal()

    def __init__(self):
        super().__init__()
        self.sink = QVideoSink(self)
        self.sink.videoFrameChanged.connect(self.on_frame)
        self.frame = QImage()
        self.incoming = None
        self.shown_at = 0.0
        self.later = QTimer(self, singleShot=True, timeout=self.update)
        self.edit = None
        self.t = 0.0
        self.facecam = None         # the webcam box in source pixels
        self.play_edit = False
        self.blind = False              # marking a golden excerpt: the raw stream, nothing of the plan shown
        self.note = "Loading the stream…"
        noise = (np.random.default_rng(7).random((90, 160)) * 255).astype(np.uint8)
        self.noise = QImage(noise.data, 160, 90, 160, QImage.Format.Format_Grayscale8).copy()
        self.setMinimumSize(320, 180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def on_frame(self, frame):
        self.incoming = frame
        wait = self.shown_at + 1 / FPS - time.monotonic()
        if wait <= 0:
            self.update()
        elif not self.later.isActive():
            self.later.start(int(wait * 1000) + 1)

    def take_frame(self):
        if self.incoming is None:
            return
        image = self.incoming.toImage()
        self.incoming = None
        self.shown_at = time.monotonic()
        if not image.isNull():
            self.frame = image

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.tapped.emit()

    def screen_rect(self):
        w, h = self.width() - 8, self.height() - 8
        if w * 9 > h * 16:
            w = h * 16 / 9
        else:
            h = w * 9 / 16
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def paintEvent(self, event):
        self.take_frame()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        r = self.screen_rect()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0))
        p.drawRoundedRect(r.adjusted(-1, -1, 1, 1), 8, 8)
        if self.frame.isNull():
            p.setPen(T.MUTE)
            p.setFont(font(13))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.note)
            return
        fw, fh = self.frame.width(), self.frame.height()
        if self.blind:
            p.drawImage(r, self.frame)
            return
        zoom = zoom_on(self.edit, self.t)
        cut = self.edit is not None and longform.in_cut(self.edit, self.t)
        if zoom and not cut:
            cw, ch = fw / longform.ZOOM_GAME, fh / longform.ZOOM_GAME
            p.drawImage(r, self.frame, QRectF((fw - cw) / 2, (fh - ch) / 2, cw, ch))
            if self.facecam:        # the webcam stays as it was while the game zooms behind it
                x, y, w, h = self.facecam
                to = QRectF(r.x() + x / fw * r.width(), r.y() + y / fh * r.height(), w / fw * r.width(),
                            h / fh * r.height())
                p.drawImage(to, self.frame, QRectF(x, y, w, h))
        else:
            p.drawImage(r, self.frame)
        if static_on(self.edit, self.t) and not cut:
            p.setOpacity(.75)
            p.drawImage(r, self.noise)
            p.setOpacity(1)
        if cut and not self.play_edit:
            p.fillRect(r, QColor(120, 10, 10, 120))
        self.badges(p, r, cut, zoom)

    def badges(self, p, r, cut, zoom):
        if not self.edit:
            return
        i = longform.segment_at(self.edit, self.t)
        if i < 0:
            return
        s = self.edit["segments"][i]
        head = "CUT" if cut else "SPED UP %g×" % s["speed"] if s.get("speed") else "KEPT"
        if not cut and any(x.get("piece") and x["id"] == s["id"] for x in self.edit["segments"]):
            head = "MONTAGE"
        tags = [(head, s["why"], CUT if cut else FAST if s.get("speed") else KEEP)]
        if zoom and not cut:
            tags.append(("ZOOM", zoom["why"], ZOOM))
        g = static_on(self.edit, self.t)
        if g and not cut:
            tags.append(("STATIC", g["why"], STATIC))
        x, y = r.x() + 12, r.y() + 12
        p.setFont(font(12, QFont.Weight.DemiBold))
        for head, text, color in tags:
            label = "%s  ·  %s" % (head, text)
            w = p.fontMetrics().horizontalAdvance(label) + 22
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 170))
            p.drawRoundedRect(QRectF(x, y, w, 26), 13, 13)
            p.setBrush(color)
            p.drawEllipse(QPointF(x + 11, y + 13), 4, 4)
            p.setPen(QColor(255, 255, 255))
            p.drawText(QRectF(x + 20, y, w - 20, 26), Qt.AlignmentFlag.AlignVCenter, label)
            y += 32


class LongTimeline(QWidget):
    """The whole stream across the top, a close-up of two minutes around the playhead under it. Green stays, red is
    cut, yellow marks a zoom, white static, blue a chapter. Click to move there; right-click a part to keep or cut it."""
    seek = Signal(float)
    toggled = Signal(int)

    TOP = (18, 40)              # the whole stream: its row
    NEAR = (66, 118)            # the close-up: its row

    def __init__(self):
        super().__init__()
        self.edit = None
        self.t = 0.0
        self.scrubbing = None
        self.events = None
        self.blind = False
        self.golden = None              # {"start", "end", "keep": [[a, b]], "open": start or None} while marking
        self.setFixedHeight(156)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def duration(self):
        return max(self.edit["duration"], 1.0) if self.edit else 1.0

    def near_range(self):
        d = self.duration()
        lo = min(max(self.t - DETAIL / 2, 0.0), max(d - DETAIL, 0.0))
        return lo, min(lo + DETAIL, d)

    def x_of(self, t, lo, hi):
        return 10 + (t - lo) / max(hi - lo, 1e-6) * (self.width() - 20)

    def t_of(self, x, lo, hi):
        return min(max(lo + (x - 10) / max(self.width() - 20, 1) * (hi - lo), lo), hi)

    def row_at(self, y):
        if y < (self.TOP[1] + self.NEAR[0]) / 2:
            return (0.0, self.duration())
        return self.near_range()

    def mousePressEvent(self, event):
        if not self.edit:
            return
        pos = event.position()
        lo, hi = self.row_at(pos.y())
        t = self.t_of(pos.x(), lo, hi)
        if event.button() == Qt.MouseButton.RightButton:
            i = longform.segment_at(self.edit, t)
            if i >= 0:
                self.toggled.emit(i)
            return
        self.scrubbing = (lo, hi)
        self.seek.emit(t)

    def mouseMoveEvent(self, event):
        if not self.edit:
            return
        pos = event.position()
        if self.scrubbing:
            self.seek.emit(self.t_of(pos.x(), *self.scrubbing))
            return
        lo, hi = self.row_at(pos.y())
        t = self.t_of(pos.x(), lo, hi)
        i = longform.segment_at(self.edit, t)
        if i >= 0:
            s = self.edit["segments"][i]
            QToolTip.showText(event.globalPosition().toPoint(), "%s %s to %s (%s)\n%s\nRight-click to %s it" % (
                "Kept" if s["keep"] else "Cut", stamp(s["a"]), stamp(s["b"]), span(s["b"] - s["a"]), s["why"],
                "cut" if s["keep"] else "keep"), self)

    def mouseReleaseEvent(self, event):
        self.scrubbing = None

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(T.deep(200))
        p.drawRoundedRect(QRectF(self.rect()), 10, 10)
        if not self.edit:
            return
        whole = (0.0, self.duration())
        near = self.near_range()
        p.setFont(font(10))
        p.setPen(T.MUTE)
        p.drawText(QRectF(10, 1, 300, 16), Qt.AlignmentFlag.AlignVCenter, "Whole stream")
        p.drawText(QRectF(10, self.NEAR[0] - 17, 400, 16), Qt.AlignmentFlag.AlignVCenter,
                   "Close-up: %s to %s" % (stamp(near[0]), stamp(near[1])))
        self.draw_row(p, whole, self.TOP, False)
        self.draw_row(p, near, self.NEAR, True)
        # where the close-up sits in the whole stream
        a, b = self.x_of(near[0], *whole), self.x_of(near[1], *whole)
        p.setPen(QPen(alpha(T.TEXT, 150), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(QRectF(a, self.TOP[0] - 2, max(b - a, 2), self.TOP[1] - self.TOP[0] + 4))

    def draw_row(self, p, rng, row, close):
        lo, hi = rng
        top, bottom = row
        if self.blind:
            self.draw_golden(p, lo, hi, top, bottom, close)
            return
        for s in self.edit["segments"]:
            if s["b"] < lo or s["a"] > hi:
                continue
            a, b = self.x_of(max(s["a"], lo), lo, hi), self.x_of(min(s["b"], hi), lo, hi)
            color = (FAST if s.get("speed") else KEEP) if s["keep"] else CUT
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(alpha(color, 210 if s["keep"] else 70 if not s.get("piece") else 40))
            p.drawRect(QRectF(a, top, max(b - a, 1), bottom - top))
            if close and b - a > 70:
                p.setPen(QColor(10, 10, 10) if s["keep"] else alpha(T.TEXT, 200))
                p.setFont(font(10, QFont.Weight.DemiBold))
                label = ("%g×  " % s["speed"] if s.get("speed") else "") + s["why"]
                text = p.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, int(b - a - 8))
                p.drawText(QRectF(a + 4, top, b - a - 8, bottom - top), Qt.AlignmentFlag.AlignVCenter, text)
            if close and s["keep"] != s["auto"]:            # changed by you
                p.setPen(QPen(T.TEXT, 1.5, Qt.PenStyle.DashLine))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRect(QRectF(a + 1, top + 1, max(b - a - 2, 1), bottom - top - 2))
        for z in self.edit["zooms"]:
            if lo <= z["t"] <= hi:
                x = self.x_of(z["t"], lo, hi)
                color = ZOOM if z["on"] else alpha(ZOOM, 70)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(color)
                size = 6 if close else 4
                p.drawPolygon(QPolygonF([QPointF(x - size, top - size * 1.6), QPointF(x + size, top - size * 1.6),
                                         QPointF(x, top - 1)]))
                p.setPen(QPen(color, 1.5))
                p.drawLine(QPointF(x, top), QPointF(x, bottom))
        for g in self.edit["glitches"]:
            if lo <= g["t"] <= hi:
                x = self.x_of(g["t"], lo, hi)
                p.setPen(QPen(STATIC if g["on"] else alpha(STATIC, 70), 2, Qt.PenStyle.DotLine))
                p.drawLine(QPointF(x, top), QPointF(x, bottom))
        for t, title in self.edit["chapters"]:
            if lo <= t <= hi:
                x = self.x_of(t, lo, hi)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(CHAPTER)
                p.drawRect(QRectF(x, bottom + 1, 2, 8))
                p.drawPolygon(QPolygonF([QPointF(x + 2, bottom + 1), QPointF(x + 9, bottom + 4),
                                         QPointF(x + 2, bottom + 7)]))
                if close:
                    p.setFont(font(10))
                    p.drawText(QRectF(x + 11, bottom, 160, 12), Qt.AlignmentFlag.AlignVCenter, title)
        if close:       # seconds along the bottom
            p.setPen(T.MUTE)
            p.setFont(font(9))
            step = 10
            first = int(lo // step + 1) * step
            for s in range(first, int(hi), step):
                x = self.x_of(s, lo, hi)
                p.drawText(QRectF(x - 30, bottom + 9, 60, 12), Qt.AlignmentFlag.AlignCenter, stamp(s))
        if close and self.events:
            self.draw_events(p, lo, hi, bottom + 22, bottom + 32)
        if lo <= self.t <= hi:
            x = self.x_of(self.t, lo, hi)
            p.setPen(QPen(T.TEXT, 2))
            p.drawLine(QPointF(x, top - 4), QPointF(x, bottom + 4))

    def draw_golden(self, p, lo, hi, top, bottom, close):
        """While marking: the stream in grey, the excerpt outlined, what you keep in gold."""
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(alpha(T.TEXT, 30))
        p.drawRect(QRectF(self.x_of(lo, lo, hi), top, self.x_of(hi, lo, hi) - self.x_of(lo, lo, hi), bottom - top))
        g = self.golden
        if g:
            ranges = list(g["keep"]) + ([[g["open"], min(max(self.t, g["open"]), g["end"])]]
                                        if g.get("open") is not None else [])
            p.setBrush(GOLD)
            for a, b in ranges:
                if b > lo and a < hi:
                    x0, x1 = self.x_of(max(a, lo), lo, hi), self.x_of(min(b, hi), lo, hi)
                    p.drawRect(QRectF(x0, top, max(x1 - x0, 1), bottom - top))
            if g["end"] > lo and g["start"] < hi:
                x0, x1 = self.x_of(max(g["start"], lo), lo, hi), self.x_of(min(g["end"], hi), lo, hi)
                p.setPen(QPen(GOLD, 2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRect(QRectF(x0, top - 3, max(x1 - x0, 2), bottom - top + 6))
        if close:
            p.setPen(T.MUTE)
            p.setFont(font(9))
            for s in range(int(lo // 10 + 1) * 10, int(hi), 10):
                x = self.x_of(s, lo, hi)
                p.drawText(QRectF(x - 30, bottom + 9, 60, 12), Qt.AlignmentFlag.AlignCenter, stamp(s))
        if lo <= self.t <= hi:
            x = self.x_of(self.t, lo, hi)
            p.setPen(QPen(T.TEXT, 2))
            p.drawLine(QPointF(x, top - 4), QPointF(x, bottom + 4))

    def draw_events(self, p, lo, hi, top, bottom):
        """What was heard and seen, under the close-up: talk as a grey line, the rest as coloured marks."""
        for e in self.events:
            if e["end"] < lo or e["start"] > hi or e["kind"] not in EVENT_COLORS:
                continue
            a, b = self.x_of(max(e["start"], lo), lo, hi), self.x_of(min(e["end"], hi), lo, hi)
            color = EVENT_COLORS[e["kind"]]
            p.setPen(Qt.PenStyle.NoPen)
            if e["kind"] == "speech":
                p.setBrush(alpha(T.TEXT, 70))
                p.drawRect(QRectF(a, bottom - 2, max(b - a, 1), 2))
            elif e["kind"] in ("still screen", "boss bar", "webcam movement"):
                p.setBrush(alpha(color, 120))
                p.drawRect(QRectF(a, top + 2, max(b - a, 2), 4))
            else:
                p.setBrush(color)
                p.drawRect(QRectF(a - 1, top, 3, bottom - top))


class LongPage(QWidget):
    back = Signal(int)                  # back to this stream's clips
    plan = Signal(int, int, str, str)   # session, target minutes, editing style, planner: plan it (again)
    make = Signal(int)                  # session: make the video from the plan as it is now
    read_words = Signal(int)            # session: read every word said, where there is talking
    score_golden = Signal(int)          # score both planners against the golden excerpts
    say = Signal(str, str)

    def __init__(self, library, settings=None):
        super().__init__()
        self.library = library
        self.settings = settings
        self.sid = None
        self.source = ""
        self.edit = None                # what the timeline and preview draw: convert.view of the decisions
        self.decisions = None           # the decision plan (editor/model.Plan)
        self.selected = None            # the decision the inspector shows; None follows the playhead
        self.events = None              # the stream's event track (editor/signals.py)
        self.event_index = {}
        self.reading = ""               # "events" or "words" while that background job runs for this stream
        self.made = {"parts": []}
        self.busy = ""                  # "plan" or "make" while that job runs for this stream
        self.heading = None             # where a jump over a cut is going, while the seek gets there

        self.title = QLabel("Long video")
        self.title.setObjectName("h1")
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.title.setMinimumWidth(160)         # "Long video" always fits; the stream's name gets what is left
        self.full_title = "Long video"
        back = Button("Clips", "back")
        back.setToolTip("Back to this stream's clips")
        back.clicked.connect(lambda: self.sid and self.back.emit(self.sid))
        self.length = QComboBox()
        for label, minutes in LENGTHS:
            self.length.addItem(label, minutes)
        self.length.setToolTip("How long the video should be. With a length, the weakest talk goes first; a kill, "
                               "death or boss fight always stays.")
        self.style_box = QComboBox()
        for label, key in longform.STYLE_NAMES:
            self.style_box.addItem(label, key)
        self.style_box.setToolTip("Match the game: cut the way channels edit this kind of game. Fast: a cut every few "
                                  "seconds. Light: only long dead stretches go.")
        self.planner_box = QComboBox()
        self.planner_box.addItem("Context-aware", "context")
        self.planner_box.addItem("Classic planner", "classic")
        self.planner_box.setToolTip("Context-aware: watches the picture as well as listening. A quiet stretch is "
                                    "kept when something happens on screen (action, somewhere new, suspense), "
                                    "removed only when it is idle or a menu or loading screen, and kept for you to "
                                    "review when unsure. Loudness alone never picks a highlight.\n"
                                    "Classic: the first planner; keeps talk, events and loud moments, cuts the rest.")
        self.replan = Button("Plan again", "redo")
        self.replan.setToolTip("Plans it again with this length and style. Your changes to this plan are replaced.")
        self.replan.clicked.connect(self.plan_again)
        self.make_button = Button("Make the video", "export", primary=True)
        self.make_button.setToolTip("Makes the 16:9 video from the plan as you see it here, chapters in a .txt beside it")
        self.make_button.clicked.connect(self.make_video)
        head = QHBoxLayout()
        head.addWidget(back)
        head.addWidget(self.title, 1)
        head.addWidget(self.length)
        head.addWidget(self.style_box)
        head.addWidget(self.planner_box)
        self.words_button = Button("Read all talk", "caption")
        self.words_button.setToolTip("Reads every word said in the stream, only where there is talking, busiest "
                                     "parts first. It can take a long time on a long stream; it carries on where it "
                                     "stopped if closed.")
        self.words_button.clicked.connect(lambda: self.sid and self.read_words.emit(self.sid))
        self.golden_button = Button("Golden excerpt", "star")
        self.golden_button.setToolTip("Mark the seconds you would keep in a few minutes of this stream, without "
                                      "seeing the plan. Both planners are scored against your choices.")
        self.golden_button.clicked.connect(lambda: self.golden_mode(True))     # clicked passes False otherwise
        self.review_button = Button("Next to review", "alert")
        self.review_button.setToolTip("Goes to the next part the planner was unsure about (N). Keep it or cut it.")
        self.review_button.clicked.connect(self.next_review)
        head.addWidget(self.review_button)
        head.addWidget(self.golden_button)
        head.addWidget(self.words_button)
        head.addWidget(self.replan)
        head.addWidget(self.make_button)

        self.summary = QLabel("")
        self.summary.setObjectName("mute")
        self.summary.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        self.bar.setStyleSheet("QProgressBar { background: %s; border: none; border-radius: 3px; }"
                               "QProgressBar::chunk { background: %s; border-radius: 3px; }"
                               % (T.SURF_HI.name(), T.A1.name()))
        self.bar_note = QLabel("")
        self.bar_note.setObjectName("mute")
        progress = QHBoxLayout()
        progress.addWidget(self.bar, 1)
        progress.addWidget(self.bar_note)
        self.progress_row = QWidget()
        self.progress_row.setLayout(progress)
        progress.setContentsMargins(0, 0, 0, 0)
        self.progress_row.hide()

        self.preview = LongPreview()
        self.preview.tapped.connect(self.toggle_play)
        self.preview.tapped.connect(self.setFocus)
        self.player = QMediaPlayer(self)
        self.audio = PreviewAudio(self.player)
        self.player.setVideoSink(self.preview.sink)
        self.player.positionChanged.connect(self.on_position)
        self.player.playbackStateChanged.connect(self.on_playing)
        self.player.mediaStatusChanged.connect(self.media_ready)
        self.start_at = None            # where to go once the file has loaded: a seek before that is ignored

        self.play_button = Button("", "play")
        self.play_button.setToolTip("Play or pause  (Space)")
        self.play_button.clicked.connect(self.toggle_play)
        self.time_label = QLabel("0:00")
        self.time_label.setObjectName("mute")
        self.play_edit = Toggle("Play the edit", True)
        self.play_edit.setToolTip("On: plays the video the way it will come out, jumping over the cut parts.\n"
                                  "Off: plays the whole stream, the cut parts shaded red.")
        self.play_edit.toggled.connect(self.set_play_edit)
        self.keep_here = Button("Cut this part", "cut")
        self.keep_here.setToolTip("Keeps or cuts the part under the playhead  (C, or right-click it on the timeline)")
        self.keep_here.clicked.connect(lambda: self.flip(self.current_segment()))
        self.split_button = Button("Split here", "split")
        self.split_button.setToolTip("Splits the part at the playhead in two, so you can keep one half  (S)")
        self.split_button.clicked.connect(self.split_here)
        self.zoom_button = Button("Add zoom here", "plus")
        self.zoom_button.setToolTip("A snap zoom on the game at the playhead  (Z)")
        self.zoom_button.clicked.connect(self.zoom_here)
        self.reset_button = Button("Restore all", "first")
        self.reset_button.setToolTip("Every part, zoom and static back the way the plan made them, and your added "
                                     "zooms removed (one undo brings your changes back)")
        self.reset_button.clicked.connect(self.reset)
        self.undo_button = Button("", "undo")
        self.undo_button.setToolTip("Undo  (Ctrl+Z). Works after closing the app too.")
        self.undo_button.clicked.connect(self.undo)
        self.redo_button = Button("", "redo")
        self.redo_button.setToolTip("Redo  (Ctrl+Y)")
        self.redo_button.clicked.connect(self.redo)
        transport = QHBoxLayout()
        transport.setSpacing(4)
        transport.addWidget(self.play_button)
        transport.addWidget(self.time_label)
        transport.addSpacing(10)
        transport.addWidget(self.play_edit)
        transport.addStretch()
        for w in (self.keep_here, self.split_button, self.zoom_button, self.reset_button, self.undo_button,
                  self.redo_button):
            transport.addWidget(w)

        self.show_box = Segmented(SHOW)
        self.show_box.changed.connect(lambda _: self.fill_list())
        self.items = QListWidget()
        self.items.setStyleSheet(
            "QListWidget { background: %s; border: 1px solid %s; border-radius: 10px; padding: 4px; outline: none; }"
            "QListWidget::item { padding: 6px 4px; border-radius: 6px; }"
            "QListWidget::item:selected { background: %s; }"
            "QListWidget::item:hover { background: %s; }" % (
                T.deep().name(), T.LINE.name(QColor.NameFormat.HexArgb),
                alpha(T.A1, 60 if T.flat() else 90).name(QColor.NameFormat.HexArgb),
                alpha(T.TEXT, 18).name(QColor.NameFormat.HexArgb)))
        self.items.setToolTip("Tick to put it in the video, untick to leave it out. Click a row to go there.")
        self.items.setWordWrap(True)
        self.items.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.items.itemChanged.connect(self.item_changed)
        self.items.itemClicked.connect(self.item_clicked)
        list_head = QLabel("What it keeps, cuts and adds")
        list_head.setObjectName("h2")
        inspector_head = QLabel("Decision")
        inspector_head.setObjectName("h2")
        self.inspector = QLabel("")
        self.inspector.setWordWrap(True)
        self.inspector.setTextFormat(Qt.TextFormat.RichText)
        self.inspector.setMinimumHeight(96)
        self.inspector.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.accept_button = Button("Accept", "check")
        self.accept_button.setToolTip("Yes to this decision")
        self.accept_button.clicked.connect(lambda: self.decide("accept"))
        self.reject_button = Button("Reject", "x")
        self.reject_button.setToolTip("No to this decision: a rejected cut stays in, a rejected keep is cut, a "
                                      "rejected effect is off")
        self.reject_button.clicked.connect(lambda: self.decide("reject"))
        self.restore_button = Button("Restore", "undo")
        self.restore_button.setToolTip("Back to exactly what the editor proposed")
        self.restore_button.clicked.connect(lambda: self.decide("restore"))
        verdict = QHBoxLayout()
        verdict.setSpacing(4)
        for w in (self.accept_button, self.reject_button, self.restore_button):
            verdict.addWidget(w)
        verdict.addStretch()
        chapters_head = QLabel("YouTube chapters")
        chapters_head.setObjectName("h2")
        self.chapters = QPlainTextEdit()
        self.chapters.setReadOnly(True)
        self.chapters.setFixedHeight(96)
        self.chapters.setToolTip("Written into the .txt beside the video, ready for the description")
        side = QWidget()
        col = QVBoxLayout(side)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(6)
        col.addWidget(list_head)
        col.addWidget(self.show_box)
        col.addWidget(self.items, 1)
        col.addWidget(inspector_head)
        col.addWidget(self.inspector)
        col.addLayout(verdict)
        col.addWidget(chapters_head)
        col.addWidget(self.chapters)
        side.setMinimumWidth(330)

        left = QWidget()
        lcol = QVBoxLayout(left)
        lcol.setContentsMargins(0, 0, 0, 0)
        lcol.setSpacing(6)
        lcol.addWidget(self.preview, 1)
        lcol.addLayout(transport)
        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.setHandleWidth(6)
        self.split.addWidget(left)
        self.split.addWidget(side)
        self.split.setStretchFactor(0, 3)
        self.split.setStretchFactor(1, 2)

        self.timeline = LongTimeline()
        self.timeline.seek.connect(self.seek)
        self.timeline.toggled.connect(self.flip)
        legend = QLabel("<span style='color:#34d399'>■</span> kept &nbsp; <span style='color:#f87171'>■</span> cut "
                        "&nbsp; <span style='color:#fbbf24'>▼</span> zoom &nbsp; <span style='color:#e5e7eb'>┆</span> "
                        "static &nbsp; <span style='color:#60a5fa'>⚑</span> chapter &nbsp;·&nbsp; under the close-up: "
                        "<span style='color:#9ca3af'>▬</span> talk <span style='color:#fbbf24'>|</span> laugh "
                        "<span style='color:#f87171'>|</span> death <span style='color:#34d399'>|</span> kill "
                        "<span style='color:#60a5fa'>▬</span> still screen <span style='color:#c084fc'>▬</span> boss "
                        "bar <span style='color:#e5e7eb'>|</span> scene change &nbsp;·&nbsp; right-click a part to "
                        "keep or cut it")
        legend.setObjectName("mute")
        legend.setWordWrap(True)

        page = QVBoxLayout(self)
        page.setContentsMargins(20, 12, 20, 12)
        page.setSpacing(6)
        page.addLayout(head)
        page.addWidget(self.summary)
        page.addWidget(self.progress_row)
        page.addWidget(self.split, 1)
        page.addWidget(self.build_golden_panel())
        page.addWidget(self.timeline)
        page.addWidget(legend)
        self.legend = legend

        for key, action in (("Space", self.toggle_play), ("Left", lambda: self.jump(-JUMP)),
                            ("Right", lambda: self.jump(JUMP)), ("C", lambda: self.flip(self.current_segment())),
                            ("S", self.split_here), ("Z", self.zoom_here), ("Up", lambda: self.step(-1)),
                            ("Down", lambda: self.step(1)), ("Ctrl+Z", self.undo), ("Ctrl+Y", self.redo),
                            ("Ctrl+Shift+Z", self.redo), ("G", self.golden_keep), ("N", self.next_review)):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(action)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)    # the page can hold the keys when nothing in it does
        self.set_enabled()

    # ---- opening a stream
    def open(self, sid):
        session = self.library.session(sid)
        if session is None:
            return
        if sid != self.sid:
            self.busy = ""
            self.progress_row.hide()
        self.sid = sid
        self.full_title = "Long video  ·  " + (session["name"] or "")
        self.fit_title()
        self.preview.facecam = parse_facecam(session["facecam"])
        source = session["source"] or ""
        if source != self.source:
            self.source = source
            self.preview.frame = QImage()
            self.player.stop()
            if source and os.path.exists(source):
                self.preview.note = "Loading the stream…"
                self.player.setSource(QUrl.fromLocalFile(source))
            else:
                self.preview.note = "The stream's video file is missing, so it cannot be previewed or made."
                self.player.setSource(QUrl())
        self.decisions = long_decisions(sid, session)
        self.selected = None
        self.load_events(sid)
        self.edit = convert.view(self.decisions) if self.decisions else None
        if self.edit:
            self.pick(self.length, self.edit.get("minutes", 0))
            self.pick(self.planner_box, self.decisions.doc.get("planner", "classic"))
            self.pick(self.style_box, self.edit.get("style", "genre"))
            self.refresh()
            self.seek(self.edit["segments"][next((i for i, s in enumerate(self.edit["segments"]) if s["keep"]), 0)]
                      ["a"])
        else:
            self.refresh()
            if source and os.path.exists(source) and not self.busy:
                self.plan_again()           # the first visit plans it with the defaults

    def fit_title(self):
        """The stream's name shortened to the room there is, so it never pushes the buttons off."""
        room = max(self.title.width() - 8, 80)
        metrics = self.title.fontMetrics()
        text = self.full_title
        if metrics.horizontalAdvance(text) > room and metrics.horizontalAdvance("Long video  ·  Long") > room:
            text = "Long video"         # no room for the stream's name: the page's own name, whole
        self.title.setText(metrics.elidedText(text, Qt.TextElideMode.ElideRight, room))
        self.title.setToolTip(self.full_title)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_title()

    @staticmethod
    def pick(box, value):
        i = box.findData(value)
        if i >= 0:
            box.setCurrentIndex(i)

    # ---- golden excerpts
    def build_golden_panel(self):
        panel = QWidget()
        row = QHBoxLayout(panel)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.golden_name = QLineEdit()
        self.golden_name.setPlaceholderText("Name, e.g. boss-fight")
        self.golden_name.setMaximumWidth(190)
        self.golden_name.returnPressed.connect(self.setFocus)          # so G marks again instead of typing a g
        self.golden_length = QComboBox()
        for label, seconds in EXCERPT_LENGTHS:
            self.golden_length.addItem(label, seconds)
        self.golden_length.setCurrentIndex(1)
        self.golden_length.currentIndexChanged.connect(lambda _: self.golden_resize())
        start = Button("Start here", "markin")
        start.setToolTip("The excerpt starts at the playhead")
        start.clicked.connect(self.golden_start)
        self.golden_keep_button = Button("Keep from here  G", "check")
        self.golden_keep_button.setToolTip("Press at the start of what you would keep, and again at its end (G)")
        self.golden_keep_button.clicked.connect(self.golden_keep)
        undo = Button("", "undo")
        undo.setToolTip("Remove the last kept stretch")
        undo.clicked.connect(self.golden_undo)
        save = Button("Save excerpt", "export", primary=True)
        save.clicked.connect(self.golden_save)
        score = Button("Score the planners", "spark")
        score.setToolTip("Runs both planners and shows how well each agrees with your saved excerpts")
        score.clicked.connect(lambda: self.sid and self.score_golden.emit(self.sid))
        done = Button("Close", "x")
        done.clicked.connect(lambda: self.golden_mode(False))
        self.golden_note = QLabel("")
        self.golden_note.setObjectName("mute")
        self.golden_note.setWordWrap(True)
        for w in (self.golden_name, start, self.golden_length, self.golden_keep_button, undo, save, score, done):
            row.addWidget(w)
        row.addWidget(self.golden_note, 1)
        panel.hide()
        self.golden_panel = panel
        return panel

    def golden_mode(self, on=True):
        """Marking: the plan hidden (the list, the inspector, the colours), the raw stream playing as it is."""
        on = bool(on) and bool(self.sid)
        self.golden_panel.setVisible(on)
        self.split.widget(1).setVisible(not on)
        self.legend.setVisible(not on)
        self.summary.setVisible(not on)
        self.preview.blind = self.timeline.blind = on
        if on:
            self.play_edit.setChecked(False)
            self.timeline.golden = self.timeline.golden or {"start": self.preview.t, "end": 0.0, "keep": [],
                                                            "open": None}
            self.golden_resize()
        else:
            self.timeline.golden = None
        self.play_edit.setEnabled(not on)
        if on:
            self.setFocus()                     # G works straight away: the keys go to this page
        for w in (self.keep_here, self.split_button, self.zoom_button, self.reset_button, self.undo_button,
                  self.redo_button):
            w.setVisible(not on)
        self.preview.update()
        self.timeline.update()
        self.golden_show()

    def golden_start(self):
        if self.timeline.golden is not None:
            self.timeline.golden.update(start=self.preview.t, keep=[], open=None)
            self.golden_resize()

    def golden_resize(self):
        g = self.timeline.golden
        if g is not None:
            g["end"] = min(g["start"] + self.golden_length.currentData(), self.edit["duration"] if self.edit else 1e9)
            g["keep"] = [[max(a, g["start"]), min(b, g["end"])] for a, b in g["keep"] if b > g["start"] and
                         a < g["end"]]
            self.timeline.update()
            self.golden_show()

    def golden_keep(self):
        g = self.timeline.golden
        if g is None:
            return
        t = self.preview.t
        if g["open"] is None:
            if not g["start"] <= t < g["end"]:
                self.say.emit("The playhead is outside the excerpt (%s to %s). Press Start here to begin the excerpt "
                              "where you are." % (stamp(g["start"]), stamp(g["end"])), "info")
                return
            g["open"] = t
        else:
            a, b = sorted((g["open"], min(max(t, g["start"]), g["end"])))
            if b - a >= .3:
                g["keep"].append([a, b])
            g["open"] = None
        self.timeline.update()
        self.golden_show()

    def golden_undo(self):
        g = self.timeline.golden
        if g and g["keep"]:
            g["keep"].pop()
            self.timeline.update()
            self.golden_show()

    def golden_show(self):
        g = self.timeline.golden
        if g is None:
            return
        kept = sum(b - a for a, b in g["keep"])
        self.golden_keep_button.setText("Stop keeping  G" if g["open"] is not None else "Keep from here  G")
        self.golden_note.setText("Excerpt %s to %s · %d kept stretches, %s of %s%s" % (
            stamp(g["start"]), stamp(g["end"]), len(g["keep"]), span(kept), span(g["end"] - g["start"]),
            " · keeping since %s" % stamp(g["open"]) if g["open"] is not None else ""))

    def golden_save(self):
        from ..editor import golden
        g = self.timeline.golden
        name = self.golden_name.text().strip()
        if g is None or not self.sid:
            return
        if not name:
            self.say.emit("Give the excerpt a name first, e.g. boss-fight", "info")
            return
        if g["open"] is not None:
            self.golden_keep()                       # a stretch still open ends at the playhead
        path = golden.save({"name": name, "sid": self.sid, "start": g["start"], "end": g["end"], "keep": g["keep"]})
        self.say.emit("Saved the golden excerpt \"%s\" (%d kept stretches)" % (os.path.basename(path)[:-5],
                                                                               len(g["keep"])), "good")

    def golden_done(self, result):
        if "error" in result:
            self.golden_note.setText("Scoring failed: " + result["error"])
            return
        lines = ["%s: classic %.2f, context-aware %.2f" % (name, s["classic"]["f1"], s["context"]["f1"])
                 for name, s in result.get("scores", {}).items()]
        self.golden_note.setText(" · ".join(lines + [result.get("why", "")]))

    def leave(self):
        self.player.pause()

    # ---- jobs
    def plan_again(self):
        if not self.sid or self.busy:
            return
        self.busy = "plan"
        self.show_progress(0.0, "Planning: finding the talking in the whole stream")
        self.plan.emit(self.sid, self.length.currentData(), self.style_box.currentData(),
                       self.planner_box.currentData())
        self.set_enabled()

    def make_video(self):
        if not self.sid or self.busy or not self.decisions:
            return
        if not self.made["parts"]:
            self.say.emit("Every part is cut. Keep at least one part first.", "bad")
            return
        self.player.pause()
        self.busy = "make"
        self.show_progress(0.0, "Making the video")
        self.make.emit(self.sid)
        self.set_enabled()

    def show_progress(self, value, note):
        self.progress_row.show()
        self.bar.setValue(int(value * 1000))
        self.bar_note.setText(note)

    def load_events(self, sid):
        self.events = signals.load(sid)
        self.event_index = {e["id"]: e for e in self.events or ()}
        self.timeline.events = self.events

    def events_done(self, sid, result):
        if sid != self.sid:
            return
        self.reading = ""
        self.progress_row.hide()
        if "error" not in result:
            self.decisions = long_decisions(sid, self.library.session(sid))
            self.load_events(sid)
            self.refresh()
        self.set_enabled()

    def words_done(self, sid, result):
        if sid != self.sid:
            return
        self.reading = ""
        self.progress_row.hide()
        self.set_enabled()

    def progress(self, job, sid, stage, value, note):
        if sid != self.sid:
            return
        if job in ("events", "words"):              # background reading: editing carries on meanwhile
            self.reading = job
            self.show_progress(value, "%s: %s  %d%%" % (stage, note, value * 100) if note else
                               "%s  %d%%" % (stage, value * 100))
            self.set_enabled()
            return
        self.busy = self.busy or ("plan" if job == "longplan" else "make")
        self.show_progress(value, "%s: %s  %d%%" % (stage, note, value * 100) if note else
                           "%s  %d%%" % (stage, value * 100))
        self.set_enabled()

    def plan_done(self, sid, result):
        if sid != self.sid:
            return
        self.busy = ""
        self.progress_row.hide()
        if "error" in result or "cancelled" in result:
            self.say.emit(result.get("error") or "Planning stopped", "bad")
            self.set_enabled()
            return
        self.open(sid)

    def made_done(self, sid, result):
        if sid != self.sid:
            return
        self.busy = ""
        self.progress_row.hide()
        self.set_enabled()

    # ---- the plan on screen
    def refresh(self):
        self.edit = convert.view(self.decisions) if self.decisions else None
        self.made = decisions_model.to_render(self.decisions) if self.decisions else {"parts": []}
        self.preview.edit = self.timeline.edit = self.edit
        self.fill_list()
        self.write_summary()
        self.chapters.setPlainText(longform.chapters_text(self.made["chapters"], self.made["parts"])
                                   if self.edit and self.made["parts"] else "")
        if self.edit and not self.chapters.toPlainText():
            self.chapters.setPlaceholderText("Fewer than three big moments far enough apart, so no chapters.")
        self.update_here()
        self.set_enabled()
        self.timeline.update()
        self.preview.update()

    def write_summary(self):
        if not self.edit:
            self.summary.setText("Planning shows every part of the stream it keeps and cuts, and why, before "
                                 "anything is made." if not self.busy else "")
            return
        s = decisions_model.summary(self.decisions)
        style = dict((key, label) for label, key in longform.STYLE_NAMES).get(self.edit.get("style"), "")
        text = ("Stream %s  →  video <b>%s</b>  ·  %d parts kept  ·  %d cuts take out %s  ·  %d zooms  ·  "
                "%d static  ·  %d chapters" % (stamp(s["stream"]), stamp(s["kept"]), s["parts"], s["cuts"],
                                               stamp(s["cut"]), s["zooms"], s["glitches"],
                                               len(self.chapters_lines())))
        found = self.decisions.doc.get("identified")
        if found and not found["ask"]:
            text += "  ·  <b>%s</b>, edited as %s (%s)%s" % (
                found["name"] or found["category"], found["category"].replace("-", " "), found["evidence"],
                ", " + style.lower() if style else "")
        elif found:
            text += ("  ·  <span style='color:%s'>Game not identified (%s). Set it with the game picker on the clips "
                     "page, then plan again.</span>" % (ZOOM.name(), found["evidence"]))
        elif self.edit.get("kind"):
            text += "  ·  edited as <b>%s</b>%s" % (self.edit["kind"], ", " + style.lower() if style else "")
        if s["changed"]:
            text += "  ·  <span style='color:%s'>%d changed by you</span>" % (ZOOM.name(), s["changed"])
        if s["review"]:
            text += "  ·  %d proposed with low confidence" % s["review"]
        self.summary.setText(text)

    def chapters_lines(self):
        if not self.edit or not self.made["parts"]:
            return []
        return [x for x in longform.chapters_text(self.made["chapters"], self.made["parts"]).splitlines() if x]

    def rows(self):
        """Everything in time order: (time, kind, index)."""
        out = [(s["a"], "keep" if s["keep"] else "cut", i) for i, s in enumerate(self.edit["segments"])]
        out += [(z["t"], "zoom", i) for i, z in enumerate(self.edit["zooms"])]
        out += [(g["t"], "glitch", i) for i, g in enumerate(self.edit["glitches"])]
        return sorted(out)

    def fill_list(self):
        self.items.blockSignals(True)
        at = self.items.verticalScrollBar().value()
        self.items.clear()
        if self.edit:
            show = self.show_box.options[self.show_box.index][1]
            for t, kind, i in self.rows():
                if show and kind != show:
                    continue
                item = QListWidgetItem(self.row_text(kind, i))
                item.setData(Qt.ItemDataRole.UserRole, (kind, i))
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                on = self.edit["segments"][i]["keep"] if kind in ("keep", "cut") else \
                    self.edit["zooms" if kind == "zoom" else "glitches"][i]["on"]
                item.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
                # the kind is a coloured mark; the words stay readable (a page of red read like errors)
                item.setIcon(mark_icon({"keep": KEEP, "cut": CUT, "zoom": ZOOM, "glitch": STATIC}[kind]))
                item.setForeground(T.MUTE if kind == "cut" else T.TEXT)
                item.setToolTip(self.row_tip(kind, i))
                self.items.addItem(item)
        self.items.verticalScrollBar().setValue(at)
        self.items.blockSignals(False)

    def entry(self, kind, i):
        return self.edit["segments" if kind in ("keep", "cut") else "zooms" if kind == "zoom" else "glitches"][i]

    def row_text(self, kind, i):
        d = self.decisions.get(self.entry(kind, i)["id"])
        sure = "   %d%%" % round(d["confidence"] * 100) if d["confidence"] is not None else ""
        mine = "  (your change)" if d["state"] != "proposed" else "  \u2691 review" if d.get("review") else ""
        if kind in ("keep", "cut"):
            s = self.entry(kind, i)
            return "%s  %s – %s   %s   %s%s%s" % ("KEEP" if s["keep"] else "CUT ", stamp(s["a"]), stamp(s["b"]),
                                                  span(s["b"] - s["a"]), s["why"], sure, mine)
        x = self.entry(kind, i)
        gone = "   (in a cut part)" if longform.in_cut(self.edit, x["t"]) else ""
        return "%s  %s   %s%s%s%s" % ("ZOOM" if kind == "zoom" else "STATIC", stamp(x["t"]), x["why"], sure, mine,
                                      gone)

    def row_tip(self, kind, i):
        if kind in ("keep", "cut"):
            return "Ticked: in the video. Unticked: jump-cut away."
        return "Ticked: a snap zoom on the game here, the webcam left as it is." if kind == "zoom" else \
            "Ticked: a burst of TV static here, the way souls-like videos mark a death."

    def item_clicked(self, item):
        kind, i = item.data(Qt.ItemDataRole.UserRole)
        entry = self.entry(kind, i)
        self.seek(entry["a"] if kind in ("keep", "cut") else max(entry["t"] - 2, 0))
        self.selected = entry["id"]         # after the seek, which hands the inspector back to the playhead
        self.show_inspector()

    def item_changed(self, item):
        kind, i = item.data(Qt.ItemDataRole.UserRole)
        self.decisions.set_in_video(self.entry(kind, i)["id"], item.checkState() == Qt.CheckState.Checked)
        self.changed()

    def changed(self):
        self.refresh()                      # the decision plan saved itself and its history

    # ---- the inspector
    def shown_decision(self):
        if not self.decisions:
            return None
        if self.selected and self.decisions.get(self.selected):
            return self.decisions.get(self.selected)
        return self.decisions.at(self.preview.t)

    def show_inspector(self):
        d = self.shown_decision()
        for w in (self.accept_button, self.reject_button, self.restore_button):
            w.setEnabled(d is not None and self.busy != "make")
        if d is None:
            self.inspector.setText("<span style='color:%s'>Select a row, or move the playhead onto a part.</span>"
                                   % T.MUTE.name())
            return
        analysis = d.get("analysis") or ""
        if d.get("origin") == "user" or (d["confidence"] is None and d["state"] != "proposed"):
            sure = "none: you made this decision"
        elif analysis == "complete" and d.get("confidence") is not None and not str(d.get("origin") or "").startswith("rule"):
            sure = "%d%% from the visual read" % round(d["confidence"] * 100)
        elif analysis == "uncertain":
            sure = "uncertain: the picture was looked at and the scene was not clear"
        elif analysis == "incomplete":
            sure = "incomplete: the scene was not identified, so nothing was invented for it"
        else:
            sure = "not measured"
        state = {"proposed": "proposed by the editor", "accepted": "accepted", "rejected": "rejected",
                 "changed": "changed by you"}[d["state"]]
        effect = "in the video" if (decisions_model.in_video(d) if d["action"] in decisions_model.TIMELINE
                                    else decisions_model.effective(d)) else "not in the video"
        if d["action"] in decisions_model.TIMELINE:
            effect = ("this stretch is " + effect) if d["action"] != "CUT" or not decisions_model.effective(d) \
                else "this stretch is jump-cut away"
        visual = d.get("visual") or d.get("seen") or ""
        if not visual or visual == "–":
            visual = "not analysed" if d.get("analysis") != "complete" else "the read returned no description"
        heard = d.get("heard") or ""
        if heard in ("", "–", "silence") and d.get("analysis") != "complete":
            heard = "no listed sound; silence was not treated as a finished audio read"
        gameplay = d.get("gameplay") or ("not analysed" if d.get("analysis") != "complete" else "not named")
        story = d.get("story_note") or d.get("beat") or (
            "not read" if (self.decisions.doc.get("story_status") or "incomplete") != "complete" else "not named")
        lines = ["<b>%s</b> &nbsp;%s – %s (%s) &nbsp;·&nbsp; %s, %s" % (
                     decisions_model.NAMES[d["action"]].upper(), stamp(d["start"]), stamp(d["end"]),
                     span(d["end"] - d["start"]), state, effect),
                 "<b>Recommendation:</b> %s. %s" % (decisions_model.NAMES[d["action"]], d["reason"]),
                 "<b>Visual:</b> %s" % visual,
                 "<b>Audio:</b> %s" % heard,
                 "<b>Gameplay:</b> %s" % gameplay,
                 "<b>Story:</b> %s" % story,
                 "<b>Confidence:</b> %s" % sure + self.moment_text(d),
                 "<b>Game:</b> %s" % self.game_text(d),
                 "<b>Signals:</b> %s" % self.signals_text(d)]
        self.inspector.setText("<br>".join(lines))

    def signals_text(self, d):
        """The events under a decision, by kind: "talk x3 - laugh 0.72 - death screen"."""
        if self.events is None:
            return "<span style='color:%s'>%s</span>" % (
                T.MUTE.name(), "reading the stream..." if self.reading == "events" else "the stream has not been read yet")
        found = [self.event_index[i] for i in d["signals"] if i in self.event_index]
        if not found:
            found = [e for e in signals.overlapping(self.events, d["start"], d["end"]) if e["kind"] != "scene change"]
        if not found:
            return "no events stored under this stretch"
        kinds = {}
        for e in found:
            kinds.setdefault(e["kind"], []).append(e)
        parts = []
        for kind, group in sorted(kinds.items(), key=lambda kv: (ORDER.index(kv[0]) if kv[0] in ORDER else 50,
                                                                    -max(e["confidence"] for e in kv[1]))):
            name = EVENT_NAMES.get(kind, kind)
            parts.append(name + (" \u00d7%d" % len(group) if len(group) > 1 else "") +
                         (" %.2f" % group[0]["data"]["peak"] if len(group) == 1 and "peak" in group[0]["data"] else ""))
        return " \u00b7 ".join(parts[:8])

    def moment_text(self, d):
        """The moment score and its strongest parts, when the planner gave one."""
        if "moment" not in d:
            return ""
        top = sorted(d.get("scores", {}).items(), key=lambda kv: -kv[1])[:3]
        parts = ", ".join("%s %.0f%%" % (k, v * 100) for k, v in top if v > 0)
        flag = "<br><span style='color:%s'>\u2691 Unsure: kept for you to check. Keep it, or cut it.</span>" % \
            ZOOM.name() if d.get("review") and d["state"] == "proposed" else ""
        entertain = (d.get("scores") or {}).get("entertainment")
        play = (d.get("scores") or {}).get("gameplay")
        story_score = (d.get("scores") or {}).get("story")
        bits = []
        if d.get("analysis") == "complete":
            if play:
                bits.append("gameplay %.0f%%" % (play * 100))
            if story_score:
                bits.append("story %.0f%%" % (story_score * 100))
            if entertain:
                bits.append("entertainment %.0f%%" % (entertain * 100))
        extra = (" &nbsp;·&nbsp; " + ", ".join(bits)) if bits else ""
        if d.get("analysis") != "complete":
            return extra + flag
        return " &nbsp;·&nbsp; <b>Moment:</b> %.0f%%%s%s%s" % (
            d["moment"] * 100, " (" + parts + ")" if parts else "", extra, flag)

    def next_review(self):
        """To the next decision marked for review after the playhead (N)."""
        if not self.decisions:
            return
        waiting = sorted((d for d in self.decisions.timeline() if d.get("review") and d["state"] == "proposed"),
                         key=lambda d: d["start"])
        if not waiting:
            self.say.emit("Nothing left to review", "info")
            return
        nxt = next((d for d in waiting if d["start"] > self.preview.t + .5), waiting[0])
        self.seek(nxt["start"])
        self.selected = nxt["id"]
        self.show_inspector()

    def game_text(self, d):
        from .. import games
        found = self.decisions.doc.get("identified") or {}
        name = games.name_of(d["game"]) or found.get("name") or ""
        category = found.get("category", "").replace("-", " ")
        if name and category:
            return "%s (%s)" % (name, category)
        return name or category or self.decisions.doc.get("kind") or "not identified"

    def decide(self, verdict):
        d = self.shown_decision()
        if d is None or self.busy == "make":
            return
        {"accept": self.decisions.accept, "reject": self.decisions.reject,
         "restore": self.decisions.restore}[verdict](d["id"])
        self.changed()

    # ---- changing it
    def current_segment(self):
        return longform.segment_at(self.edit, self.preview.t) if self.edit else -1

    def flip(self, i):
        if self.preview.blind:
            return
        if not self.edit or i < 0 or self.busy == "make":
            return
        did = self.edit["segments"][i]["id"]
        self.decisions.toggle(did)
        self.changed()
        d = self.decisions.get(did)
        self.say.emit("%s %s to %s" % ("Kept" if decisions_model.in_video(d) else "Cut", stamp(d["start"]),
                                       stamp(d["end"])), "info")

    def split_here(self):
        if self.preview.blind:
            return
        if not self.edit or self.busy == "make":
            return
        if self.decisions.split(self.preview.t) is None:
            self.say.emit("Too close to the edge of the part to split here", "info")
            return
        self.changed()

    def zoom_here(self):
        if self.preview.blind:
            return
        if not self.edit or self.busy == "make":
            return
        if longform.in_cut(self.edit, self.preview.t):
            self.say.emit("This part is cut, so a zoom here would not show. Keep the part first.", "info")
            return
        self.selected = self.decisions.add("ZOOM", self.preview.t, self.preview.t + 1.5, "Added by you",
                                           params={"on": "game", "zoom": longform.ZOOM_GAME})
        self.changed()

    def reset(self):
        if self.preview.blind:
            return
        if not self.edit or self.busy == "make":
            return
        self.decisions.restore_all()
        self.changed()

    def undo(self):
        if self.decisions and self.busy != "make" and self.decisions.undo() is not None:
            self.changed()
        else:
            self.say.emit("Nothing to undo", "info")

    def redo(self):
        if self.decisions and self.busy != "make" and self.decisions.redo() is not None:
            self.changed()
        else:
            self.say.emit("Nothing to redo", "info")

    def set_enabled(self):
        ready = bool(self.edit) and not self.busy
        for w in (self.keep_here, self.split_button, self.zoom_button, self.reset_button, self.make_button):
            w.setEnabled(ready)
        self.undo_button.setEnabled(ready and bool(self.decisions and self.decisions.done))
        self.redo_button.setEnabled(ready and bool(self.decisions and self.decisions.undone))
        self.replan.setEnabled(bool(self.sid) and not self.busy and bool(self.source))
        self.words_button.setEnabled(bool(self.sid) and not self.busy and not self.reading and self.events is not None)
        if hasattr(self.make_button, "set_busy"):
            self.make_button.set_busy(self.busy == "make")
            self.replan.set_busy(self.busy == "plan")

    # ---- playing
    def set_play_edit(self, on):
        self.preview.play_edit = on
        if not on:
            self.set_rate(1.0)
        self.preview.update()

    def toggle_play(self):
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        elif self.source:
            if self.edit and self.play_edit.isChecked() and longform.in_cut(self.edit, self.preview.t):
                self.skip_cut(self.preview.t)
            self.player.play()

    def on_playing(self, state):
        self.play_button.icon_name = "pause" if state == QMediaPlayer.PlaybackState.PlayingState else "play"
        self.play_button.update()

    def media_ready(self, status):
        if status == QMediaPlayer.MediaStatus.LoadedMedia and self.start_at is not None:
            t, self.start_at = self.start_at, None
            self.seek(t)

    def seek(self, t):
        t = max(float(t), 0.0)
        self.heading = None
        self.selected = None                # the inspector follows the playhead again
        if self.player.mediaStatus() in (QMediaPlayer.MediaStatus.NoMedia, QMediaPlayer.MediaStatus.LoadingMedia):
            self.start_at = t
        else:
            self.player.setPosition(int(t * 1000))
            if self.player.playbackState() == QMediaPlayer.PlaybackState.StoppedState:
                self.player.pause()         # paused, not stopped, so the frame there is shown
        self.show_time(t)

    def jump(self, by):
        self.seek(self.preview.t + by)

    def step(self, by):
        """To the start of the part before or after this one."""
        if not self.edit:
            return
        i = min(max(self.current_segment() + by, 0), len(self.edit["segments"]) - 1)
        self.seek(self.edit["segments"][i]["a"])

    def skip_cut(self, t):
        """Over the cut part at t to the next kept part, the way the video jumps."""
        nxt = next((s["a"] for s in self.edit["segments"] if s["keep"] and s["a"] >= t - .05), None)
        if nxt is None:
            self.player.pause()
            return
        self.heading = nxt
        self.player.setPosition(int(nxt * 1000) + 20)

    def on_position(self, ms):
        t = ms / 1000
        if self.heading is not None:
            if t < self.heading - .5 or t > self.heading + 3:
                return                      # the seek over the cut has not arrived yet
            self.heading = None
        playing = self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        if playing and self.edit and self.play_edit.isChecked() and longform.in_cut(self.edit, t):
            self.skip_cut(t)
            return
        self.set_rate(self.speed_at(t) if self.play_edit.isChecked() else 1.0)
        self.show_time(t)

    def speed_at(self, t):
        """How fast the edit plays at stream time t: a sped-up (COMPRESS) stretch plays faster."""
        if not self.edit:
            return 1.0
        i = longform.segment_at(self.edit, t)
        return float(self.edit["segments"][i].get("speed", 1.0)) if i >= 0 else 1.0

    def set_rate(self, rate):
        if abs(self.player.playbackRate() - rate) > 1e-3:
            self.player.setPlaybackRate(rate)

    def show_time(self, t):
        self.preview.t = self.timeline.t = t
        out = longform.to_output(t, self.made["parts"]) if self.made["parts"] else None
        total = longform.output_length(self.made["parts"])
        self.time_label.setText("Stream %s  ·  video %s / %s" % (stamp(t), stamp(out) if out is not None else "cut",
                                                                  stamp(total)))
        self.update_here()
        self.timeline.update()
        self.preview.update()

    def update_here(self):
        self.show_inspector()
        self.update_keep_button()

    def update_keep_button(self):
        i = self.current_segment()
        keep = i >= 0 and self.edit["segments"][i]["keep"]
        self.keep_here.setText("Cut this part" if keep else "Keep this part")
        self.keep_here.icon_name = "cut" if keep else "check"
        self.keep_here.update()
