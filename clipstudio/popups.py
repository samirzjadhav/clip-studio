"""Kill and death pop-ups from the user's own files: a GIF or picture that pops onto the screen and a sound, at the
frame each kill or death lands.

The files live in one folder (Settings: Pop-ups folder; by default ClipStudio\\popups in the app's data), named by
level: kill1, kill2, kill3, kill4, ace and death, each as a picture (.gif, .png) and/or a sound (.mp3, .wav, .ogg,
.m4a). A level with no file simply has no pop-up or no sound. The times come from the game's HUD (clip events), the
same ones the kill counter and zooms use. Pure logic, shared by the preview (ui/phone.py) and the export
(render.py), so the two never disagree.
"""
import math
import os

from . import edit as clip_edit
from .paths import data_dir

KINDS = ("kill1", "kill2", "kill3", "kill4", "ace", "assist", "death")
NAMES = {"kill1": "First kill", "kill2": "Second kill", "kill3": "Third kill", "kill4": "Fourth kill", "ace": "Ace",
         "assist": "Assist", "death": "Death"}
PICTURES = (".gif", ".png")
SOUNDS = (".mp3", ".wav", ".ogg", ".m4a")
SECONDS = 1.5           # how long a pop-up stays, unless the next one comes sooner
SIZE = 320              # its width on the 1080 x 1920 frame; the height follows the picture's shape
POP = .12               # grows past full size in this long...
SETTLE = .22            # ...and settles back by here
FADE_IN, FADE_OUT = .06, .25
VOLUME = .8             # under the voice: the clip's speech is at -14 LUFS

README = """Kill and death pop-ups for Clip Studio
======================================

Put your own pop-up pictures and sounds in this folder. Name each file after the moment it is for:

    kill1   the first kill in a clip
    kill2   the second kill
    kill3   the third kill
    kill4   the fourth kill
    ace     the fifth kill (an ace)
    assist  an assist (a teammate finished the enemy you hit)
    death   a death

Pictures: .gif (animated is fine) or .png (transparent background looks best).
Sounds:   .mp3, .wav, .ogg or .m4a. Keep them short, about 1 second.

Examples: kill1.gif, kill1.mp3, ace.gif, ace.mp3, death.png, death.wav

A moment with no picture shows nothing; a moment with no sound plays nothing.
Turn pop-ups and sounds on or off for each clip in the review desk's Clip tab.
"""


def default_folder():
    return os.path.join(data_dir(), "popups")


def folder(settings=None):
    """The pop-ups folder, made (with a short how-to) the first time it is needed."""
    if settings is None:
        from .settings import Settings
        settings = Settings()
    path = settings.get("popups_folder") or default_folder()
    try:
        os.makedirs(path, exist_ok=True)
        guide = os.path.join(path, "README.txt")
        if not os.path.exists(guide):
            with open(guide, "w", encoding="utf-8") as f:
                f.write(README)
    except OSError:
        pass
    return path


def find(kind, kinds_of, where=None):
    """The user's file for this level with one of these extensions, or None."""
    where = where or folder()
    try:
        names = {n.lower(): n for n in os.listdir(where)}
    except OSError:
        return None
    for ext in kinds_of:
        name = names.get(kind + ext)
        if name:
            return os.path.join(where, name)
    return None


def picture(kind, where=None):
    return find(kind, PICTURES, where)


def sound(kind, where=None):
    return find(kind, SOUNDS, where)


def present(where=None):
    """{kind: (picture or None, sound or None)} for the levels that have any file."""
    out = {}
    for kind in KINDS:
        pic, snd = picture(kind, where), sound(kind, where)
        if pic or snd:
            out[kind] = (pic, snd)
    return out


def kind_for(n):
    """The pop-up for the n-th kill of a clip."""
    return "ace" if n >= 5 else "kill%d" % n


def events(clip):
    """[(finished-clip seconds, kind)] for this clip's kills, assists and deaths, in order."""
    keep = clip_edit.keep_ranges(clip)
    found = sorted((e["t"], e["kind"]) for e in clip.get("events") or []
                   if e.get("kind") in ("kill", "assist", "death") and clip["start"] <= e["t"] <= clip["end"])
    out, kills = [], 0
    for t, what in found:
        if what == "kill":
            kills += 1
        at = clip_edit.to_output(t, keep)
        if at is not None:
            out.append((round(at, 3), kind_for(kills) if what == "kill" else what))
    return out


def stickers(clip, where=None):
    """[(start, end, kind, picture path)] to show. Each lasts until the next one. Empty when turned off."""
    if not clip_edit.settings(clip).get("popups", True):
        return []
    files = present(where)
    marks = events(clip)
    length = clip_edit.length(clip)
    out = []
    for i, (at, kind) in enumerate(marks):
        pic = files.get(kind, (None, None))[0]
        if not pic:
            continue
        end = min(at + SECONDS, marks[i + 1][0] if i + 1 < len(marks) else at + SECONDS, length)
        if end - at >= .2:
            out.append((at, round(end, 3), kind, pic))
    return out


def sounds(clip, where=None):
    """[(finished-clip seconds, kind, sound path)] to play. Empty when turned off."""
    if not clip_edit.settings(clip).get("popup_sound", True):
        return []
    files = present(where)
    return [(at, kind, files[kind][1]) for at, kind in events(clip) if files.get(kind, (None, None))[1]]


def position(stacked):
    """The pop-up's centre on the 1080 x 1920 frame: on the right, just under where the webcam ends when stacked
    (clear of the Middle caption and of the crosshair in the middle of the game), lower otherwise."""
    if stacked:
        from .captions import seam_of
        if float(stacked) < 0:                  # the webcam is at the bottom: the pop-up goes above it
            return 860, seam_of(stacked) - 260
        return 860, seam_of(stacked) + 260
    return 860, 1330


def scale_at(u):
    """How big the pop-up is u seconds after it appears: a pop past full size, a settle, then a slow pulse.
    render.popup_scale writes the same curve for FFmpeg."""
    if u < POP:
        return .3 + (1.2 - .3) * u / POP
    if u < SETTLE:
        return 1.2 - .2 * (u - POP) / (SETTLE - POP)
    return 1 + .03 * math.sin(12 * (u - SETTLE))     # the pulse starts from full size, no jump


def opacity_at(u, length):
    if u < 0 or u > length:
        return 0.0
    return min(1.0, u / FADE_IN if FADE_IN else 1, (length - u) / FADE_OUT)
