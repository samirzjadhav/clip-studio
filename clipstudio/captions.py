"""Turns word timings into a burned-in caption file (ASS), styled like the captions people make by hand.

A style is a plain dict, so it lives in a clip's edit and is shared by the export and the phone preview, which must
never disagree. Pick a preset, then change anything: font, colours, outline, shadow, box, highlight, animation.
"""
import re

from .effects import HOOK_SECONDS, TALLY_SECONDS, hook_lines

MAX_CHARS = 22
BREAK_GAP = 0.6
HOLD = 0.35
DEVANAGARI = re.compile("[ऀ-ॿ]")
DEVANAGARI_FONT = "Nirmala UI"     # the one font shipped with Windows that covers Hindi script

# Fonts every Windows 10 and 11 PC has.
FONTS = (("Nirmala UI", "Nirmala UI"), ("Bold sans", "Segoe UI Black"), ("Impact", "Impact"),
         ("Heavy", "Arial Black"), ("Comic", "Comic Sans MS"), ("Condensed", "Bahnschrift"),
         ("Marker", "Ink Free"), ("Script", "Segoe Script"), ("Classic", "Franklin Gothic Medium"))
HIGHLIGHTS = (("Colour the word", "color"), ("Box behind the word", "box"), ("Fill as it is said", "fill"),
              ("No highlight", "none"))
ANIMATIONS = (("None", "none"), ("Pop each word", "pop"), ("Bounce in", "bounce"), ("Fade in", "fade"),
              ("Slide up", "slide"))

BASE = {"font": "Nirmala UI", "size": 84, "y": 560, "words": 4, "upper": False, "bold": True, "italic": False,
        "text": "FFFFFF", "highlight": "FFE100", "highlight_mode": "color", "outline": "000000", "outline_width": 7,
        "shadow": 2, "shadow_color": "000000", "box": False, "box_color": "000000", "box_opacity": 60,
        "animation": "none", "tilt": 0, "spacing": 0, "span": 0, "place": "middle",
        "x": 50}        # where the caption's middle sits across the screen, in percent
# Where the caption sits. Middle is the line where the webcam meets the game in the stacked layout (the middle of the
# screen in the others); custom uses the height the user set. y is always from the bottom, as ASS measures it.
PLACES = (("Top", "top"), ("Middle", "middle"), ("Bottom", "bottom"), ("Custom", "custom"))
SEAM = 680          # where the webcam ends in the stacked layout, in 1920-high pixels, for a webcam of the usual
                    # shape; cam_band gives it for the webcam a clip really has
BAND_MIN, BAND_MAX = .25, .45   # the webcam's share of the phone's height, so neither it nor the game gets tiny
SIZE_MIN, SIZE_MAX = .15, .6    # the range the Webcam size slider offers
ZOOM_MIN, ZOOM_MAX = .5, 3.0
GAME_ZOOM_MAX = 4.0         # a floating webcam's full-screen game needs about 3.2 to fill a 16:9 picture


def cam_band(facecam, out=(1080, 1920), size=0.0):
    """The stacked layout's webcam height in output pixels.

    size 0 (automatic): the box's own shape across the full width, so the whole webcam shows and nothing of it is
    cut off; a very tall or very flat box is held between a quarter and nearly half of the screen. size 0.15-0.6:
    that share of the screen's height, chosen by the streamer, the webcam cropped to fill it."""
    out_w, out_h = out
    if size:
        height = out_h * min(max(float(size), SIZE_MIN), SIZE_MAX)
    elif not facecam or facecam[2] <= 0 or facecam[3] <= 0:
        height = out_h * SEAM / 1920
    else:
        height = min(max(out_w * facecam[3] / facecam[2], out_h * BAND_MIN), out_h * BAND_MAX)
    return max(int(round(height / 2)) * 2, 2)


def zoom_box(facecam, zoom=1.0, frame=None, px=0.0, py=0.0):
    """The part of the picture the webcam shows, zoomed around the box's middle, in the same pixels.

    Above 1 it zooms in on the box. Below 1 it zooms out to take in the picture around the box, kept inside the
    frame (w, h) and the same shape, so the webcam never shows black edges. px and py (-1 to 1) move what shows
    across and down: to the box's edges when zoomed in, by up to half the box otherwise, always inside the frame."""
    zoom = min(max(float(zoom or 1.0), ZOOM_MIN), ZOOM_MAX)
    px, py = min(max(float(px or 0), -1.0), 1.0), min(max(float(py or 0), -1.0), 1.0)
    if not facecam or ((zoom == 1.0 or (zoom < 1 and not frame)) and not (px or py) ):
        return facecam
    if zoom < 1 and not frame:
        zoom = 1.0
    x, y, w, h = facecam
    zw, zh = w / zoom, h / zoom
    if frame:
        fit = min(1.0, frame[0] / zw, frame[1] / zh)
        zw, zh = zw * fit, zh * fit
    zw, zh = max(int(zw / 2) * 2, 2), max(int(zh / 2) * 2, 2)
    # zoomed in, the picture moves inside the webcam box; at 1x or zoomed out, by up to half a box past it
    zx = x + (w - zw) / 2 + px * ((w - zw) / 2 if zw < w else w / 2)
    zy = y + (h - zh) / 2 + py * ((h - zh) / 2 if zh < h else h / 2)
    if frame:
        zx, zy = min(max(zx, 0), frame[0] - zw), min(max(zy, 0), frame[1] - zh)
    elif zw <= w and zh <= h:
        zx, zy = min(max(zx, x), x + w - zw), min(max(zy, y), y + h - zh)
    return int(zx), int(zy), zw, zh


def game_fill(source, area):
    """The game zoom that just fills the area under the webcam, where 1 is the game's whole width."""
    sw, sh = source
    return max(1.0, area[1] * sw / sh / area[0])


def game_scaled(source, area, zoom=0.0):
    """(width, height) the game is scaled to under the webcam. zoom 0 fills the area, as before there was a choice."""
    sw, sh = source
    zoom = game_fill(source, area) if not zoom else min(max(float(zoom), 1.0), GAME_ZOOM_MAX)
    width = max(int(round(area[0] * zoom / 2)) * 2, 2)
    return width, max(int(round(width * sh / sw / 2)) * 2, 2)


def seam_of(stacked):
    """Where the webcam meets the game, in 1920-high pixels from the top. stacked is False, True (the usual shape),
    the webcam's height when it is on top, or minus where it starts when it is at the bottom (render.seam)."""
    if stacked is True:
        return SEAM
    return abs(float(stacked)) if stacked else 0.0


FLOAT_MIN, FLOAT_MAX = .15, .9
EDGE = 24               # a floating webcam keeps this far from the screen's edges, clear of rounded phone corners


def float_rect(facecam, out=(1080, 1920), size=.45, x=.27, y=.16, circle=False, zoom=1.0, frame=None):
    """(left, top, width, height) of a floating webcam on the out screen. A circle is square; a box keeps the
    webcam's shape. x and y are where its middle goes, as shares of the screen; it is kept on the screen."""
    out_w, out_h = out
    box = zoom_box(facecam, zoom, frame) or (0, 0, 16, 9)
    width = max(int(out_w * min(max(float(size or .45), FLOAT_MIN), FLOAT_MAX) / 2) * 2, 2)
    height = width if circle else max(int(width * box[3] / max(box[2], 1) / 2) * 2, 2)
    height = min(height, out_h - 2 * EDGE)
    left = min(max(x * out_w - width / 2, EDGE), out_w - width - EDGE)
    top = min(max(y * out_h - height / 2, EDGE), out_h - height - EDGE)
    return int(left), int(top), width, height

# Shorts: the look of hand-cut YouTube Shorts. Heavy white capitals on a thick black outline, at most three words,
# and a new line whenever a phrase runs past 1.4 seconds, so the words on screen always match what is being said.
PRESETS = {
    "shorts": {"name": "Shorts", "font": "Arial", "bold": True, "upper": True, "words": 3, "span": 1.4, "size": 100,
               "outline_width": 12, "shadow": 0, "highlight_mode": "none", "animation": "none"},
    "classic": {"name": "Classic"},
    "pop": {"name": "Pop", "font": "Segoe UI Black", "upper": True, "words": 3, "highlight": "34D399",
            "outline_width": 10, "shadow": 4, "animation": "pop", "size": 90},
    "box": {"name": "Box", "font": "Segoe UI Black", "upper": True, "words": 3, "highlight_mode": "box",
            "highlight": "8B5CF6", "outline_width": 8, "shadow": 0, "animation": "pop"},
    "karaoke": {"name": "Karaoke", "highlight_mode": "fill", "highlight": "FFE100", "text": "FFFFFF",
                "outline_width": 6, "animation": "fade", "words": 5},
    "one": {"name": "One word", "font": "Impact", "upper": True, "words": 1, "size": 120, "outline_width": 9,
            "highlight_mode": "none", "animation": "pop", "shadow": 5},
    "comic": {"name": "Comic", "font": "Comic Sans MS", "text": "FFE100", "highlight": "FF3B6B", "words": 2,
              "outline_width": 9, "tilt": -4, "animation": "bounce", "size": 92},
    "neon": {"name": "Neon", "font": "Bahnschrift", "text": "E0FCFF", "outline": "FF2BD6", "outline_width": 5,
             "highlight": "3DF5FF", "shadow": 0, "upper": True, "animation": "fade"},
    "fire": {"name": "Fire", "font": "Arial Black", "upper": True, "text": "FFF3B0", "highlight": "FF7A00",
             "outline": "8B0000", "outline_width": 9, "shadow_color": "FF3D00", "shadow": 4, "animation": "pop"},
    "minimal": {"name": "Minimal", "font": "Segoe UI Black", "bold": False, "outline_width": 0, "shadow": 0,
                "box": True, "box_opacity": 55, "highlight_mode": "none", "size": 72, "animation": "slide"},
    "marker": {"name": "Marker", "font": "Ink Free", "text": "FFFFFF", "highlight": "FFE100", "words": 3,
               "outline_width": 8, "tilt": 3, "animation": "bounce", "size": 96},
}
PREMIUM_PRESETS = {"neon", "fire", "marker"}     # suggested; see the freemium review page
FREE_PRESETS = {"shorts", "classic"}
DEFAULT_PRESET = "shorts"
# The hook: white on a heavy black outline at the top, readable over any webcam or game picture. y is from the top.
# The kill tally: yellow on black, just under where the webcam sits in the stacked layout. y is from the top.
TALLY = {"font": "Segoe UI Black", "size": 76, "outline": 8, "y": 720, "color": "FFE100", "pop": 140, "pop_ms": 140,
         "fade_ms": 160}
HOOK = {"font": "Segoe UI Black", "size": 88, "outline": 9, "shadow": 3, "y": 210, "pop": 80, "pop_ms": 120,
        "fade_ms": 220}


def style_of(edit, default=None):
    """The full style for a clip: the preset, the user's saved default, then this clip's own changes.

    Clips from older versions only had caption_size, caption_y and caption_color; those still apply.
    """
    own = dict((edit or {}).get("caption_style") or {})
    base = dict(default or {})
    preset = own.get("preset") or base.get("preset") or DEFAULT_PRESET
    style = {**BASE, **PRESETS.get(preset, {}), **base, **own, "preset": preset}
    style.pop("name", None)
    for old, new in (("caption_size", "size"), ("caption_y", "y"), ("caption_color", "highlight")):
        if old in (edit or {}) and new not in own:
            style[new] = edit[old]
    for layer in (base, own, {"y": 1} if "caption_y" in (edit or {}) else {}):
        if "y" in layer and "place" not in layer:       # a height set before positions existed stays where it was
            style["place"] = "custom"
    if style["place"] not in [v for _, v in PLACES]:
        style["place"] = "custom"
    style["words"] = max(1, min(int(style["words"]), 8))
    style["span"] = max(float(style.get("span") or 0), 0.0)
    return style


def caption_y(style, stacked=False):
    """The caption's height from the bottom for its place. stacked: the webcam sits on top of the game."""
    size, place = style["size"], style.get("place", "custom")
    if place == "top":
        return 1920 - 360 - int(size * 1.2)             # under the hook line
    if place == "bottom":
        return 300                                      # clear of the Shorts title and buttons
    if place == "middle":
        return int(1920 - (seam_of(stacked) if stacked else 960) - size * 0.6)    # centred on the line
    return int(style["y"])


SIDE = 70           # the caption's usual margin from each side


def caption_margins(style):
    """(MarginL, MarginR) that put a centred caption's middle at style["x"] percent across the 1080 width.
    Captions never wrap (WrapStyle 2), so a line off the middle keeps its length."""
    middle = 1080 * min(max(float(style.get("x", 50)), 0), 100) / 100
    if middle >= 540:
        return int(2 * middle - 1080 + SIDE), SIDE
    return SIDE, int(1080 - 2 * middle + SIDE)


def tally_y(style, stacked=False, has_words=True):
    """The kill counter's top, moved below the caption when the caption sits where the counter would be."""
    if stacked and float(stacked) < 0:
        base = min(TALLY["y"], int(seam_of(stacked)) - 140)            # the webcam is below: up in the game
    else:
        base = int(seam_of(stacked)) + 40 if stacked else TALLY["y"]   # just under the webcam
    if not has_words:
        return base
    bottom = 1920 - caption_y(style, stacked)
    top = bottom - style["size"] * 1.2
    if top - 10 < base + TALLY["size"] * 1.2 and bottom + 10 > base:
        return int(bottom + 30)
    return base


def stamp(t):
    cs = int(round(max(t, 0) * 100))
    return "%d:%02d:%02d.%02d" % (cs // 360000, cs // 6000 % 60, cs // 100 % 60, cs % 100)


def escape(text):
    return re.sub(r"[{}\\]", "", text).replace("\n", " ").strip()


# A line never ends just before a word that leans on the one before it (postpositions, "hai", "diya"), nor on a word
# that leans on the next one ("the", "aur"): "bhai usko / knock kar diya", not "bhai usko knock kar / diya".
LEANS_BACK = set("""kar karke karna karo ko ka ke ki se mein me mai par pe ne tak wala wale wali walon hai hain tha thi ho
hoon hu hun hoga
hogi honge raha rahi rahe gaya gayi gaye diya diye di liya liye li dena lena jaana jayega jayegi sakta sakte sakti
chuka chuki chuke na nahi hi bhi toh to""".split())
LEANS_ON = set("""a an to of in on at for with my your his her our their this that is are was aur ya ki jo agar
kyunki lekin par aap tum main mera meri mere""".split()) - {"par", "ki", "to"}


def _bare(text):
    return re.sub(r"[^\w']", "", text).lower()


def group_words(words, max_words=4, max_chars=MAX_CHARS, max_span=0.0):
    """Short bursts are readable on a phone: break on a pause, a full stop, a width limit, or (when max_span is set)
    once a line has been on screen for max_span seconds. A break made only for length moves back one word when it
    would split a phrase (LEANS_BACK, LEANS_ON)."""
    lines, line, chars = [], [], 0
    limit = max(max_chars, 10 * max_words // 4 + 6) if max_words > 4 else max_chars
    for w in words:
        text = escape(w["w"])
        if not text:
            continue
        gap = bool(line) and w["s"] - line[-1]["e"] >= BREAK_GAP
        long = bool(line) and max_span > 0 and w["e"] - line[0]["s"] > max_span
        if line and (gap or long or len(line) >= max_words or chars + len(text) + 1 > limit):
            carry, nxt = [], text
            while not (gap or long) and len(line) > 1 and len(carry) < 2 and line[-1]["w"][-1:] not in ",;" and (
                    _bare(nxt) in LEANS_BACK or _bare(line[-1]["w"]) in LEANS_ON):
                carry.insert(0, line.pop())     # the phrase goes on together on the next line
                nxt = carry[0]["w"]
            lines.append(line)
            line, chars = carry, sum(len(x["w"]) + 1 for x in carry)
        line.append({**w, "w": text})
        chars += len(text) + 1
        if text[-1] in ".?!।":
            lines.append(line)
            line, chars = [], 0
    if line:
        lines.append(line)
    return lines


def _typed(w, t):
    """w with the user's spelling t. A changed word keeps what was heard ("h") and is no longer in doubt."""
    if t == w["w"]:
        return dict(w)
    out = {k: v for k, v in w.items() if k not in ("u", "maybe")}
    out["w"] = t
    out.setdefault("h", w["w"])
    return out


def apply_text(words, text):
    """Keeps timings when a transcript is edited. Words left as they were keep their exact timing; a changed stretch
    takes the time of the words it replaces, and an added word the gap where it was put. Nothing is spread over the
    whole clip, so captions stay in step with the speech after a correction."""
    from difflib import SequenceMatcher
    tokens = text.split()
    if not tokens or not words:
        return []
    if len(tokens) == len(words):
        return [_typed(w, t) for w, t in zip(words, tokens)]
    out = []
    ops = SequenceMatcher(None, [_bare(w["w"]) for w in words], [_bare(t) for t in tokens], autojunk=False)
    for op, i1, i2, j1, j2 in ops.get_opcodes():
        if op == "equal":
            out += [_typed(w, t) for w, t in zip(words[i1:i2], tokens[j1:j2])]
            continue
        new = tokens[j1:j2]
        if not new:
            continue                    # deleted words take their time with them
        if op == "replace" and i2 - i1 == j2 - j1:
            out += [_typed(w, t) for w, t in zip(words[i1:i2], new)]
            continue
        if i2 > i1:
            a, b = words[i1]["s"], words[i2 - 1]["e"]
        else:                           # inserted: into the gap before the next word, or after the last one
            a = words[i1 - 1]["e"] if i1 else words[0]["s"]
            b = words[i1]["s"] if i1 < len(words) else words[-1]["e"] + .3 * len(new)
            if b - a < .1 * len(new):   # no gap there: share the neighbouring words' time
                a = words[i1 - 1]["s"] if i1 else a
                b = max(b, a + .1 * len(new))
        heard = " ".join(w["w"] for w in words[i1:i2])
        step = (b - a) / len(new)
        out += [{"w": t, "s": round(a + k * step, 3), "e": round(a + (k + 1) * step, 3),
                 **({"h": heard} if heard and k == 0 else {})} for k, t in enumerate(new)]
    out.sort(key=lambda w: w["s"])
    return out


def corrections(before, after):
    """[(heard, written)] single-word spelling corrections the user made between two versions of a clip's words,
    for remembering them on later streams (vocab.remember). Whole rewrites and added or removed words are not
    corrections of a misheard word, so they are left out."""
    from difflib import SequenceMatcher
    a, b = [w["w"] for w in before], [w["w"] for w in after]
    out = []
    for op, i1, i2, j1, j2 in SequenceMatcher(None, [_bare(x) for x in a], [_bare(x) for x in b],
                                              autojunk=False).get_opcodes():
        if op == "replace" and i2 - i1 == j2 - j1 and i2 - i1 <= 2:
            for x, y in zip(a[i1:i2], b[j1:j2]):
                x, y = re.sub(r"[^\w'/-]", "", x), re.sub(r"[^\w'/-]", "", y)
                if x and y and x != y:
                    out.append((x, y))
    return out


def bgr(rgb, alpha=0):
    """ASS colours are written alpha, blue, green, red, where alpha 0 is solid."""
    rgb = (rgb or "FFFFFF").upper()
    return "&H%02X%s%s%s" % (alpha, rgb[4:6], rgb[2:4], rgb[0:2])


def highlight(rgb):
    return "{\\c%s&}" % bgr(rgb)


def shown(text, style):
    return text.upper() if style["upper"] else text


def font_for(text, style):
    return DEVANAGARI_FONT if DEVANAGARI.search(text) else style["font"]


def hook_event(text, length):
    """The hook line at the top: it pops in, holds, and fades as the clip gets going."""
    lines = hook_lines(text)
    if not lines:
        return ""
    end = min(HOOK_SECONDS, max(length, .5))
    return "Dialogue: 1,%s,%s,Hook,,0,0,0,,{\\fad(0,%d)\\fscx%d\\fscy%d\\t(0,%d,\\fscx100\\fscy100)}%s" % (
        stamp(0), stamp(end), HOOK["fade_ms"], HOOK["pop"], HOOK["pop"], HOOK["pop_ms"],
        "\\N".join(escape(line) for line in lines))


def header(style, sample="", hook="", stacked=False, has_words=True):
    box_alpha = round(255 * (1 - style["box_opacity"] / 100))
    border = 3 if style["box"] else 1
    outline = 14 if style["box"] else style["outline_width"]       # with a box, Outline is the box padding
    outline_colour = bgr(style["box_color"], box_alpha) if style["box"] else bgr(style["outline"])
    return ("[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 2\n"
            "ScaledBorderAndShadow: yes\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
            "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
            "MarginL, MarginR, MarginV, Encoding\n"
            "Style: Cap,%s,%d,%s,%s,%s,%s,%d,%d,0,0,100,100,%d,%d,%d,%d,%d,2,%d,%d,%d,1\n"
            "%s\n"
            "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n") % (
        font_for(sample, style), style["size"], bgr(style["text"]),
        bgr(style["text"]) if style["highlight_mode"] != "fill" else bgr(style["text"]),
        outline_colour, bgr(style["shadow_color"], 96), -1 if style["bold"] else 0, -1 if style["italic"] else 0,
        style["spacing"], style["tilt"], border, outline, style["shadow"], *caption_margins(style),
        caption_y(style, stacked),
        hook_style(hook) + tally_style(tally_y(style, stacked, has_words)))


def tally_style(y=None):
    """Top-centred, yellow on black, letters spaced a little apart like a game's own kill banner."""
    return "Style: Tally,%s,%d,%s,&H00FFFFFF,&H00000000,&H60000000,-1,0,0,0,100,100,2,0,1,%d,2,8,60,60,%d,1\n" % (
        TALLY["font"], TALLY["size"], bgr(TALLY["color"]), TALLY["outline"], TALLY["y"] if y is None else y)


def tally_events(marks, length):
    """One pop-up per kill. Each lasts until the next kill, so a fast double kill reads KILL then DOUBLE KILL."""
    out = []
    for i, (at, label) in enumerate(marks):
        end = min(at + TALLY_SECONDS, marks[i + 1][0] if i + 1 < len(marks) else at + TALLY_SECONDS, length)
        if end - at < .1:
            continue
        out.append("Dialogue: 2,%s,%s,Tally,,0,0,0,,{\\fad(0,%d)\\fscx%d\\fscy%d\\t(0,%d,\\fscx100\\fscy100)}%s" % (
            stamp(at), stamp(end), TALLY["fade_ms"], TALLY["pop"], TALLY["pop"], TALLY["pop_ms"], escape(label)))
    return out


def hook_style(hook=""):
    """Top-centred (alignment 8), white on a heavy black outline."""
    return "Style: Hook,%s,%d,&H00FFFFFF,&H00FFFFFF,&H00000000,&H60000000,-1,0,0,0,100,100,0,0,1,%d,%d,8,60,60,%d,1\n" % (
        font_for(hook, {"font": HOOK["font"]}), HOOK["size"], HOOK["outline"], HOOK["shadow"], HOOK["y"])


def entrance(style, first):
    """Tags that animate a line as it appears. Only the first event of a line animates, so it does not repeat."""
    if not first:
        return ""
    return {"bounce": "{\\fscx70\\fscy70\\t(0,110,\\fscx108\\fscy108)\\t(110,190,\\fscx100\\fscy100)}",
            "fade": "{\\fad(140,0)}",
            "slide": "{\\fad(100,0)\\frx40\\t(0,160,\\frx0)}"}.get(style["animation"], "")


def word_tags(style):
    """How the spoken word looks."""
    mode = style["highlight_mode"]
    pop = "\\fscx100\\fscy100\\t(0,70,\\fscx124\\fscy124)\\t(70,150,\\fscx112\\fscy112)" \
        if style["animation"] == "pop" else ""
    if mode == "color":
        return "{\\c%s&%s}" % (bgr(style["highlight"]), pop)
    if mode == "box":       # a thick outline in the highlight colour reads as a rounded box behind the word
        return "{\\3c%s&\\bord%d\\c%s&%s}" % (bgr(style["highlight"]), max(style["outline_width"], 6) + 10,
                                              bgr(style["text"]), pop)
    return "{%s}" % pop if pop else ""


def plain_tags(style, first=False):
    """Undoes the spoken word's look for the words after it, without cancelling the line's entrance animation."""
    border = 14 if style["box"] else style["outline_width"]
    outline = bgr(style["box_color"], round(255 * (1 - style["box_opacity"] / 100))) if style["box"] \
        else bgr(style["outline"])
    scale = ""
    if style["animation"] == "pop":
        scale = "\\fscx100\\fscy100"
    elif first and style["animation"] in ("bounce", "slide"):
        scale = entrance(style, True)[1:-1]         # the same timed tags, so these words keep animating in step
    return "{\\c%s&\\3c%s&\\bord%d%s}" % (bgr(style["text"]), outline, border, scale)


def build_ass(words, start, end, style=None, hook="", tally=(), stacked=False, **old):
    """words are in stream time; output times are relative to the clip start. hook is the opening line, if any.
    stacked: the clip uses the webcam-over-game layout, which moves a Middle caption onto the line between them.

    old keeps the former call style working: size=, margin=, color=.
    """
    style = dict(style or style_of({}))
    if old:
        style.update({k: v for k, v in (("size", old.get("size")), ("y", old.get("margin")),
                                        ("highlight", old.get("color"))) if v is not None})
        if old.get("margin") is not None:
            style["place"] = "custom"
    inside = [w for w in words if w["e"] > start and w["s"] < end]
    lines = group_words(inside, style["words"], max_span=style["span"])
    events = []
    for n, line in enumerate(lines):
        # The last word lingers a moment, so a line never blinks off the instant it is said.
        hold = min(line[-1]["e"] + HOLD, lines[n + 1][0]["s"]) if n + 1 < len(lines) else line[-1]["e"] + HOLD
        texts = [shown(x["w"], style) for x in line]
        if style["highlight_mode"] == "fill":      # one event; each word fills with colour as it is said
            a = max(line[0]["s"], start) - start
            b = max(min(hold, end) - start, a + 0.05)
            parts = []
            for i, x in enumerate(line):
                nxt = line[i + 1]["s"] if i + 1 < len(line) else line[-1]["e"]
                parts.append("{\\kf%d}%s" % (max(int((nxt - x["s"]) * 100), 1), texts[i]))
            body = "{\\1c%s&\\2c%s&}" % (bgr(style["highlight"]), bgr(style["text"])) + " ".join(parts)
            events.append("Dialogue: 0,%s,%s,Cap,,0,0,0,,%s%s" % (stamp(a), stamp(b), entrance(style, True), body))
            continue
        for i, w in enumerate(line):
            a = max(w["s"], start) - start
            nxt = line[i + 1]["s"] if i + 1 < len(line) else hold
            b = max(min(nxt, end) - start, a + 0.05)
            body = " ".join((word_tags(style) + t + plain_tags(style, i == 0)) if j == i else t
                            for j, t in enumerate(texts))
            events.append("Dialogue: 0,%s,%s,Cap,,0,0,0,,%s%s" % (stamp(a), stamp(b), entrance(style, i == 0), body))
    top = hook_event(hook, end - start)
    if top:
        events.append(top)
    events += tally_events(list(tally), end - start)
    sample = " ".join(w["w"] for w in inside)
    return header(style, sample, hook, stacked, bool(lines)) + "\n".join(events) + "\n"
