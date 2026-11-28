"""Settings, laid out so a setting is easy to find and hard to lose.

A side menu follows the page as it scrolls and glides to a section when clicked. A search box narrows the page to the
settings that match. Each setting is one row: what it is and what it does on the left, the control on the right.
Changes wait in a bar that slides up from the bottom (Save or Discard, Ctrl+S), so nothing is saved by accident and
nothing is lost by leaving the page. Folders are the exception: picking one saves it at once, as a file dialog should.
"""
import os

from PySide6.QtCore import QEasingCurve, QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QKeySequence, QLinearGradient, QPainter, QPen, QShortcut, QFont
from PySide6.QtWidgets import (QApplication, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QScrollArea,
                               QSlider, QSpinBox, QVBoxLayout, QWidget)

from .gamepicker import GamePicker
from ..paths import exports_dir
from ..version import VERSION
from . import theme as T
from .fx import MOTION, Button, Segmented, Toggle, alpha, draw_icon, font, glow, mix, panel, tween
from .premium import PremiumSection
from .window_modes import MODES

CONTROL_W = 330         # every control lines up on the right at this width


def choose(box, value, fallback=0):
    found = box.findData(value)
    box.setCurrentIndex(found if found >= 0 else fallback)


def level_text(value):
    """What a "what to look for" slider means, in words."""
    if value <= 0:
        return "Never"
    if value < 75:
        return "Less"
    if value <= 125:
        return "Normal"
    return "Most" if value >= 200 else "More"


class FolderRow(QWidget):
    """Shows a folder with a Choose button. An empty value means the app's automatic choice."""
    changed = Signal(str)

    def __init__(self, title, empty_text, can_reset=True):
        super().__init__()
        self.title, self.empty_text = title, empty_text
        self.path = ""
        self.text = QLineEdit(readOnly=True, placeholderText=empty_text)
        self.text.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        pick = Button("Choose", "folder")
        pick.clicked.connect(self.pick)
        self.reset = Button("Automatic", flat=True)
        self.reset.clicked.connect(lambda: self.set(""))
        self.reset.setVisible(False)
        self.can_reset = can_reset
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        row.addWidget(self.text, 1)
        row.addWidget(pick)
        row.addWidget(self.reset)

    def pick(self):
        start = self.path or os.path.expanduser("~")
        path = QFileDialog.getExistingDirectory(self, self.title, start)
        if path:
            self.set(os.path.normpath(path))

    def load(self, path):
        self.path = path
        self.text.setText(path)
        self.reset.setVisible(bool(path) and self.can_reset)

    def set(self, path):
        self.load(path)
        self.changed.emit(path)


class Row(QWidget):
    """One setting: its name and what it does on the left, its control on the right."""

    def __init__(self, title, hint, control, wide=False):
        super().__init__()
        self.words = (title + " " + hint).lower()
        self.hot = 0.0
        name = QLabel(title)
        name.setObjectName("h2")
        about = QLabel(hint)
        about.setObjectName("mute")
        about.setWordWrap(True)
        about.setVisible(bool(hint))
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addWidget(name)
        texts.addWidget(about)
        if wide:
            col = QVBoxLayout(self)
            col.setContentsMargins(14, 12, 14, 12)
            col.setSpacing(10)
            col.addLayout(texts)
            col.addWidget(control)
        else:
            row = QHBoxLayout(self)
            row.setContentsMargins(14, 10, 14, 10)
            row.setSpacing(18)
            row.addLayout(texts, 1)
            if not isinstance(control, Toggle):
                control.setFixedWidth(CONTROL_W)
            row.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)

    def enterEvent(self, event):
        tween(self, "hot", 1, 140)

    def leaveEvent(self, event):
        tween(self, "hot", 0, 260)

    def paintEvent(self, event):
        if self.hot > .01:
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(alpha(T.A1, 26 * self.hot))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(4, 2, -4, -2), 9, 9)


class Card(QWidget):
    """A section: an icon, a title, a line about it, and its rows with hairlines between them."""

    def __init__(self, title, icon, intro=""):
        super().__init__()
        self.title, self.icon = title, icon
        self.pulse = 0.0
        self.rows = []
        head = QLabel(title)
        head.setStyleSheet("font-size: 16px; font-weight: %d;" % (600 if T.flat() else 700))
        about = QLabel(intro)
        about.setObjectName("mute")
        about.setWordWrap(True)
        about.setVisible(bool(intro))
        top = QVBoxLayout()
        top.setContentsMargins(52, 0, 0, 0)
        top.setSpacing(2)
        top.addWidget(head)
        top.addWidget(about)
        self.body = QVBoxLayout()
        self.body.setSpacing(0)
        col = QVBoxLayout(self)
        col.setContentsMargins(14, 16, 14, 12)
        col.setSpacing(8)
        col.addLayout(top)
        col.addLayout(self.body)

    def add(self, title, hint, control, wide=False):
        row = Row(title, hint, control, wide)
        self.rows.append(row)
        self.body.addWidget(row)
        return row

    def filter(self, query):
        """Shows the rows that match, or all of them for an empty search. Returns whether anything shows."""
        q = query.strip().lower()
        shown = False
        for row in self.rows:
            on = not q or q in row.words or q in self.title.lower()
            row.setVisible(on)
            shown = shown or on
        self.setVisible(shown)
        return shown

    def flash(self):
        """A brief glow, so the eye lands on the section the side menu jumped to."""
        self.pulse = 1.0
        tween(self, "pulse", 0, 900, QEasingCurve.Type.OutCubic)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(7, 7, -7, -7)
        if self.pulse > .01:
            glow(p, r, 14, T.A2, self.pulse * 1.6, 8)
        panel(p, r, 14)
        badge = QRectF(r.x() + 14, r.y() + 12, 34, 34)
        if T.flat():            # a tinted well, the icon in the accent
            p.setBrush(alpha(T.A1, 30))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(badge, 9, 9)
            draw_icon(p, self.icon, badge.adjusted(9, 9, -9, -9), T.A2)
        else:
            g = QLinearGradient(badge.topLeft(), badge.bottomRight())
            g.setColorAt(0, T.A1)
            g.setColorAt(1, T.A2)
            p.setBrush(QBrush(g))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(badge, 10, 10)
            draw_icon(p, self.icon, badge.adjusted(8, 8, -8, -8), T.TEXT)
        p.setPen(QPen(alpha(T.LINE, 120), 1))
        shown = [row for row in self.rows if row.isVisible()]
        for row in shown[1:]:
            y = row.geometry().top() + .5
            p.drawLine(QPointF(r.x() + 18, y), QPointF(r.right() - 18, y))


class Swatches(QWidget):
    """The accent colours as dots, and one more for any colour of your own."""
    picked = Signal(str)
    SIZE, GAP = 26, 10

    def __init__(self):
        super().__init__()
        self.value = T.APPEARANCE["accent"]
        self.hover = -1
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        count = len(T.ACCENTS) + 1
        self.setFixedSize(count * (self.SIZE + self.GAP), self.SIZE + 10)
        self.setToolTip("\n".join(name for name, _ in T.ACCENTS) + "\nThe last one: any colour you like")

    def set(self, value):
        self.value = value
        self.update()

    def index_at(self, x):
        i = int(x // (self.SIZE + self.GAP))
        return i if 0 <= i <= len(T.ACCENTS) else -1

    def mouseMoveEvent(self, event):
        i = self.index_at(event.position().x())
        if i != self.hover:
            self.hover = i
            self.update()

    def leaveEvent(self, event):
        self.hover = -1
        self.update()

    def mousePressEvent(self, event):
        i = self.index_at(event.position().x())
        if i < 0:
            return
        if i < len(T.ACCENTS):
            self.picked.emit(T.ACCENTS[i][1])
            return
        from PySide6.QtWidgets import QColorDialog
        from PySide6.QtGui import QColor
        color = QColorDialog.getColor(QColor(self.value), self, "Your accent colour")
        if color.isValid():
            self.picked.emit(color.name())

    def paintEvent(self, event):
        from PySide6.QtGui import QColor
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        presets = [c for _, c in T.ACCENTS]
        for i in range(len(presets) + 1):
            c = QPointF(i * (self.SIZE + self.GAP) + self.SIZE / 2 + 4, self.height() / 2)
            own = i == len(presets)
            color = QColor(self.value if own and self.value not in presets else (presets[i] if not own else "#3a3d44"))
            chosen = (not own and presets[i] == self.value) or (own and self.value not in presets)
            if chosen or i == self.hover:
                p.setPen(QPen(T.TEXT if chosen else T.MUTE, 2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(c, self.SIZE / 2 + 3, self.SIZE / 2 + 3)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawEllipse(c, self.SIZE / 2 - 1, self.SIZE / 2 - 1)
            if own:
                p.setPen(QPen(T.TEXT, 2))
                p.drawLine(QPointF(c.x() - 5, c.y()), QPointF(c.x() + 5, c.y()))
                p.drawLine(QPointF(c.x(), c.y() - 5), QPointF(c.x(), c.y() + 5))


class SideNav(QWidget):
    """The settings' own menu. A pill glides to the section in view; clicking glides the page there."""
    picked = Signal(int)

    def __init__(self, items):
        super().__init__()
        self.items = items                  # [(title, icon)]
        self.index = 0
        self.pill = 0.0
        self.hover = -1
        self.hidden = set()
        self.setFixedWidth(220)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFont(font(13, QFont.Weight.Medium))
        self.setMinimumHeight(len(items) * 42 + 8)

    def set_index(self, i):
        if i != self.index:
            self.index = i
            tween(self, "pill", i, 260, QEasingCurve.Type.OutCubic)

    def row_at(self, y):
        i = int((y - 4) // 42)
        return i if 0 <= i < len(self.items) else -1

    def mouseMoveEvent(self, event):
        i = self.row_at(event.position().y())
        if i != self.hover:
            self.hover = i
            self.update()

    def leaveEvent(self, event):
        self.hover = -1
        self.update()

    def mousePressEvent(self, event):
        i = self.row_at(event.position().y())
        if i >= 0 and i not in self.hidden:
            self.set_index(i)
            self.picked.emit(i)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pill = QRectF(4, 4 + self.pill * 42, self.width() - 12, 38)
        if T.flat():
            p.setBrush(T.SURF_HI)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(pill, 8, 8)
            p.setBrush(T.A1)
        else:
            g = QLinearGradient(pill.topLeft(), pill.topRight())
            g.setColorAt(0, alpha(T.A1, 200))
            g.setColorAt(1, alpha(T.A2, 120))
            p.setBrush(QBrush(g))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(pill, 10, 10)
            p.setBrush(T.CAPTION)
        p.drawRoundedRect(QRectF(pill.x() + 2, pill.y() + 10, 3, 18), 1.5, 1.5)
        p.setFont(self.font())
        for i, (title, icon) in enumerate(self.items):
            r = QRectF(4, 4 + i * 42, self.width() - 12, 38)
            gone = i in self.hidden
            near = max(0.0, 1 - abs(self.pill - i))
            if i == self.hover and not gone and near < .5:
                p.setBrush(alpha(T.TEXT, 14))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(r, 10, 10)
            color = T.FAINT if gone else mix(T.MUTE, T.TEXT, max(near, .4 if i == self.hover else 0))
            shift = 3 if i == self.hover and not gone else 0
            draw_icon(p, icon, QRectF(r.x() + 14 + shift, r.center().y() - 8, 16, 16), color)
            p.setPen(color)
            room = int(r.width() - 48)
            p.drawText(QRectF(r.x() + 40 + shift, r.y(), r.width() - 44, r.height()), Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, room))


class SaveBar(QWidget):
    """Slides up from the bottom while there are unsaved changes."""
    save = Signal()
    discard = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.shown = 0.0
        self.beat = 0.0
        self.note = QLabel("You have unsaved changes")
        self.note.setStyleSheet("font-weight: 600;")
        self.undo = Button("Discard", "undo", flat=True)
        self.undo.clicked.connect(self.discard)
        self.keep = Button("Save changes", "check", primary=True)
        self.keep.setToolTip("Ctrl+S")
        self.keep.clicked.connect(self.save)
        row = QHBoxLayout(self)
        row.setContentsMargins(42, 8, 10, 8)
        row.setSpacing(4)
        row.addWidget(self.note, 1)
        row.addWidget(self.undo)
        row.addWidget(self.keep)
        self.setFixedSize(560, 64)
        self.hide()
        self.pulse = QTimer(self, interval=40, timeout=self.breathe)

    def breathe(self):
        self.beat = (self.beat + .05) % 2
        self.update()

    def present(self, on):
        if on and not self.isVisible():
            self.show()
            self.raise_()
            if MOTION.on:
                self.pulse.start()
        if not on:
            self.pulse.stop()
        tween(self, "shown", 1.0 if on else 0.0, 320 if on else 240,
              QEasingCurve.Type.OutBack if on else QEasingCurve.Type.InCubic, on_step=self.place)
        self.place()

    def place(self):
        parent = self.parent()
        x = (parent.width() - self.width()) / 2
        y = parent.height() - (self.height() + 18) * self.shown
        self.move(int(x), int(y))
        if self.shown <= .001 and self.isVisible():
            self.hide()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(6, 6, -6, -6)
        glow(p, r, 14, T.A2, 1.3, 6)
        panel(p, r, 14, T.surf(250), alpha(T.A2, 160))
        level = abs(1 - self.beat)            # a dot that breathes: something is waiting to be saved
        p.setBrush(mix(T.WARN, T.CAPTION, level))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(r.x() + 20, r.center().y()), 4 + level * 1.5, 4 + level * 1.5)


class SignIn(QObject):
    """Google's sign-in runs in the browser; this waits for it off the window's thread and reports back."""
    finished = Signal(dict)

    def start(self, client_id, client_secret):
        import threading
        from .. import youtube

        def run():
            try:
                self.finished.emit(youtube.sign_in(client_id, client_secret))
            except Exception as e:      # noqa: BLE001 - every failure is shown to the streamer
                self.finished.emit({"error": str(e)})
        threading.Thread(target=run, daemon=True).start()


CLOUD = "https://console.cloud.google.com"
YOUTUBE_HELP = (
    "<b>One-time setup, about 5 minutes.</b> YouTube only lets an app upload once you allow it, through a Google "
    "Cloud project of your own (free):"
    "<ol style='margin-left:-20px'>"
    "<li><a href='%(c)s/projectcreate'>Make a project</a>, then turn on "
    "<a href='%(c)s/apis/library/youtube.googleapis.com'>YouTube Data API v3</a> (press Enable).</li>"
    "<li><a href='%(c)s/auth/overview'>Google Auth Platform</a>: press Get started, choose External, and finish. "
    "In <b>Audience</b>, add your own Google account as a test user, then press <b>Publish app</b>, or the sign-in "
    "expires every 7 days.</li>"
    "<li><a href='%(c)s/auth/clients/create'>Create a client</a> of type <b>Desktop app</b>, then press "
    "<b>Download JSON</b>.</li>"
    "<li>Press <b>Load client file</b> below and pick that file (or paste the client ID and secret), then "
    "<b>Sign in with Google</b>. Google may say the app is not verified: it is your own project, so choose "
    "Advanced, then Go to it.</li></ol>") % {"c": CLOUD}


class SettingsPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.w = window
        self.loading = False
        self.jumping = False
        self.build_controls()
        title = QLabel("Settings")
        title.setObjectName("h1")
        subtitle = QLabel("Changes wait in the bar at the bottom until you save them. Folders save as soon as you "
                          "pick one.")
        subtitle.setObjectName("mute")
        self.search = QLineEdit(placeholderText="Search settings: game, captions, OBS...")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(300)
        self.search.textChanged.connect(self.filter)
        head = QHBoxLayout()
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addWidget(title)
        texts.addWidget(subtitle)
        head.addLayout(texts, 1)
        head.addWidget(self.search, 0, Qt.AlignmentFlag.AlignBottom)

        self.cards = self.build_cards()
        body = QWidget()
        col = QVBoxLayout(body)
        col.setContentsMargins(0, 0, 8, 90)       # room under the last card for the save bar
        col.setSpacing(4)
        for card in self.cards:
            col.addWidget(card)
        self.nothing = QLabel("No setting matches that search.")
        self.nothing.setObjectName("mute")
        self.nothing.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.nothing.hide()
        col.addWidget(self.nothing)
        col.addStretch()
        self.scroll = QScrollArea()
        self.scroll.setWidget(body)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.verticalScrollBar().valueChanged.connect(self.spy)
        self.scroll_pos = 0.0
        self.nav = SideNav([(getattr(c, "short", c.title), c.icon) for c in self.cards])
        self.nav.picked.connect(self.jump)
        side = QVBoxLayout()
        side.addWidget(self.nav)
        side.addStretch()
        main = QHBoxLayout()
        main.setSpacing(14)
        main.addLayout(side)
        main.addWidget(self.scroll, 1)
        page = QVBoxLayout(self)
        page.setContentsMargins(24, 20, 24, 0)
        page.setSpacing(14)
        page.addLayout(head)
        page.addLayout(main, 1)

        self.bar = SaveBar(self)
        self.bar.save.connect(self.save)
        self.bar.discard.connect(self.discard)
        shortcut = QShortcut(QKeySequence("Ctrl+S"), self)
        shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        shortcut.activated.connect(lambda: self.dirty() and self.save())
        self.load()

    # ---- controls
    def build_controls(self):
        self.host = QLineEdit()
        self.port = QSpinBox(maximum=65535)
        self.password = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        self.gemini_key = QLineEdit(echoMode=QLineEdit.EchoMode.Password, placeholderText="paste your free key")
        self.groq_key = QLineEdit(echoMode=QLineEdit.EchoMode.Password, placeholderText="optional: paste your free key")
        self.twitch = QLineEdit(placeholderText="your channel name")
        self.kick = QLineEdit(placeholderText="your channel name or chatroom ID")
        self.youtube = QLineEdit(placeholderText="this stream's live link")
        self.model = QComboBox()
        from ..transcribe import pc_summary, strong_pc
        picked = "Studio" if strong_pc() else "Standard"
        for label, value in (("Auto: Hinglish for Hindi streams, else %s" % picked, "auto"),
                             ("Hinglish: free, on this PC, made for Hinglish (1.6 GB)", "hinglish"),
                             ("Studio: game sound removed, large model (3 GB)", "studio"),
                             ("AI: Gemini, free key (best for Hinglish)", "ai"),
                             ("Standard (1.6 GB download)", "large-v3-turbo"), ("Balanced (medium)", "medium"),
                             ("Fast (small, weak on Hinglish)", "small")):
            self.model.addItem(label, value)
        self.model.setToolTip("This PC: %s. Hinglish is Whisper retrained on Hindi and Hinglish speech: it writes "
                              "Hinglish in Roman letters with exact word timings, as fast as Standard, with no key or "
                              "limit. It is used for streams set to Hindi / Hinglish with Roman letters on. Studio takes the game sound out before listening, so game characters "
                              "and music stop turning into captions, and uses the large model, which hears Hindi and "
                              "Hinglish better. It is about 3 times slower, so Auto picks it only on a PC with 12 or "
                              "more threads and 16 GB memory, or an NVIDIA card." % pc_summary())
        self.language = QComboBox()
        for label, value in (("Detect by itself", ""), ("Hindi / Hinglish", "hi"), ("English", "en"),
                             ("Bengali", "bn"), ("Assamese", "as"), ("Tamil", "ta"), ("Telugu", "te"),
                             ("Marathi", "mr")):
            self.language.addItem(label, value)
        self.caption_mode = QComboBox()
        self.caption_mode.addItem("Same language as spoken", "spoken")
        self.caption_mode.addItem("Translate to English", "english")
        self.game = GamePicker("Find it by itself")
        self.wants, self.want_labels = {}, {}
        for key in ("funny", "kills", "deaths", "hype"):
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(0, 200)
            slider.setSingleStep(25)
            slider.setPageStep(25)
            label = QLabel("Normal")
            label.setFixedWidth(64)
            label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            label.setStyleSheet("color: %s; font-weight: 600;" % (T.TEXT if T.flat() else T.A1).name())
            slider.valueChanged.connect(lambda v, label=label: label.setText(level_text(v)))
            self.wants[key], self.want_labels[key] = slider, label
        self.roman = Toggle("")
        self.clips = QSpinBox(minimum=1, maximum=40)
        self.tighten = Toggle("")
        self.length = QSpinBox(minimum=15, maximum=59, suffix=" s")
        self.size = QComboBox()
        for label, value in (("720 x 1280 (smaller files)", "720"), ("1080 x 1920 (standard)", "1080"),
                             ("1440 x 2560 (sharpest after upload)", "1440")):
            self.size.addItem(label, value)
        self.fps = QComboBox()
        for label, value in (("Match the stream (up to 60)", "source"), ("60 fps", "60"),
                             ("30 fps (faster export)", "30"), ("24 fps", "24")):
            self.fps.addItem(label, value)
        self.enhance = QComboBox()
        for label, value in (("Leave it as it is", "off"), ("Clean up and sharpen (fast)", "auto"),
                             ("AI upscale (best, a few minutes per clip)", "ai")):
            self.enhance.addItem(label, value)
        self.motion = Toggle("")
        T.set_appearance(self.w.settings.get("appearance"))
        self.swatches = Swatches()
        self.swatches.picked.connect(lambda c: self.appearance_changed(accent=c))
        self.tone = Segmented([(v["label"], k) for k, v in T.TONES.items()])
        self.tone.changed.connect(lambda v: self.appearance_changed(tone=v))
        self.text_choice = Segmented([(label, key) for label, key, _ in T.TEXT_SIZES])
        self.text_choice.changed.connect(lambda v: self.appearance_changed(text=v))
        self.corners = Segmented([(label, key) for label, key, _ in T.CORNERS])
        self.corners.changed.connect(lambda v: self.appearance_changed(corners=v))
        self.density = Segmented([(label, key) for label, key, _ in T.DENSITY])
        self.density.changed.connect(lambda v: self.appearance_changed(density=v))
        for box in (self.tone, self.text_choice, self.corners, self.density):
            box.setMinimumWidth(300)
        self.glow = Toggle("")
        self.glow.toggled.connect(lambda on: self.loading_look or self.appearance_changed(glow=on))
        self.reset_look = Button("Back to the default look", "undo")
        self.reset_look.clicked.connect(self.reset_appearance)
        self.loading_look = False
        self.show_appearance()
        self.look = QComboBox()
        for key, look in T.LOOKS.items():
            self.look.addItem(look["label"], key)
        self.look.setCurrentIndex(max(self.look.findData(self.w.settings.get("look")), 0))
        self.look.currentIndexChanged.connect(lambda _: self.look_changed())
        self.window_mode = QComboBox()
        for label, value in MODES:
            self.window_mode.addItem(label, value)
        self.window_mode.setCurrentIndex(max(self.window_mode.findData(self.w.modes.mode), 0))
        self.window_mode.currentIndexChanged.connect(lambda _: self.w.modes.set_mode(self.window_mode.currentData()))
        self.w.modes.mode_changed.connect(self.show_window_mode)
        self.close_tray = Toggle("")
        self.esc_tray = Toggle("")
        self.close_tray.setChecked(bool(self.w.settings.get("close_to_tray")))
        self.esc_tray.setChecked(bool(self.w.settings.get("esc_to_tray")))
        self.close_tray.toggled.connect(lambda on: self.tray_changed("close_to_tray", on))
        self.esc_tray.toggled.connect(lambda on: self.tray_changed("esc_to_tray", on))
        self.esc_ask = Toggle("")
        self.esc_ask.setChecked(self.w.settings.get("esc_ask") is not False)
        self.esc_ask.toggled.connect(lambda on: self.tray_changed("esc_ask", on))
        self.yt_help = QLabel(YOUTUBE_HELP)
        self.yt_help.setObjectName("mute")
        self.yt_help.setWordWrap(True)
        self.yt_help.setTextFormat(Qt.TextFormat.RichText)
        self.yt_help.setOpenExternalLinks(True)
        self.yt_help.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.yt_client = QLineEdit(placeholderText="something.apps.googleusercontent.com")
        self.yt_secret = QLineEdit(echoMode=QLineEdit.EchoMode.Password, placeholderText="GOCSPX-...")
        self.yt_sign = Button("Sign in with Google", "link", primary=True)
        self.yt_sign.clicked.connect(self.youtube_sign_in)
        self.yt_out = Button("Sign out", "x")
        self.yt_out.clicked.connect(self.youtube_sign_out)
        self.yt_file = Button("Load client file", "file")
        self.yt_file.setToolTip("The JSON file Google Cloud downloads for your Desktop app client")
        self.yt_file.clicked.connect(self.youtube_client_file)
        self.yt_status = QLabel("")
        self.yt_status.setObjectName("mute")
        self.yt_status.setWordWrap(True)
        self.yt_account = QWidget()
        row = QHBoxLayout(self.yt_account)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self.yt_file)
        row.addWidget(self.yt_sign)
        row.addWidget(self.yt_out)
        row.addWidget(self.yt_status, 1)
        self.yt_privacy = QComboBox()
        for label, value in (("Public", "public"), ("Unlisted", "unlisted"), ("Private", "private")):
            self.yt_privacy.addItem(label, value)
        self.yt_auto = Toggle("")
        self.yt_gap = QComboBox()
        for label, value in (("Right away", 0), ("One every 2 hours", 2), ("One every 4 hours", 4),
                             ("One every 8 hours", 8), ("One every 12 hours", 12), ("One a day", 24)):
            self.yt_gap.addItem(label, value)
        self.signing = SignIn()
        self.signing.finished.connect(self.youtube_signed_in)
        self.check = Button("Check for updates", "down")
        self.check.clicked.connect(self.check_updates)
        self.w.updater.nothing.connect(lambda: self.check.busy and self.check.done("You're up to date"))
        self.w.updater.found.connect(lambda _: self.check.set_busy(False))
        self.w.updater.failed.connect(lambda _: self.check.set_busy(False))
        self.premium = PremiumSection(self.w.hub)
        self.premium.upgrade.connect(lambda: self.w.upgrade())
        self.downloads = FolderRow("Save past streams to", "Automatic: a drive with enough space")
        self.downloads.load(self.w.settings.get("downloads_folder"))
        self.downloads.changed.connect(lambda path: self.folder_changed("downloads_folder", path))
        self.exports = FolderRow("Save clips to", exports_dir())
        self.exports.load(self.w.settings.get("exports_folder"))
        self.exports.changed.connect(lambda path: self.folder_changed("exports_folder", path))
        from ..popups import default_folder
        self.popups_dir = FolderRow("Kill and death pop-ups", default_folder())
        self.popups_dir.load(self.w.settings.get("popups_folder"))
        self.popups_dir.changed.connect(lambda path: self.folder_changed("popups_folder", path))
        for box in (self.host, self.password, self.twitch, self.kick, self.youtube, self.gemini_key, self.groq_key,
                    self.yt_client, self.yt_secret):
            box.textChanged.connect(self.changed)
        for box in (self.model, self.language, self.caption_mode, self.size, self.fps, self.enhance, self.yt_privacy,
                    self.yt_gap):
            box.currentIndexChanged.connect(self.changed)
        self.yt_auto.toggled.connect(self.changed)
        for box in (self.port, self.clips, self.length):
            box.valueChanged.connect(self.changed)
        for widget in (self.roman, self.motion, self.tighten):
            widget.toggled.connect(self.changed)
        for slider in self.wants.values():
            slider.valueChanged.connect(self.changed)
        self.game.changed.connect(self.changed)

    def build_cards(self):
        def slider_row(key):
            box = QWidget()
            row = QHBoxLayout(box)
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(self.wants[key], 1)
            row.addWidget(self.want_labels[key])
            return box

        game = Card("Game", "target", "Valorant is read straight from its HUD. Shooters, MOBAs, football and "
                                      "fighting games learn your kill, goal or K.O. notice once: mark two in the "
                                      "review desk. Story games, old classics, podcasts, Just Chatting and IRL "
                                      "streams are clipped from your voice, laughter and chat.")
        game.add("Main game", "Used when a stream's title does not name its game or kind of stream. Each stream can "
                              "still be changed in the review desk.", self.game, wide=True)
        clips = Card("Clips", "film", "What gets clipped, and how much of it is ready the moment analysis finishes.")
        for key, title, hint in (("kills", "Kills and clutches", "Every round with your kills, named Kill to Ace"),
                                 ("deaths", "Deaths", "Every death; the ones you react to rank first"),
                                 ("funny", "Funny moments", "When you laugh"),
                                 ("hype", "Loud or busy-chat moments", "Your voice jumping, or chat going off")):
            clips.add(title, hint, slider_row(key))
        clips.add("Captioned right away", "Every moment becomes a clip. This many get captions at once; the rest "
                                          "are captioned in the background.", self.clips)
        clips.add("Usual clip length", "For moments the game did not mark. Kill clips fit their kills.", self.length)
        clips.add("Remove dead air", "Cuts silent, boring stretches from new clips. What matters in the game stays: "
                                     "gunfire and kills, boss fights, a horror game's build-up, your laughs.",
                  self.tighten)
        captions = Card("Captions", "caption", "Speech recognition runs on your PC, never in the cloud.")
        captions.add("Stream language", "Mixed streams caption best when you pick the main language.", self.language)
        captions.add("Captions", "Translation uses the medium speech model, a separate download.", self.caption_mode)
        captions.add("Hindi in Roman letters", "Writes bhai and kya instead of Devanagari script.", self.roman)
        captions.add("Caption quality", "Auto uses Studio on a strong PC and Standard on others. Studio takes "
                                        "the game sound out first, so only your voice is captioned.", self.model)
        captions.add("Gemini key (for AI captions)", "Free from aistudio.google.com/apikey. AI captions send the "
                                                     "audio of each clip being captioned to Google. Stored encrypted "
                                                     "by Windows.", self.gemini_key)
        captions.add("Groq key (backup for AI captions)", "Free from console.groq.com/keys. When Gemini is busy or "
                                                          "its free limit is used up, Groq's free Whisper captions "
                                                          "the clip instead of this PC.", self.groq_key)
        export = Card("Export", "export", "How finished clips are rendered.")
        export.add("Resolution", "YouTube gives 1440p uploads a better encode, so they stay sharper on phones.",
                   self.size)
        export.add("Frame rate", "A clip never gets more frames than its stream has.", self.fps)
        export.add("Low-quality video", "Clean up sharpens enlarged pictures. AI upscale redraws streams below "
                                        "1080p on your graphics card.", self.enhance)
        streaming = Card("OBS or Zunimi Studio, and live chat", "wave",
                         "Clip Studio listens to OBS or Zunimi Studio so analysis starts when you stop recording, "
                         "takes every Mark moment as a clip, and logs chat while you are live.")
        streaming.short = "OBS and live chat"
        streaming.add("Address", "Usually this PC: 127.0.0.1", self.host)
        streaming.add("Port", "OBS: Tools > WebSocket Server Settings. Zunimi Studio: Settings > Remote (turn it on).",
                      self.port)
        streaming.add("WebSocket password", "Stored encrypted by Windows", self.password)
        streaming.add("Twitch chat", "Your channel name", self.twitch)
        streaming.add("Kick chat", "Your channel name or chatroom ID", self.kick)
        streaming.add("YouTube chat", "This stream's live link", self.youtube)
        tube = Card("YouTube", "play", "Upload finished clips to your channel with a title, description and tags "
                                       "written from the clip and its game. You can edit them in the review desk's "
                                       "YouTube tab before they go up.")
        tube.add("How to connect your channel", "", self.yt_help, wide=True)
        tube.add("Client ID", "From your OAuth client in Google Cloud.", self.yt_client)
        tube.add("Client secret", "Stored encrypted by Windows.", self.yt_secret)
        tube.add("Account", "Google's own sign-in page opens in your browser; Clip Studio never sees your password.",
                 self.yt_account, wide=True)
        tube.add("Who can watch", "For every upload, unless you change it on a clip.", self.yt_privacy)
        tube.add("Upload every clip after it is exported", "Exports go straight on to YouTube, with the text from "
                                                          "the YouTube tab.", self.yt_auto)
        tube.add("Space out public uploads", "Later ones are scheduled, so your channel posts at a steady pace "
                                             "instead of all at once. YouTube allows 100 uploads a day.", self.yt_gap)
        folders = Card("Folders", "folder", "Picking a folder saves it at once.")
        folders.add("Past stream downloads", "Big files: a 2-hour stream can need 15 GB", self.downloads, wide=True)
        folders.add("Exported clips", "Where finished clips and their title files go", self.exports, wide=True)
        folders.add("Kill and death pop-ups", "Your GIFs and sounds, named kill1, kill2, kill3, kill4, ace, assist "
                                              "and death. The folder has a README.", self.popups_dir, wide=True)
        premium = Card("Premium", "star")
        premium.add("Your plan", "", self.premium, wide=True)
        look = Card("Appearance", "spark", "Make Clip Studio look the way you like. Every change shows at once and "
                                           "is saved by itself.")
        look.add("Look", "Studio is yours to change below. Film suite (tangerine on warm graphite) and Midnight gold "
                         "(gold on deep blue) are the earlier looks.", self.look)
        look.add("Accent colour", "Marks the main button, what is chosen and switches that are on. The last dot "
                                  "picks any colour.", self.swatches)
        look.add("Background", "The shade of every surface.", self.tone)
        look.add("Text size", "Larger text is easier to read from further away.", self.text_choice)
        look.add("Corners", "Sharp, normal or round buttons, boxes and cards.", self.corners)
        look.add("Spacing", "Roomy gives buttons and rows more space; Compact fits more on a small screen.",
                 self.density)
        look.add("Glow and colour sweeps", "Soft halos, a moving background and two-tone buttons. Off keeps it flat "
                                           "and calm.", self.glow)
        look.add("", "", self.reset_look)
        app = Card("App", "gear")
        app.add("Window", "Borderless fills the screen above the taskbar; Fullscreen covers it all. F11 switches "
                          "fullscreen on and off. Changes at once.", self.window_mode)
        app.add("Closing the window keeps it in the tray", "Clip Studio keeps listening to OBS and F9. Quit from the "
                                                           "tray icon. Changes at once.", self.close_tray)
        app.add("Esc hides it to the tray", "Esc first leaves a text box or fullscreen. Changes at once.",
                self.esc_tray)
        app.add("Ask before Esc hides it", "Hide to tray, Quit or Cancel; Cancel is the default.", self.esc_ask)
        app.add("Reduce motion", "Animations already pause by themselves while OBS records or streams.",
                self.motion)
        app.add("Version " + VERSION, "Updates install only when no stream, recording or job is running.",
                self.check)
        return [look, game, clips, captions, export, tube, streaming, folders, premium, app]

    # ---- values
    def values(self):
        return {"obs_host": self.host.text().strip(), "obs_port": self.port.value(),
                "obs_password": self.password.text(), "twitch_channel": self.twitch.text().strip(),
                "gemini_key": self.gemini_key.text().strip(), "groq_key": self.groq_key.text().strip(),
                "kick_channel": self.kick.text().strip(), "youtube_video": self.youtube.text().strip(),
                "model": self.model.currentData(), "language": self.language.currentData(),
                "roman_script": self.roman.isChecked(), "max_clips": self.clips.value(),
                "clip_length": self.length.value(), "reduce_motion": self.motion.isChecked(),
                "caption_mode": self.caption_mode.currentData(), "export_size": self.size.currentData(),
                "export_fps": self.fps.currentData(), "enhance": self.enhance.currentData(),
                "youtube_client_id": self.yt_client.text().strip(), "youtube_client_secret": self.yt_secret.text().strip(),
                "youtube_privacy": self.yt_privacy.currentData(), "youtube_auto": self.yt_auto.isChecked(),
                "youtube_gap_hours": self.yt_gap.currentData(),
                "game": self.game.value(), "auto_tighten": self.tighten.isChecked(),
                **{"want_" + k: v.value() for k, v in self.wants.items()}}

    def saved(self):
        s = self.w.settings
        return {k: s.get(k) for k in self.values()}

    def load(self):
        """Puts the saved settings into the controls, without counting that as a change."""
        s = self.w.settings
        self.loading = True
        self.host.setText(s.get("obs_host"))
        self.port.setValue(int(s.get("obs_port")))
        self.password.setText(s.get("obs_password"))
        self.gemini_key.setText(s.get("gemini_key"))
        self.groq_key.setText(s.get("groq_key"))
        self.twitch.setText(s.get("twitch_channel"))
        self.kick.setText(s.get("kick_channel"))
        self.youtube.setText(s.get("youtube_video"))
        choose(self.model, s.get("model"))
        choose(self.language, s.get("language"))
        choose(self.caption_mode, s.get("caption_mode"))
        choose(self.size, str(s.get("export_size")), 1)
        choose(self.fps, str(s.get("export_fps")))
        choose(self.enhance, s.get("enhance"), 1)
        self.roman.setChecked(bool(s.get("roman_script")))
        self.tighten.setChecked(bool(s.get("auto_tighten")))
        self.motion.setChecked(bool(s.get("reduce_motion")))
        self.clips.setValue(int(s.get("max_clips")))
        self.length.setValue(int(s.get("clip_length")))
        self.game.set(s.get("game") or "")
        self.yt_client.setText(s.get("youtube_client_id") or "")
        self.yt_secret.setText(s.get("youtube_client_secret") or "")
        choose(self.yt_privacy, s.get("youtube_privacy"))
        choose(self.yt_gap, s.get("youtube_gap_hours"))
        self.yt_auto.setChecked(bool(s.get("youtube_auto")))
        self.show_youtube_account()
        for k, v in self.wants.items():
            v.setValue(int(s.get("want_" + k)))
        self.loading = False
        self.changed()

    def dirty(self):
        now, before = self.values(), self.saved()
        return any(str(now[k]) != str(before[k]) for k in now)

    def changed(self, *_):
        if not self.loading:
            self.bar.present(self.dirty())

    def discard(self):
        self.load()
        self.w.toast("Changes discarded", "info")

    # ---- saving
    def look_changed(self):
        """A look is saved and shown at once, like a folder: there is nothing to undo with Save or Discard."""
        key = self.look.currentData()
        self.w.settings.set("look", key)
        self.apply_look()
        self.w.toast(T.LOOKS[key]["label"] + " look on")

    def apply_look(self):
        """Repaints the whole app in the current look and appearance."""
        QApplication.instance().setStyleSheet(T.use(self.w.settings.get("look")))
        for label in self.want_labels.values():
            label.setStyleSheet("color: %s; font-weight: 600;" % (T.TEXT if T.flat() else T.A1).name())
        for widget in QApplication.allWidgets():
            if callable(getattr(widget, "restyle", None)):
                widget.restyle()
            widget.update()

    def appearance_changed(self, **change):
        """One appearance choice, saved and shown at once. Colour and background are the Studio look's, so picking
        one switches to Studio."""
        values = T.set_appearance(dict(T.APPEARANCE, **change))
        self.w.settings.set("appearance", values)
        if ({"accent", "tone", "glow"} & set(change)) and self.w.settings.get("look") != "studio":
            self.w.settings.set("look", "studio")
            self.look.blockSignals(True)
            self.look.setCurrentIndex(max(self.look.findData("studio"), 0))
            self.look.blockSignals(False)
        self.apply_look()
        self.show_appearance()

    def reset_appearance(self):
        values = T.set_appearance({})
        self.w.settings.set("appearance", values)
        self.apply_look()
        self.show_appearance()
        self.w.toast("Default look back", "info")

    def show_appearance(self):
        """The appearance controls showing the choices in use."""
        self.loading_look = True
        a = T.APPEARANCE
        self.swatches.set(a["accent"])
        self.tone.set(a["tone"])
        self.text_choice.set(a["text"])
        self.corners.set(a["corners"])
        self.density.set(a["density"])
        self.glow.setChecked(a["glow"])
        self.loading_look = False

    def show_window_mode(self, mode):
        """F11 and the corner buttons change the mode too; the box follows without saving again."""
        self.window_mode.blockSignals(True)
        self.window_mode.setCurrentIndex(max(self.window_mode.findData(self.w.modes.mode), 0))
        self.window_mode.blockSignals(False)

    def tray_changed(self, key, on):
        self.w.settings.set(key, on)
        self.w.modes.sync_tray()
        self.w.toast("Saved")

    def folder_changed(self, key, path):
        self.w.settings.set(key, path)
        self.w.toast("Folder saved" if path else "Back to automatic")

    def premium_choices(self):
        """Premium-only choices fall back to their free versions, with one upgrade prompt naming the first."""
        gate, blocked = self.w.gate, None
        for feature, box, free in (("english", self.caption_mode, "spoken"), ("1440", self.size, "1080"),
                                   ("60fps", self.fps, "30"), ("upscale", self.enhance, "auto")):
            chosen = box.currentData()
            premium_pick = {"english": chosen == "english", "1440": chosen == "1440",
                            "60fps": chosen in ("60", "source"), "upscale": chosen == "ai"}[feature]
            if premium_pick and not gate.allowed(feature):
                box.setCurrentIndex(max(box.findData(free), 0))
                blocked = blocked or feature
        changed = any(v.value() != int(self.w.settings.get("want_" + k)) for k, v in self.wants.items())
        if changed and not gate.allowed("weights"):
            for k, v in self.wants.items():
                v.setValue(int(self.w.settings.get("want_" + k)))
            blocked = blocked or "weights"
        elif changed:
            gate.use("weights")
        return blocked

    def save(self):
        self.loading = True                 # the fall-backs below are part of saving, not new changes
        blocked = self.premium_choices()
        self.loading = False
        for key, value in self.values().items():
            self.w.settings.set(key, value)
        MOTION.set(reduced=self.motion.isChecked())
        self.w.connect_obs()
        self.bar.keep.done("Saved", 700)
        QTimer.singleShot(650, lambda: self.bar.present(self.dirty()))
        self.w.toast("Settings saved" if not blocked else
                     "Settings saved. Some choices need Premium, so the free versions are set.")
        if blocked:
            self.w.upgrade(blocked)

    # ---- YouTube
    def show_youtube_account(self):
        s = self.w.settings
        signed = bool(s.get("youtube_token"))
        self.yt_status.setText(("  Signed in: " + (s.get("youtube_channel") or "your channel")) if signed else
                               "  Not signed in")
        self.yt_out.setVisible(signed)
        self.yt_sign.setText("Sign in again" if signed else "Sign in with Google")

    def youtube_sign_in(self):
        client, secret = self.yt_client.text().strip(), self.yt_secret.text().strip()
        if not client or not secret:
            self.w.toast("First connect your Google Cloud client: follow the 4 steps at the top of the YouTube "
                         "card, then press Load client file.", "info")
            return
        s = self.w.settings
        s.set("youtube_client_id", client)          # signing in uses them, so they are kept at once
        s.set("youtube_client_secret", secret)
        self.yt_sign.set_busy(True)
        self.yt_status.setText("  Finish signing in in your browser…")
        self.signing.start(client, secret)

    def youtube_signed_in(self, result):
        self.yt_sign.set_busy(False)
        if "error" in result:
            self.w.toast("YouTube: " + result["error"], "bad")
        else:
            self.w.settings.set("youtube_token", result["token"])
            self.w.settings.set("youtube_channel", result["channel"])
            self.w.toast("Signed in to YouTube as " + result["channel"])
        self.show_youtube_account()
        self.changed()

    def youtube_client_file(self):
        from .. import youtube
        start = os.path.join(os.path.expanduser("~"), "Downloads")
        path, _ = QFileDialog.getOpenFileName(self, "Google client file", start, "Google client file (*.json)")
        if not path:
            return
        try:
            client, secret = youtube.read_client_file(path)
        except youtube.YouTubeError as e:
            self.w.toast(str(e), "bad")
            return
        self.yt_client.setText(client)
        self.yt_secret.setText(secret)
        self.w.settings.set("youtube_client_id", client)
        self.w.settings.set("youtube_client_secret", secret)
        self.changed()
        self.w.toast("Client loaded. Now press Sign in with Google.")

    def youtube_sign_out(self):
        from .. import youtube
        youtube.sign_out(self.w.settings.get("youtube_token"))
        self.w.settings.set("youtube_token", "")
        self.w.settings.set("youtube_channel", "")
        self.show_youtube_account()
        self.w.toast("Signed out of YouTube")

    def check_updates(self):
        self.check.set_busy(True)
        self.w.updater.check(manual=True)
        QTimer.singleShot(20000, lambda: self.check.busy and self.check.set_busy(False))    # never spin forever

    # ---- finding things
    def filter(self, text):
        shown = [card.filter(text) for card in self.cards]
        self.nav.hidden = {i for i, on in enumerate(shown) if not on}
        self.nav.update()
        self.nothing.setVisible(not any(shown))
        self.scroll.verticalScrollBar().setValue(0)

    def jump(self, i):
        """Glides the page to a section, then makes it glow."""
        card = self.cards[i]
        self.nav.set_index(i)
        bar = self.scroll.verticalScrollBar()
        target = min(card.y(), bar.maximum())
        self.jumping = True
        self.scroll_pos = float(bar.value())
        tween(self, "scroll_pos", target, 420, QEasingCurve.Type.OutCubic,
              on_step=lambda: bar.setValue(int(self.scroll_pos)))
        QTimer.singleShot(460 if MOTION.on else 0, lambda: setattr(self, "jumping", False))
        card.flash()

    def spy(self, value):
        """Moves the side menu's pill to the section being read."""
        if self.jumping:
            return
        bar = self.scroll.verticalScrollBar()
        visible = [i for i, c in enumerate(self.cards) if c.isVisible()]
        if not visible:
            return
        if value >= bar.maximum() - 2 and bar.maximum() > 0:
            self.nav.set_index(visible[-1])
            return
        current = visible[0]
        for i in visible:
            if self.cards[i].y() <= value + 80:
                current = i
        self.nav.set_index(current)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.bar.place()
