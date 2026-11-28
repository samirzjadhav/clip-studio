"""Finds the streamer's webcam inside a recording, so the webcam-over-game layout needs no box drawn by hand.

Frames are sampled across the stream and searched for faces. The streamer's face is the one that turns up most
often in one spot; faces in the game, and pictures shown on stream for a few minutes, are in fewer frames. Streamers
move their webcam now and then, so the same face (same size, close by) in other spots counts too: each spot gets
its own box, and every clip uses the box from the nearest moment the webcam was seen.

The box's edges are the straight lines that stay put in the frames where the webcam was in its main spot (the
overlay's frame or border) while the game around it changes. When no such border is found, a box of the stacked
layout's shape is drawn around the face.
"""
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .media import HIDE, input_args
from .paths import tool, _sub

SAMPLES = 40
WIDTH = 1920                # a webcam face is small: frames are read at full HD so the face finder can see it
MIN_HITS = 4                # the main spot must show the face in at least this many frames
CAM_ASPECT = 1080 / 680     # the webcam strip in the stacked layout (render.layout_filter)
STEADY = .7                 # share of frames in which an edge pixel must be an edge to count as part of a border
LINE = .55                  # share of a border line that must be steady edge


def sample_times(duration, count=SAMPLES):
    """Moments spread across the stream, skipping its first and last minutes of menus and goodbyes."""
    return [float(t) for t in np.linspace(duration * .05, duration * .95, count)] if duration > 0 else [0.0]


def sample_frames(source, duration, count=SAMPLES, width=WIDTH, times=None):
    """(times, grey frames) read four at a time. Frames that could not be read are left out with their times."""
    times = sample_times(duration, count) if times is None else times

    def grab(t):
        cmd = [tool("ffmpeg"), "-v", "error", "-ss", "%.2f" % t, *input_args(source), "-frames:v", "1",
               "-vf", "scale=%d:-2,format=gray" % width, "-f", "rawvideo", "-"]
        out = subprocess.run(cmd, capture_output=True, creationflags=HIDE).stdout
        return np.frombuffer(out, np.uint8).reshape(-1, width) if out and len(out) % width == 0 else None

    with ThreadPoolExecutor(4) as pool:
        read = list(pool.map(grab, times))
    pairs = [(t, f) for t, f in zip(times, read) if f is not None]
    heights = {f.shape[0] for _, f in pairs}
    if not pairs or len(heights) != 1:
        return [], None
    return [t for t, _ in pairs], np.stack([f for _, f in pairs])


def faces(frames):
    """(frame index, x, y, w, h) for every face found, in frame pixels."""
    import cv2
    finder = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    found = []
    for i, frame in enumerate(frames):
        small = max(frame.shape[1] // 48, 18)
        for x, y, w, h in finder.detectMultiScale(cv2.equalizeHist(frame), scaleFactor=1.1, minNeighbors=5,
                                                  minSize=(small, small)):
            found.append((i, int(x), int(y), int(w), int(h)))
    return found


def spots(found):
    """Faces grouped by place and size: [{"frames": {...}, "hits": [...]}], most frames first."""
    groups = []
    for hit in sorted(found, key=lambda f: f[0]):
        _, x, y, w, h = hit
        cx, cy = x + w / 2, y + h / 2
        for g in groups:
            gx, gy, gw = g["cx"], g["cy"], g["w"]
            if abs(cx - gx) < gw * .8 and abs(cy - gy) < gw * .8 and .7 < w / gw < 1.4:
                g["hits"].append(hit)
                g["frames"].add(hit[0])
                n = len(g["hits"])
                g["cx"], g["cy"], g["w"] = gx + (cx - gx) / n, gy + (cy - gy) / n, gw + (w - gw) / n
                break
        else:
            groups.append({"cx": cx, "cy": cy, "w": w, "hits": [hit], "frames": {hit[0]}})
    return sorted(groups, key=lambda g: -len(g["frames"]))


def median_face(group):
    return tuple(int(np.median([f[k] for f in group["hits"]])) for k in (1, 2, 3, 4))


def streamer_spots(found):
    """The main spot and the other spots the same webcam moved to, or [] when no face keeps coming back.

    Another spot belongs to the webcam when its face is the same size, it is near the main spot, and it is seen in
    frames where the main spot is empty: one webcam is in one place at a time."""
    groups = spots(found)
    if not groups or len(groups[0]["frames"]) < MIN_HITS:
        return []
    main = groups[0]
    out = [main]
    taken = set(main["frames"])
    for g in groups[1:]:
        own = g["frames"] - taken
        if len(own) < 2 or not .75 < g["w"] / main["w"] < 1.33:
            continue
        if abs(g["cx"] - main["cx"]) > main["w"] * 5 or abs(g["cy"] - main["cy"]) > main["w"] * 5:
            continue
        out.append({**g, "frames": own})
        taken |= own
    return out


def streamer_face(found, shape=None):
    """The main spot's face (x, y, w, h), or None."""
    found_spots = streamer_spots(found)
    return median_face(found_spots[0]) if found_spots else None


def steady_edges(frames):
    """Edge pixels that are edges in most frames: overlay borders, not the moving game."""
    import cv2
    count = np.zeros(frames.shape[1:], np.float32)
    for frame in frames:
        count += cv2.Canny(cv2.GaussianBlur(frame, (3, 3), 0), 60, 150) > 0
    edges = count / len(frames) >= STEADY
    # a border drawn a pixel or two thick still reads as one line
    return cv2.dilate(edges.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0


def border(edges, lines, span, axis):
    """The line in lines whose stretch over span is most covered by steady edge, or None.

    axis 0 scans rows (top and bottom edges), axis 1 scans columns (left and right edges)."""
    a, b = span
    if b - a < 8:
        return None
    best, score = None, LINE
    for line in lines:
        cover = edges[line, a:b].mean() if axis == 0 else edges[a:b, line].mean()
        if cover > score:
            best, score = line, cover
    return best


def webcam_box(edges, face, shape):
    """The webcam's box around the face: its steady border where there is one, the frame's edge where it touches it,
    else a box of the stacked layout's shape around the face."""
    height, width = shape
    x, y, w, h = face
    reach_x, reach_y = int(w * 6), int(h * 5)
    left_lines = range(x - 1, max(x - reach_x, 0) - 1, -1)
    right_lines = range(x + w + 1, min(x + w + reach_x, width - 1))
    top_lines = range(y - 1, max(y - reach_y, 0) - 1, -1)
    bottom_lines = range(y + h + 1, min(y + h + reach_y, height - 1))
    # first pass: rough spans around the face, so a border is judged along the stretch it would actually cover
    rough_x = (max(x - 2 * w, 0), min(x + 3 * w, width))
    rough_y = (max(y - h, 0), min(y + 3 * h, height))
    top = border(edges, top_lines, rough_x, 0)
    bottom = border(edges, bottom_lines, rough_x, 0)
    left = border(edges, left_lines, rough_y, 1)
    right = border(edges, right_lines, rough_y, 1)
    # second pass: with the box known on one axis, check the other along its full length
    span_x = (left if left is not None else rough_x[0], right if right is not None else rough_x[1])
    span_y = (top if top is not None else rough_y[0], bottom if bottom is not None else rough_y[1])
    top = border(edges, top_lines, span_x, 0) if top is None else top
    bottom = border(edges, bottom_lines, span_x, 0) if bottom is None else bottom
    left = border(edges, left_lines, span_y, 1) if left is None else left
    right = border(edges, right_lines, span_y, 1) if right is None else right
    found = [v is not None for v in (left, top, right, bottom)]
    if sum(found) >= 3:
        # a missing side is the frame's edge (a webcam in a corner) or mirrors the face's spacing on the other side
        left = left if left is not None else max(x - (right - x - w), 0)
        right = right if right is not None else min(x + w + (x - left), width)
        top = top if top is not None else max(y - (bottom - y - h) // 3, 0)
        bottom = bottom if bottom is not None else min(y + h + 2 * (y - top), height)
        box = (left, top, right - left, bottom - top)
        if box[2] > w * 1.5 and box[3] > h * 1.5 and box[2] * box[3] < width * height * .6:
            return box
    # no clear border: a box of the stacked layout's shape, the face a little above its middle
    bw = min(int(w * 4.2), width)
    bh = min(int(bw / CAM_ASPECT), height)
    bx = min(max(int(x + w / 2 - bw / 2), 0), width - bw)
    by = min(max(int(y + h / 2 - bh * .42), 0), height - bh)
    return bx, by, bw, bh


def still_box(frames, face, shape, width=480):
    """The webcam as the still patch around the face: a webcam's room barely changes from one moment of the stream
    to the next, the game around it always does. None when there are too few frames or the patch is not a webcam's
    shape (the game was paused on a dark screen, say)."""
    import cv2
    if len(frames) < 6:
        return None
    height = int(round(shape[0] * width / shape[1]))
    small = np.stack([cv2.resize(f, (width, height), interpolation=cv2.INTER_AREA) for f in frames])
    spread = small.astype(np.float32).std(axis=0)
    still = (spread < min(20.0, float(np.median(spread)) * .5)).astype(np.uint8)
    still = cv2.morphologyEx(still, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    still = cv2.morphologyEx(still, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(still)
    k = width / shape[1]
    x, y, w, h = (v * k for v in face)
    cx, cy = x + w / 2, y + h / 2
    votes = {}
    for dx in np.linspace(-2.2 * w, 2.2 * w, 15):             # the room on both sides of and below the face
        for dy in np.linspace(-1.2 * h, 2.2 * h, 12):
            label = labels[int(min(max(cy + dy, 0), height - 1)), int(min(max(cx + dx, 0), width - 1))]
            if label:
                votes[label] = votes.get(label, 0) + 1
    if not votes:
        return None
    best = max(votes, key=votes.get)
    bx, by, bw, bh = (int(v) for v in stats[best][:4])
    if not (bx <= cx <= bx + bw and by <= cy <= by + bh):
        return None
    if bw * bh > width * height * .35 or bw < w * 2.5 or bh < h * 2 or not .8 < bw / bh < 3.2:
        return None
    return tuple(int(round(v / k)) for v in (bx, by, bw, bh))


def shifted(box, dx, dy, shape):
    """The same box moved, kept inside the frame."""
    height, width = shape
    x, y, w, h = box
    return min(max(int(x + dx), 0), width - w), min(max(int(y + dy), 0), height - h), w, h


def find_webcams(source, duration, size, sampled=None):
    """(main box, [(time, box), ...]) in source pixels, or (None, []) when no face keeps coming back.

    The timeline has one entry for every sampled moment the webcam was seen, with the box for where it was then."""
    times, frames = sample_frames(source, duration) if sampled is None else sampled
    if frames is None or not len(frames):
        return None, []
    found_spots = streamer_spots(faces(frames))
    if not found_spots:
        return None, []
    main = found_spots[0]
    face = median_face(main)
    shape = frames.shape[1:]
    seen = frames[sorted(main["frames"])]
    box = still_box(seen, face, shape) or webcam_box(steady_edges(seen), face, shape)
    k = size[0] / frames.shape[2]

    def scaled(b):
        x, y, w, h = (int(round(v * k)) for v in b)
        x, y = max(x, 0), max(y, 0)
        return x, y, min(w, size[0] - x), min(h, size[1] - y)

    timeline = []
    for spot in found_spots:
        fx, fy, fw, fh = median_face(spot)
        here = box if spot is main else shifted(box, fx + fw / 2 - face[0] - face[2] / 2,
                                                fy + fh / 2 - face[1] - face[3] / 2, shape)
        timeline += [(round(times[i], 2), scaled(here)) for i in spot["frames"]]
    return scaled(box), sorted(timeline)


def find_webcam(source, duration, size, sampled=None):
    """The main webcam box (x, y, w, h) in source pixels, or None."""
    return find_webcams(source, duration, size, sampled)[0]


# ---- the timeline is kept beside the stream's other signals

def timeline_file(sid):
    return os.path.join(_sub("signals"), "s%d.webcam.json" % sid)


def save_timeline(sid, box, timeline):
    with open(timeline_file(sid), "w", encoding="utf-8") as f:
        json.dump({"box": list(box), "timeline": [[t, *b] for t, b in timeline]}, f)


def clear_timeline(sid):
    try:
        os.remove(timeline_file(sid))
    except OSError:
        pass


def load_timeline(sid, box):
    """(main box, timeline) saved for this stream, or (None, []) when there is none or a box drawn by hand replaced it."""
    try:
        with open(timeline_file(sid), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None, []
    main = tuple(int(v) for v in data.get("box") or [])
    if not box or main != tuple(int(v) for v in box) or not data.get("timeline"):
        return None, []
    return main, [(e[0], tuple(int(v) for v in e[1:5])) for e in data["timeline"]]


def adjusted(timeline, main, before, after, size):
    """The user moved or resized the box shown for one moment from before to after: the same change on every spot,
    so a webcam that moved during the stream is still followed. Returns (main box, timeline)."""
    dx, dy = after[0] - before[0], after[1] - before[1]
    dw, dh = after[2] - before[2], after[3] - before[3]

    def move(b):
        w, h = max(min(b[2] + dw, size[0]), 10), max(min(b[3] + dh, size[1]), 10)
        return min(max(b[0] + dx, 0), size[0] - w), min(max(b[1] + dy, 0), size[1] - h), w, h
    return move(main), [(t, move(b)) for t, b in timeline]


def box_at(sid, box, t):
    """The webcam box for a moment of the stream: where the webcam was at the nearest sampled moment, when the
    stream's box is still the one found automatically. A box drawn by hand always wins."""
    if not box:
        return box
    try:
        with open(timeline_file(sid), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return box
    if [int(v) for v in data.get("box") or []] != [int(v) for v in box] or not data.get("timeline"):
        return box
    nearest = min(data["timeline"], key=lambda e: abs(e[0] - t))
    return tuple(int(v) for v in nearest[1:5])
