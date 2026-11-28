"""Removing dead air from a clip without cutting what matters, the way the game's genre says what matters.

Silence is easy to find: no words in the transcript. But a silent stretch is not always dead. In a shooter the gunfire
and kills are the clip even when the streamer says nothing; in a souls-like the boss fight is; in a horror game the
quiet before the scare is the scare. So a silent stretch is cut only when nothing in it is protected:

    every game    the streamer laughing or yelling, a sudden loud moment, the clip's first and last second,
                  any kill, death or clutch marked on the clip with the 10 seconds that led to it, any assist
    shooters      gunfire and explosions (and fighting, sports and racing: hits, crowds, crashes)
    souls, story  a boss's health bar on screen, and death screens (screen.py)
    horror        cut only long silences, so the build-up stays

and each genre has its own idea of how long a pause is too long: a simulator or just-chatting stream is the streamer
talking, so pauses go quickly; a horror stream keeps its tension. What stays is never shorter than MIN_KEEP.
"""
import numpy as np

from . import games, screen

KEEP = .25              # seconds of a pause kept on each side of a cut, so speech never sounds clipped
MIN_CUT = .4            # a cut shorter than this is not worth the jump
MIN_KEEP = 10.0         # a clip is never tightened below this
EDGES = 1.0             # the first and last second always stay: the hook, and the ending
LOUD_JUMP = 9           # dB over the clip's usual level: something happened, even with no words
EVENT_KINDS = ("kill", "death", "assist", "clutch", "team_kill", "laugh")
LEAD_UP = 10            # seconds before a kill or death that always stay: a sword fight sounds like nothing to the
                        # sound model and a normal enemy has no boss bar, but it is what the clip is about

# How long a silence may run before it goes, per genre, in seconds.
GAPS = {"shooter": 1.2, "royale": 1.2, "moba": 1.2, "fighting": 1.0, "sports": 1.2, "racing": 1.2, "souls": 2.0,
        "story": 1.5, "horror": 3.0, "sandbox": 1.0, "sim": .9, "stream": .8, "": 1.5}
ACTION = ("shooter", "royale", "moba", "fighting", "sports", "racing")       # their game sound is the action
SCREEN = ("souls", "story", "horror", "sandbox")                               # boss bars and death screens
SIMS = ("ets2",)


def genre(key):
    """The genre that decides what is dead air: the clip genres (games.genre_of), the action ones, sims, streams."""
    if key in SIMS:
        return "sim"
    found = games.genre_of(key)
    if found:
        return found
    kind = games.GAMES.get(key, {}).get("kind", "")
    return kind if kind in ("shooter", "royale", "moba", "fighting", "stream") else ""


def merge(ranges):
    out = []
    for a, b in sorted(ranges):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def minus(span, holes):
    """The parts of span (a, b) outside holes [[a, b], ...]."""
    a, b = span
    out = []
    for h0, h1 in merge(holes):
        if h1 <= a or h0 >= b:
            continue
        if h0 > a:
            out.append([a, h0])
        a = max(a, h1)
    if a < b:
        out.append([a, b])
    return out


def picture(sid):
    """The per-second "motion" and "newness" of the game picture saved by analysis, or, for a stream analysed before
    analysis measured it, the long video section's event track (the same measures). None when neither has it."""
    from .paths import signals_file
    try:
        with np.load(signals_file(sid)) as z:
            if "motion" in z.files:
                return {"motion": z["motion"].astype(np.float64), "newness": z["newness"].astype(np.float64)}
    except (OSError, ValueError, KeyError):
        pass
    from .editor import signals
    lanes = signals.load_lanes(sid)
    return {k: np.asarray(v, dtype=np.float64) for k, v in lanes.items()} if lanes.get("motion") else None


def protected(clip, kind, lanes=None, loud=None, screens=None, picture=None):
    """[[a, b], ...] of the clip that may not be cut, in stream time. With the picture known, seconds with action
    or something new on screen are kept even when nobody talks: no talk is not dead air."""
    start, end = clip["start"], clip["end"]
    keep = [[start, start + EDGES], [end - EDGES, end]]
    for e in clip.get("events") or []:
        if e.get("kind") in ("kill", "death", "clutch"):
            keep.append([e["t"] - LEAD_UP, e["t"] + 3])         # the fight that led to it is the clip's story
        elif e.get("kind") in EVENT_KINDS:
            keep.append([e["t"] - 3, e["t"] + 2])
    first, last = int(max(start - 1, 0)), int(end + 1)

    def busy(name, level, before, after):
        if lanes is None or name not in lanes:
            return
        lane = np.asarray(lanes[name], dtype=np.float64)
        for s in range(first, min(last, lane.size)):
            if lane[s] > level:
                keep.append([s - before, s + 1 + after])
    busy("laugh", .2, 1, 2)
    busy("shout", .2, 1, 2)
    busy("cheer", .3, 1, 2)
    if kind in ACTION:
        busy("gun", .3, 1, 1.5)
        busy("boom", .3, 1, 1.5)
    if loud is not None and len(loud):
        loud = np.asarray(loud, dtype=np.float64)
        part = loud[first:min(last, loud.size)]
        if part.size:
            usual = float(np.median(part))
            for s in range(first, min(last, loud.size)):
                if loud[s] > usual + LOUD_JUMP:
                    keep.append([s - 1, s + 2])
    if picture is not None and len(picture.get("motion", [])):
        from .editor import signals
        motion = signals.smooth(np.asarray(picture["motion"], dtype=np.float64))
        newness = signals.smooth(np.asarray(picture.get("newness", []), dtype=np.float64))
        for s in range(first, min(last, motion.size)):
            if motion[s] > signals.ACTION or (s < newness.size and newness[s] > signals.NEW_VIEW and motion[s] > 5):
                keep.append([s - .5, s + 1.5])
    if kind in SCREEN and screens is not None and len(screens.get("times", [])):
        t = screens["times"]
        k = (t >= start - 10) & (t <= end + 10)
        if k.any():
            on = np.zeros(t.size, bool)
            for band in ("top", "bottom"):
                if band in screens:
                    on |= screen.smoothed(screens[band]) > screen.BAR_ON
            on |= (screens["dark"] < screen.DARK) & (screens["red"] > screen.RED_SHARE)
            for a, b in screen.runs(on & k, t):
                keep.append([a - 1, b + 1])
    return merge(keep)


def cuts_for(clip, words, kind="", lanes=None, loud=None, screens=None, picture=None):
    """New cuts [[a, b], ...] in stream time that take the dead air out of the clip. The clip's own cuts stay."""
    from . import edit as clip_edit
    start, end = clip["start"], clip["end"]
    gap = GAPS.get(kind, GAPS[""])
    said = merge([[w["s"] - .15, w["e"] + .2] for w in words or [] if w["e"] > start and w["s"] < end])
    already = clip_edit.merge(clip_edit.settings(clip)["cuts"])
    quiet = minus((start, end), said + [list(c) for c in already])
    keep = protected(clip, kind, lanes, loud, screens, picture)
    found = []
    for part in quiet:
        for a, b in minus(tuple(part), keep):
            if b - a >= gap:
                a, b = a + KEEP, b - KEEP
                if b - a >= MIN_CUT:
                    found.append([round(a, 2), round(b, 2)])
    room = clip_edit.length(clip) - MIN_KEEP
    out = []
    for a, b in sorted(found, key=lambda c: c[1] - c[0], reverse=True):     # the longest silences go first
        if b - a <= room:
            out.append([a, b])
            room -= b - a
    return sorted(out)


def context(sid):
    """(lanes, loudness, screens) saved by analysis for one stream, any of them None when missing."""
    from . import analyze
    from .paths import signals_file
    lanes, loud, screens = analyze.load_lanes(sid), None, None
    try:
        with np.load(signals_file(sid)) as z:
            loud = z["loud"].astype(np.float64) if "loud" in z.files else None
            if "screen_times" in z.files:
                screens = {k[len("screen_"):]: z[k].astype(np.float64) for k in z.files if k.startswith("screen_")}
    except (OSError, ValueError, KeyError):
        pass
    return lanes, loud, screens
