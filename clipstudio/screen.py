"""What the screen says in games that have no HUD reader: a death screen, a boss's health bar.

Souls-likes and most action games show the same two things. A death fades to a dark screen with red text in the
middle (YOU DIED in Dark Souls and Elden Ring, 死 in Sekiro, 殒命 in Phantom Blade Zero). A boss fight puts a long thin
health bar across the top or bottom of the screen for as long as the boss lives. So, with nothing to teach:
    a death screen is a death;
    a stretch with a boss bar is an attempt at that boss, ended by a death screen or by the bar going away (a win).

Measured on a real Phantom Blade Zero stream: all 14 death screens found, two plain fades into cutscenes (dark, no
red) left alone, and every boss attempt matched: the bar reads about 0.25 of the band's width in a fight and 0.11-0.13
outside one. A long line alone is not a boss bar, though: on another stream, subtitles, cinema bars and the title menu
made 14 false "boss fights". A boss bar is centred, its left end stays put while its right end moves as the boss
loses health (a centred subtitle moves at both ends), and it does not touch the screen's edge (cinema bars do). A
stretch that ends in a death screen needs only to be centred.

Frames are read 2 a second at 192 x 108, a few stretches of the stream at once, with the webcam masked out.
"""
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .media import HIDE, input_args
from .paths import tool

W, H = 192, 108
EVERY = .5                  # seconds between samples
PIECE = 600                 # seconds of stream per reading process
DARK = 20                   # mean brightness (0-255) of a death screen, the webcam left out
RED_SHARE = .08             # share of the middle in strong red: death text held .13, a red-lit dark cave peaked .046
BAR_EDGE = 18               # brightness step that marks a bar's edge
BAR_ON = .19                # a boss bar's length, as a share of the band's width, smoothed over 10 seconds
SMOOTH = 20                 # samples (10 seconds) for that median
MIN_ATTEMPT = 20            # seconds a boss bar must stay to be a fight
DEATH_AFTER = 16            # a death screen this soon after the bar goes means the attempt was lost
WIN_CLEAR = 25              # no death screen for this long after the bar goes: the boss is down
SAME_FIGHT = 150            # attempts closer than this are the same boss
EDGE_X = 25                 # a line starting this close to the band's left end runs off the screen: a cinema bar
CENTRE = 20                 # a boss bar's middle is within this many pixels of the screen's middle (96)
STILL_LEFT = 8              # how much its left end may wander (interquartile range, pixels)
MOVES = 3                   # how much more its right end must move than its left: the bar shrinking
FOLLOW_GAP = 6              # seconds a nearly empty bar may go unseen before the fight is over


def sample_filter(view):
    return ("%s,select='isnan(prev_selected_t)+gte(t-prev_selected_t\\,%.2f)',scale=%d:%d,showinfo"
            % (view, EVERY - .02, W, H))


def read_piece(source, start, length, view, mask):
    """[(time, dark, red, top bar, bottom bar)] for one stretch of the stream."""
    cmd = [tool("ffmpeg"), "-v", "info", "-nostats", "-ss", "%.3f" % start,
           "-t", "%.3f" % length, *input_args(source), "-an", "-vf", sample_filter(view), "-fps_mode", "passthrough",
           "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    out = subprocess.run(cmd, capture_output=True, creationflags=HIDE)
    stamps = [float(m) for m in re.findall(rb"pts_time:([\d.]+)", out.stderr)]
    size = W * H * 3
    count = min(len(out.stdout) // size, len(stamps))
    if not count:
        return []
    frames = np.frombuffer(out.stdout[:count * size], np.uint8).reshape(count, H, W, 3)
    return [(start + t, *measure(f, mask)) for t, f in zip(stamps[:count], frames)]


def measure(frame, mask):
    """(dark, red, top bar, bottom bar) of one 192 x 108 frame. mask is False over the webcam."""
    f = frame.astype(np.float32)
    lum = f[..., 0] * .299 + f[..., 1] * .587 + f[..., 2] * .114
    dark = float(lum[mask].mean())
    mid = f[25:80, 60:132]
    r, g, b = mid[..., 0], mid[..., 1], mid[..., 2]
    red = float(((r > 90) & (r > 1.8 * g) & (r > 1.8 * b)).mean())
    return (dark, red) + bar(lum, (2, 24), mask) + bar(lum, (84, 106), mask)


def bar(lum, rows, mask):
    """(length as a share of the band's width, row, left end, right end) of the longest thin horizontal edge in a
    band across the middle of the screen."""
    band = lum[rows[0]:rows[1], 20:172]
    keep = mask[rows[0] + 1:rows[1], 20:172]
    edge = (np.abs(np.diff(band, axis=0)) > BAR_EDGE) & keep
    edge[:, 1:-1] |= edge[:, :-2] & edge[:, 2:]         # a one-pixel gap does not break a bar
    best = (0, 0, 0, 0)
    for y, row in enumerate(edge):
        run = 0
        for x, on in enumerate(row):
            run = run + 1 if on else 0
            if run > best[0]:
                best = (run, rows[0] + y + 1, x + 20 - run + 1, x + 20)
    return (best[0] / band.shape[1],) + best[1:]


def webcam_mask(facecam, area):
    """False over the webcam, in 192 x 108 game-picture pixels. facecam and area are in source pixels."""
    mask = np.ones((H, W), bool)
    if facecam and area:
        ax, ay, aw, ah = area
        x, y, w, h = facecam
        x0, x1 = int((x - ax) / aw * W) - 2, int((x + w - ax) / aw * W) + 2
        y0, y1 = int((y - ay) / ah * H) - 2, int((y + h - ay) / ah * H) + 2
        mask[max(y0, 0):max(y1, 0), max(x0, 0):max(x1, 0)] = False
    return mask


def scan(source, duration, view="scale=1920:1080", facecam=None, area=None, on_progress=None):
    """The whole stream's samples, as arrays: times, dark, red, and per band (top, bottom) its longest line's length
    share, with _row, _x0 and _x1 for where it is."""
    mask = webcam_mask(facecam, area)
    pieces = [(float(a), min(PIECE, duration - a)) for a in np.arange(0, duration, PIECE)]
    rows, done = [], 0
    with ThreadPoolExecutor(max_workers=max(min((os.cpu_count() or 4) // 3, 4), 1)) as pool:
        for got in pool.map(lambda p: read_piece(source, p[0], p[1], view, mask), pieces):
            rows += got
            done += 1
            if on_progress:
                on_progress(done / max(len(pieces), 1))
    rows.sort()
    if not rows:
        return None
    cols = [np.array(c, dtype=np.float64) for c in zip(*rows)]
    names = ("times", "dark", "red", "top", "top_row", "top_x0", "top_x1", "bottom", "bottom_row", "bottom_x0",
             "bottom_x1")
    return dict(zip(names, cols))


# ---- reading the samples
def runs(on, times, least=0.0):
    """[(start, end)] of the stretches where on is True, at least `least` seconds long."""
    out, start = [], None
    for i, v in enumerate(list(on) + [False]):
        if v and start is None:
            start = i
        elif not v and start is not None:
            if times[i - 1] - times[start] >= least:
                out.append((float(times[start]), float(times[i - 1])))
            start = None
    return out


def deaths(screens):
    """Times a death screen comes up: dark, with red text in the middle, for a second or more."""
    on = (screens["dark"] < DARK) & (screens["red"] > RED_SHARE)
    return [a for a, b in runs(on, screens["times"], EVERY * 1.5)]


def smoothed(values):
    half = SMOOTH // 2
    return np.array([np.median(values[max(i - half, 0):i + half + 1]) for i in range(len(values))])


def spread(values):
    return float(np.percentile(values, 75) - np.percentile(values, 25)) if len(values) else 99.0


def boss_bar(screens, band, a, b, ends_in_death):
    """Is the long line in this band from a to b a boss's health bar? See the module's note."""
    t = screens["times"]
    k = (t >= a) & (t <= b) & (screens[band] > .1)
    if band + "_x0" not in screens or not k.any():
        return ends_in_death            # samples without positions (older tests): only a death decides
    row, x0, x1 = screens[band + "_row"][k], screens[band + "_x0"][k], screens[band + "_x1"][k]
    on_row = np.abs(row - np.median(row)) <= 2
    x0, x1 = x0[on_row], x1[on_row]
    if not len(x0):
        return False
    left = float(np.median(x0))
    middle = left + float((x1 - x0).max()) / 2
    if left < EDGE_X or abs(middle - W / 2) > CENTRE:
        return False                    # a cinema bar off the edge, or a line to one side
    if ends_in_death:
        return True
    return spread(x0) <= STILL_LEFT and spread(x1) >= spread(x0) + MOVES


def follow(screens, band, a, b):
    """The fight's real end: a boss at low health has a short bar the length test misses, so the bar is followed by
    its left end, which does not move, until it is gone for FOLLOW_GAP seconds."""
    if band + "_x0" not in screens:
        return b
    t, share = screens["times"], screens[band]
    row, x0 = screens[band + "_row"], screens[band + "_x0"]
    k = (t >= a) & (t <= b) & (share > .1)
    if not k.any():
        return b
    anchor_row, anchor_x0 = float(np.median(row[k])), float(np.median(x0[k]))
    seen = (np.abs(row - anchor_row) <= 2) & (np.abs(x0 - anchor_x0) <= 3) & (share > .02)
    end = b
    for i in np.flatnonzero(t > b):
        if t[i] - end > FOLLOW_GAP:
            break
        if seen[i]:
            end = float(t[i])
    return end


def attempts(screens, died=None):
    """Boss attempts: [{"start", "end", "won", "death"}], from both bands, keeping only lines that are boss bars."""
    died = deaths(screens) if died is None else died
    t = screens["times"]
    found = []
    for band in ("top", "bottom"):
        for a, b in runs(smoothed(screens[band]) > BAR_ON, t, MIN_ATTEMPT):
            end = follow(screens, band, a, b)       # where the bar really goes, at low health too
            death = next((d for d in died if end - 5 <= d <= end + DEATH_AFTER), None)
            if boss_bar(screens, band, a, b, death is not None):     # judged on the clearly seen part only
                found.append((a, end))
    found.sort()
    out = []
    for a, b in found:
        if out and a < out[-1]["end"]:
            continue                    # both bands saw the same fight
        death = next((d for d in died if b - 5 <= d <= b + DEATH_AFTER), None)
        later = [d for d in died if b < d <= b + WIN_CLEAR]
        clear = t[-1] - b >= WIN_CLEAR
        out.append({"start": a, "end": b, "won": bool(death is None and not later and clear), "death": death})
    return out


def fights(tries):
    """Attempts grouped by boss: one list per boss, in order."""
    out = []
    for attempt in tries:
        if out and attempt["start"] - out[-1][-1]["end"] <= SAME_FIGHT and not out[-1][-1]["won"]:
            out[-1].append(attempt)
        else:
            out.append([attempt])
    return out
