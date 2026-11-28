"""Clip Studio's looks: Studio (neutral graphite with one orange accent, the default), Film suite (warm graphite and
tangerine) and Midnight gold.

Studio is a flat look: no glows, no moving background, and the accent only marks the main action, the selection and
switches that are on, so what matters stands out. flat() tells the painters which kind of look is on.

Every colour is one QColor object that `use()` repaints in place, so a widget that kept a colour from import time
still follows a change of look. The QSS is rebuilt from the same tokens.
"""
from string import Template

from PySide6.QtGui import QColor

LOOKS = {
    "studio": {"label": "Studio", "BG": "#0f1013", "DEEP": "#0b0c0e", "SURF": "#17191d", "SURF_HI": "#22252b",
               "PANEL": (23, 25, 29, 255), "PANEL_HI": (30, 33, 38, 255), "LINE": (255, 255, 255, 20),
               "TEXT": "#ededef", "MUTE": "#a2a6ae", "FAINT": "#6b7079",
               "A1": "#ff7a1a", "A2": "#ff8c38", "A3": "#ffc394", "ON": "#1c0d02", "INPUT": "#131417",
               "AURORA": (), "FLAT": True},
    "film": {"label": "Film suite", "BG": "#141110", "DEEP": "#0c0a09", "SURF": "#1e1a18", "SURF_HI": "#2c2522",
             "PANEL": (30, 26, 24, 215), "PANEL_HI": (44, 37, 33, 235), "LINE": (255, 122, 26, 58),
             "TEXT": "#fbefe0", "MUTE": "#b5a597", "FAINT": "#7a6d62",
             "A1": "#ff7a1a", "A2": "#ffb347", "A3": "#ffe8c2", "ON": "#1a0d03",
             "AURORA": (("A1", 46), ("A2", 22), ("A3", 10))},
    "midnight": {"label": "Midnight gold", "BG": "#070a14", "DEEP": "#04060d", "SURF": "#0f1526", "SURF_HI": "#18223c",
                 "PANEL": (15, 21, 38, 215), "PANEL_HI": (24, 34, 60, 235), "LINE": (245, 196, 81, 55),
                 "TEXT": "#eef1fb", "MUTE": "#8e98b8", "FAINT": "#5b6585",
                 "A1": "#f5c451", "A2": "#e0963a", "A3": "#8fb0ff", "ON": "#1a1302",
                 "AURORA": (("A3", 40), ("A1", 22), ("A2", 12))},
}
DEFAULT_LOOK = "studio"

# ---- Appearance: the user's own Studio (Settings > Appearance). Accent and background apply to the Studio look; text
# size, corners and spacing to every look.
TONES = {
    "graphite": {"label": "Graphite", "BG": "#0f1013", "DEEP": "#0b0c0e", "SURF": "#17191d", "SURF_HI": "#22252b",
                 "INPUT": "#131417", "TEXT": "#ededef", "MUTE": "#a2a6ae", "FAINT": "#6b7079"},
    "slate": {"label": "Slate", "BG": "#0e1116", "DEEP": "#0a0c10", "SURF": "#161a21", "SURF_HI": "#20262f",
              "INPUT": "#12151b", "TEXT": "#e8ebf0", "MUTE": "#9aa3b0", "FAINT": "#66707d"},
    "warm": {"label": "Warm", "BG": "#12100f", "DEEP": "#0d0b0a", "SURF": "#1b1817", "SURF_HI": "#26211f",
             "INPUT": "#151211", "TEXT": "#f1ece7", "MUTE": "#aba39b", "FAINT": "#756d66"},
    "black": {"label": "Black", "BG": "#000000", "DEEP": "#000000", "SURF": "#0e0e10", "SURF_HI": "#1a1a1d",
              "INPUT": "#0a0a0b", "TEXT": "#f2f2f3", "MUTE": "#9b9ba1", "FAINT": "#626268"},
}
ACCENTS = (("Orange", "#ff7a1a"), ("Gold", "#f5b82e"), ("Red", "#f2545b"), ("Pink", "#ec5fa6"),
           ("Violet", "#8b7cf6"), ("Blue", "#4c8dff"), ("Teal", "#1fb8a8"), ("Green", "#3fbf6f"))
TEXT_SIZES = (("Small", "small", 12), ("Normal", "normal", 13), ("Large", "large", 14))
CORNERS = (("Sharp", "sharp", .45), ("Normal", "normal", 1.0), ("Round", "round", 1.6))
DENSITY = (("Roomy", "roomy", 1.0), ("Compact", "compact", .86))
APPEARANCE_DEFAULT = {"accent": "#ff7a1a", "tone": "graphite", "text": "normal", "corners": "normal",
                      "density": "roomy", "glow": False}
APPEARANCE = dict(APPEARANCE_DEFAULT)


def _pick(table, name):
    """The value of the user's choice for this setting, or of its default."""
    for key in (APPEARANCE[name], APPEARANCE_DEFAULT[name]):
        for _, k, v in table:
            if k == key:
                return v


def text_size():
    return _pick(TEXT_SIZES, "text")


def scale():
    """How much bigger or smaller text is than the 13 px the app was laid out for."""
    return text_size() / 13


def r(radius):
    """A corner radius in the user's chosen roundness."""
    return radius * _pick(CORNERS, "corners")


def dense(size):
    """A control's height or a gap in the user's chosen spacing."""
    return int(round(size * _pick(DENSITY, "density")))


def set_appearance(values):
    """Takes the user's appearance (Settings "appearance"), keeping defaults for anything missing or unknown, and
    rebuilds the Studio look from it. use() then shows it."""
    APPEARANCE.clear()
    APPEARANCE.update(APPEARANCE_DEFAULT)
    for key, value in (values or {}).items():
        if key in APPEARANCE_DEFAULT and isinstance(value, type(APPEARANCE_DEFAULT[key])):
            APPEARANCE[key] = value
    if APPEARANCE["tone"] not in TONES:
        APPEARANCE["tone"] = APPEARANCE_DEFAULT["tone"]
    for name, table in (("text", TEXT_SIZES), ("corners", CORNERS), ("density", DENSITY)):
        if APPEARANCE[name] not in [k for _, k, _ in table]:
            APPEARANCE[name] = APPEARANCE_DEFAULT[name]
    if not QColor(APPEARANCE["accent"]).isValid():
        APPEARANCE["accent"] = APPEARANCE_DEFAULT["accent"]
    LOOKS["studio"] = studio_look()
    return dict(APPEARANCE)


def studio_look():
    tone = TONES[APPEARANCE["tone"]]
    accent = QColor(APPEARANCE["accent"])

    def toward(color, target, t):
        return QColor(int(color.red() + (target.red() - color.red()) * t),
                      int(color.green() + (target.green() - color.green()) * t),
                      int(color.blue() + (target.blue() - color.blue()) * t)).name()
    white = QColor("#ffffff")
    light = (.2126 * accent.redF() ** 2.2 + .7152 * accent.greenF() ** 2.2 + .0722 * accent.blueF() ** 2.2) > .35
    surf, surf_hi = QColor(tone["SURF"]), QColor(tone["SURF_HI"])
    return {"label": "Studio", "BG": tone["BG"], "DEEP": tone["DEEP"], "SURF": tone["SURF"], "SURF_HI": tone["SURF_HI"],
            "PANEL": (surf.red(), surf.green(), surf.blue(), 255),
            "PANEL_HI": tuple(int((a + b) / 2) for a, b in zip(surf.getRgb()[:3], surf_hi.getRgb()[:3])) + (255,),
            "LINE": (255, 255, 255, 20), "TEXT": tone["TEXT"], "MUTE": tone["MUTE"], "FAINT": tone["FAINT"],
            "A1": accent.name(), "A2": toward(accent, white, .14), "A3": toward(accent, white, .55),
            "ON": "#16100a" if light else "#ffffff", "INPUT": tone["INPUT"],
            "AURORA": ((("A1", 30), ("A3", 12)) if APPEARANCE["glow"] else ()), "FLAT": not APPEARANCE["glow"]}

BG, DEEP, SURF, SURF_HI = QColor(), QColor(), QColor(), QColor()
PANEL, PANEL_HI, LINE = QColor(), QColor(), QColor()
TEXT, MUTE, FAINT = QColor(), QColor(), QColor()
A1, A2, A3, ON = QColor(), QColor(), QColor(), QColor()
GOOD = QColor("#34d399")
WARN = QColor("#fbbf24")
BAD = QColor("#f87171")
CAPTION = QColor("#ffe100")
TAGS = {"funny": ("Funny", "laugh", QColor("#fbbf24")), "kills": ("Kill", "target", QColor("#34d399")),
        "deaths": ("Death", "skull", QColor("#f87171")), "hype": ("Hype", "bolt", QColor("#c084fc")),
        "marked": ("Marked", "star", QColor("#ffe100"))}
LOOK = DEFAULT_LOOK
QSS = ""


def flat():
    """True for a flat look (Studio): painters skip glows and gradients and keep the accent for what matters."""
    return bool(LOOKS[LOOK].get("FLAT"))


def accent_brush(rect):
    """The fill of the main action and the selection: one solid accent in a flat look, a two-tone sweep otherwise."""
    from PySide6.QtGui import QBrush, QLinearGradient
    if flat():
        return QBrush(A1)
    g = QLinearGradient(rect.topLeft(), rect.bottomRight())
    g.setColorAt(0, A1)
    g.setColorAt(1, A2)
    return QBrush(g)


def aurora():
    """The background's three lights for this look: (colour, strength 0-255)."""
    return [(globals()[name], power) for name, power in LOOKS[LOOK]["AURORA"]]


def deep(a=255):
    """The darkest shade of the look, for scrims and behind pictures."""
    c = QColor(DEEP)
    c.setAlpha(int(a))
    return c


def surf(a=255, hi=0.0):
    """A raised surface (cards, dialogs, idle buttons); hi moves it toward the hover shade."""
    c = QColor(SURF.red() + (SURF_HI.red() - SURF.red()) * hi, SURF.green() + (SURF_HI.green() - SURF.green()) * hi,
               SURF.blue() + (SURF_HI.blue() - SURF.blue()) * hi)
    c.setAlpha(int(a))
    return c


_QSS = Template("""
* { font-family: "Segoe UI Variable Text", "Segoe UI", "Nirmala UI", sans-serif; font-size: ${fs}px; color: $text; }
QMainWindow, QDialog { background: $bg; }
QLabel { background: transparent; }
QLabel#h1 { font-family: "Segoe UI Variable Display", "Segoe UI"; font-size: ${h1}px; font-weight: $h1weight; }
QLabel#h2 { font-size: ${h2}px; font-weight: 600; }
QLabel#mute { color: $mute; }
QLabel#why { color: $a3; font-size: ${small}px; }
QPlainTextEdit, QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background: $input; border: 1px solid $line; border-radius: ${rad}px; padding: ${pady}px 10px;
    selection-background-color: $a1; selection-color: $on; }
QPlainTextEdit:hover, QLineEdit:hover, QSpinBox:hover, QComboBox:hover { border: 1px solid $linehi; }
QPlainTextEdit:focus, QLineEdit:focus, QSpinBox:focus, QComboBox:focus { border: 1px solid $a1; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView { background: $surf; border: 1px solid $line; selection-background-color: $a1;
    selection-color: $on; }
QSpinBox::up-button, QSpinBox::down-button { width: 0; }
QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; border: none; }
QScrollBar:vertical { background: transparent; width: 8px; margin: 2px; }
QScrollBar::handle:vertical { background: $faint; border-radius: 3px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: $a1; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical, QScrollBar::add-page:vertical,
QScrollBar::sub-page:vertical { background: none; height: 0; }
QMenu { background: $surf; border: 1px solid $line; border-radius: ${radmenu}px; padding: 6px; }
QMenu::item { padding: 7px 22px; border-radius: ${radsmall}px; }
QMenu::item:selected { background: $a1; color: $on; }
QSlider::groove:horizontal { height: 5px; border-radius: 2px; background: $surfhi; }
QSlider::sub-page:horizontal { height: 5px; border-radius: 2px; background: $a1; }
QSlider::handle:horizontal { background: $text; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px;
    border: 2px solid $bg; }
QSlider::handle:horizontal:hover { background: $a1; }
QSplitter::handle { background: transparent; }
QSplitter::handle:hover { background: $a1; border-radius: 2px; }
QToolTip { background: $surfhi; color: $text; border: 1px solid $line; border-radius: ${radsmall}px; padding: 6px 8px; }
""")


def _set(color, value):
    color.setRgba(QColor(*value).rgba() if isinstance(value, tuple) else QColor(value).rgba())


def use(name):
    """Switches every colour to a look ("film" or "midnight") and rebuilds QSS. Returns the QSS to apply."""
    global LOOK, QSS
    LOOK = name if name in LOOKS else DEFAULT_LOOK
    look = LOOKS[LOOK]
    for key, color in (("BG", BG), ("DEEP", DEEP), ("SURF", SURF), ("SURF_HI", SURF_HI), ("PANEL", PANEL),
                       ("PANEL_HI", PANEL_HI), ("LINE", LINE), ("TEXT", TEXT), ("MUTE", MUTE), ("FAINT", FAINT),
                       ("A1", A1), ("A2", A2), ("A3", A3), ("ON", ON)):
        _set(color, look[key])
    line = QColor(*look["LINE"])
    rgba = lambda k: "rgba(%d,%d,%d,%.2f)" % (line.red(), line.green(), line.blue(), min(line.alphaF() * k, 1))  # noqa
    QSS = _QSS.substitute(bg=BG.name(), deep=DEEP.name(), surf=SURF.name(), surfhi=SURF_HI.name(), text=TEXT.name(),
                          mute=MUTE.name(), faint=FAINT.name(), a1=A1.name(), a3=A3.name(), on=ON.name(),
                          input=look.get("INPUT", DEEP.name()), line=rgba(1.6), linehi=rgba(3.2),
                          h1weight=600 if look.get("FLAT") else 800, fs=text_size(), h1=round(24 * scale()),
                          h2=text_size() + 1, small=text_size() - 1, rad=round(r(8)), radmenu=round(r(10)),
                          radsmall=round(r(6)), pady=dense(7))
    return QSS


use(DEFAULT_LOOK)
