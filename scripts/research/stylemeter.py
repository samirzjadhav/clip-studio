"""Measures how a published gaming video was edited (method v3). Used by measure_style_v3.py.

What it finds, and how each is told apart from what the game itself does:
- cuts, and jump cuts: a cut where the webcam corner also changes means the editor skipped time; a cut where the
  webcam carries on is the game's own camera (no webcam found: every cut is plain "cut").
- snap zooms: the frame after a cut is a centred crop of the frame before it, clearly better than no zoom at all.
- zoom ramps: the motion between frames fits one even scaling of the whole picture, HUD and corners included. An
  editor's zoom enlarges everything evenly; a game camera moving forward leaves the HUD still and moves near and far
  things at different speeds, so it does not fit.
- freeze frames: the whole picture holds still, the webcam too, while the sound carries on. A still game screen
  (a menu, a loading screen) still has a moving webcam.
- slow-motion candidates: stretches where far more frames repeat than in the rest of the video, while there is
  motion. Weak evidence: always checked by eye before use.
- pauses kept: speech found with Silero voice detection, and the gaps the editor left between phrases.
- music: YAMNet's "Music" class (index 132) per second. Other YAMNet classes are not used until their names are
  checked against the official class map.
- loud jumps: the v2 measure, for comparison.
- hook: seconds of the first minute whose picture appears again after the 2-minute mark (a flash-forward opening).
"""
import json
import os
import subprocess
import sys
import time

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from clipstudio.media import probe  # noqa: E402
from clipstudio.paths import tool  # noqa: E402

VERSION = "v3.0"
W, H = 160, 90
FLOW_HZ = 10
CUT_MIN = 18.0          # mean grey change for a cut, at least (as v2)
SNAP_ZOOMS = (1.1, 1.15, 1.25, 1.35, 1.5, 1.7, 2.0, 2.5)
STILL = 0.35            # mean grey change below which two frames are the same picture
TILE_STILL = 0.8        # the largest change in any 10x10 area below which nothing in the picture moved
RAMP_STEP = 0.008       # scale change per flow step, at least, for a zoom ramp
MUSIC_CLASS = 132
RATE = 16000


# ---- reading
def gray_frames(path, size=(W, H), fps=None):
    """Every frame of the video (or at fps) as small grey arrays, streamed so hours of video fit in memory."""
    vf = ("fps=%g," % fps if fps else "") + "scale=%d:%d:flags=area,format=gray" % size
    proc = subprocess.Popen([tool("ffmpeg"), "-v", "error", "-i", path, "-an", "-vf", vf, "-f", "rawvideo", "-"],
                            stdout=subprocess.PIPE)
    n = size[0] * size[1]
    try:
        while True:
            raw = proc.stdout.read(n)
            if len(raw) < n:
                break
            yield np.frombuffer(raw, np.uint8).reshape(size[1], size[0])
    finally:
        proc.stdout.close()
        proc.wait()


def mono_audio(path):
    raw = subprocess.run([tool("ffmpeg"), "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(RATE), "-f", "f32le",
                          "-"], capture_output=True).stdout
    return np.frombuffer(raw[:len(raw) // 4 * 4], np.float32)


# ---- the webcam corner
def find_webcam(frames):
    """(y0, y1, x0, x1) in W x H frames: the steadiest detailed block along the edges, or None (as v2)."""
    step = np.asarray(frames, dtype=np.float32)
    bh, bw = H // 6, W // 10
    blocks = {}
    for by in range(0, H - bh + 1, bh):
        for bx in range(0, W - bw + 1, bw):
            if 0 < by < H - bh and 0 < bx < W - bw:
                continue
            part = step[:, by:by + bh, bx:bx + bw]
            if float(part.std(axis=(1, 2)).mean()) > 12:
                blocks[(by, bx)] = float(np.median(np.abs(np.diff(part, axis=0)).mean(axis=(1, 2))))
    if len(blocks) < 3:
        return None
    (by, bx) = min(blocks, key=blocks.get)
    if blocks[(by, bx)] >= .5 * np.median(list(blocks.values())):
        return None
    return by, by + bh, bx, bx + bw


# ---- picture measures
def snap_zoom(before, after):
    """(zoom, score, margin) when `after` is a centred crop of `before` scaled up, else None."""
    if before.std() < 15 or after.std() < 15:
        return None
    a, b = after.astype(np.float32), before.astype(np.float32)
    plain = float(cv2.matchTemplate(b, a, cv2.TM_CCOEFF_NORMED)[0, 0])
    best = (0.0, 1.0)
    for z in SNAP_ZOOMS:
        w, h = int(W / z), int(H / z)
        x, y = (W - w) // 2, (H - h) // 2
        crop = cv2.resize(b[y:y + h, x:x + w], (W, H), interpolation=cv2.INTER_LINEAR)
        score = float(cv2.matchTemplate(crop, a, cv2.TM_CCOEFF_NORMED)[0, 0])
        if score > best[0]:
            best = (score, z)
    if best[0] > .75 and best[0] - plain > .15:
        return best[1], round(best[0], 3), round(best[0] - plain, 3)
    return None


GRID = np.stack(np.meshgrid(np.arange(W) - (W - 1) / 2, np.arange(H) - (H - 1) / 2), axis=-1).astype(np.float32)
BORDER = np.zeros((H, W), bool)
BORDER[:H // 6], BORDER[-H // 6:], BORDER[:, :W // 8], BORDER[:, -W // 8:] = True, True, True, True


def scale_fit(flow, ignore=None, tol=.6):
    """Fits flow = s * (position from centre) + shift. Returns (s, share of vectors that fit, share at the border)."""
    keep = np.ones((H, W), bool) if ignore is None else ~ignore
    xy, uv = GRID[keep], flow[keep]
    a = np.zeros((xy.shape[0] * 2, 3), np.float32)
    a[0::2, 0], a[0::2, 1] = xy[:, 0], 1
    a[1::2, 0], a[1::2, 2] = xy[:, 1], 1
    b = uv.reshape(-1)
    fit = np.ones(xy.shape[0], bool)
    for _ in range(3):
        rows = np.repeat(fit, 2)
        if rows.sum() < 30:
            return 0.0, 0.0, 0.0
        p, *_ = np.linalg.lstsq(a[rows], b[rows], rcond=None)
        resid = np.abs(a @ p - b).reshape(-1, 2).max(axis=1)
        fit = resid < tol
    border = BORDER[keep]
    return float(p[0]), float(fit.mean()), float(fit[border].mean()) if border.any() else 0.0


def flow_between(a, b):
    return cv2.calcOpticalFlowFarneback(a, b, None, .5, 3, 13, 3, 5, 1.1, 0)


# ---- helpers on series
def rolling_median(x, half):
    """Median of x over +-half samples, computed per block of `half` samples and spread back (fast enough for hours)."""
    if x.size == 0:
        return x
    starts = np.arange(0, x.size, max(half, 1))
    meds = np.array([np.median(x[max(s - half, 0):s + 2 * half]) for s in starts])
    return np.interp(np.arange(x.size), starts, meds)


def runs(mask, least):
    """[(start index, end index)] of True runs at least `least` long."""
    out, start = [], None
    for i, on in enumerate(np.append(mask, False)):
        if on and start is None:
            start = i
        elif not on and start is not None:
            if i - start >= least:
                out.append((start, i))
            start = None
    return out


def find_cuts(diff, cam, fps, has_cam):
    """[(frame index, kind)] where kind is jump cut, game cut or cut."""
    base = rolling_median(diff, int(fps * 3))
    cam_base = rolling_median(cam, int(fps * 3)) if has_cam else None
    out = []
    for i in range(1, diff.size - 1):
        if diff[i] > max(CUT_MIN, base[i] * 4) and diff[i] >= diff[i - 1] and diff[i] >= diff[i + 1]:
            if not has_cam:
                out.append((i, "cut"))
            else:
                out.append((i, "jump cut" if cam[i] > max(10, cam_base[i] * 5) else "game cut"))
    return out


def find_freezes(tile, present, fps, loud_at):
    """[(start s, end s, kind, confidence)]: every part of the picture held for 0.5 s or more while sound carries on.

    tile: per frame, the largest change in any 10x10 area. present: per frame, whether the webcam shows (None: no
    webcam in this video). A live webcam never holds perfectly still, so a hold with the webcam showing is the editor's
    freeze frame; a hold with no webcam showing may be a still game screen (a menu) and is only a "still screen"."""
    out = []
    for a, b in runs(tile < TILE_STILL, int(fps * .5)):
        if loud_at(a / fps, b / fps) <= -45:
            continue                                    # silent as well: more likely a pause screen
        cam_shows = present is not None and float(np.mean(present[a:b])) > .6
        out.append((round(a / fps, 2), round(b / fps, 2), "freeze" if cam_shows else "still screen",
                    .8 if cam_shows else .3))
    return out


def find_slowmo(diff, fps, freezes):
    """[(start s, end s)] where far more frames repeat than in the rest of the video, with motion in between.
    Fades also repeat frames, so these are only candidates for checking by eye."""
    per = max(int(fps), 1)
    n = diff.size // per
    if n < 10:
        return []
    blocks = diff[:n * per].reshape(n, per)
    dup = (blocks < STILL).mean(axis=1)
    moving = np.array([float(row[row >= STILL].mean()) if (row >= STILL).any() else 0.0 for row in blocks])
    usual = float(np.median(dup))
    hits = (dup > max(.4, usual * 3)) & (dup < .95) & (moving > 1.0)
    held = [(f[0], f[1]) for f in freezes]
    return [(float(a), float(b)) for a, b in runs(hits, 1)
            if not any(fa < b and a < fb for fa, fb in held)]


def find_ramps(samples):
    """samples: [(time, s, fit, border fit, webcam still)] every flow step. Zoom ramps as
    [(start s, end s, total zoom, mean fit)]: three or more steps scaling the same way, fitting one even scale."""
    good = [(t, s, f) for t, s, f, bf, still in samples if abs(s) >= RAMP_STEP and f > .7 and bf > .6 and still]
    out, cur = [], []
    step = 1.0 / FLOW_HZ
    for t, s, f in good:
        if cur and (t - cur[-1][0] > step * 1.6 or np.sign(s) != np.sign(cur[-1][1])):
            if len(cur) >= 3:
                out.append(cur)
            cur = []
        cur.append((t, s, f))
    if len(cur) >= 3:
        out.append(cur)
    return [(round(c[0][0] - step, 2), round(c[-1][0], 2), round(float(np.prod([1 + s for _, s, _ in c])), 3),
             round(float(np.mean([f for _, _, f in c])), 3)) for c in out]


def pause_stats(speech, minutes, longest=15.0):
    """The gaps left between phrases: speech [(start, end)] in seconds. Gaps over `longest` are stretches without
    talk, not pauses, and are counted apart."""
    gaps = [b[0] - a[1] for a, b in zip(speech, speech[1:]) if 0 < b[0] - a[1] <= longest]
    if not gaps:
        return {"pauses": 0}
    g = np.array(gaps)
    return {"pauses": int(g.size), "median_s": round(float(np.median(g)), 2),
            "p75_s": round(float(np.percentile(g, 75)), 2), "p95_s": round(float(np.percentile(g, 95)), 2),
            "over_2s_per_min": round(float((g > 2).sum() / max(minutes, 1e-6)), 2),
            "speech_share": round(sum(b - a for a, b in speech) / max(minutes * 60, 1e-6), 3),
            "no_talk_over_15s_per_min": round(sum(1 for a, b in zip(speech, speech[1:]) if b[0] - a[1] > longest)
                                              / max(minutes, 1e-6), 2)}


def fingerprint(frame):
    small = cv2.resize(frame, (8, 8), interpolation=cv2.INTER_AREA).astype(np.float32)
    return (small > small.mean()).reshape(-1), float(frame.std())


def find_hook(prints, opening=60, after=120, bits=4):
    """[(opening second, later second)]: seconds of the opening whose picture appears again after `after` s."""
    out = []
    for t in range(min(opening, len(prints))):
        bits_a, std_a = prints[t]
        if std_a < 20:
            continue
        for u in range(after, len(prints)):
            if int((bits_a != prints[u][0]).sum()) <= bits and abs(prints[u][1] - std_a) < 8:
                out.append((t, u))
                break
    return out


def stings(audio):
    """The v2 loud-jump count: 100 ms levels 12 dB over the 20 s median, rising from under +6 dB."""
    n = audio.size // (RATE // 10)
    if n < 2:
        return []
    sec = audio[:n * (RATE // 10)].reshape(n, -1)
    level = 20 * np.log10(np.sqrt((sec ** 2).mean(axis=1)) + 1e-6)
    usual = rolling_median(level, 100)
    return [round(i / 10, 1) for i in range(1, n) if level[i] > usual[i] + 12 and level[i - 1] < usual[i - 1] + 6]


# ---- audio models
def speech_of(audio):
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    options = VadOptions(min_silence_duration_ms=250, speech_pad_ms=100)
    out, piece = [], 600 * RATE
    for a in range(0, audio.size, piece):
        for s in get_speech_timestamps(audio[a:a + piece], options):
            out.append(((a + s["start"]) / RATE, (a + s["end"]) / RATE))
    merged = []
    for s in out:
        if merged and s[0] - merged[-1][1] < .05:
            merged[-1] = (merged[-1][0], s[1])
        else:
            merged.append(s)
    return merged


def music_of(audio):
    """Per second, the strongest YAMNet "Music" score."""
    import onnxruntime
    from clipstudio.sound import CHUNK, HOP, model_path
    session = onnxruntime.InferenceSession(model_path(), providers=["CPUExecutionProvider"])
    lane = np.zeros(int(audio.size / RATE) + 2, np.float32)
    for a in range(0, audio.size, CHUNK * RATE):
        piece = audio[a:a + CHUNK * RATE]
        if piece.size < RATE // 2:
            break
        rows = session.run(["output_0"], {"waveform": piece})[0]
        secs = (a / RATE + np.arange(rows.shape[0]) * HOP + HOP).astype(np.int64)
        keep = secs < lane.size
        np.maximum.at(lane, secs[keep], rows[keep][:, MUSIC_CLASS])
    return lane


# ---- the whole measurement
def measure(path, meta=None, say=print):
    info = probe(path)
    fps = float(info.get("fps") or 30)
    duration = float(info["duration"])
    minutes = duration / 60
    say("webcam")
    sampled = [f for f in gray_frames(path, fps=.5)]
    cam_box = find_webcam(sampled)
    has_cam = cam_box is not None
    cam_mask = np.zeros((H, W), bool)
    template = None
    if has_cam:
        y0, y1, x0, x1 = cam_box
        cam_mask[y0:y1, x0:x1] = True
        template = np.median(np.array([f[cam_mask] for f in sampled], np.float32), axis=0)
        template = (template - template.mean()) / (template.std() + 1e-6)
    k = max(int(round(fps / FLOW_HZ)), 1)
    diffs, cams, tiles, present, prints, snaps, samples = [], [], [], [], [], [], []
    history = []
    say("picture")
    for i, frame in enumerate(gray_frames(path)):
        f = frame.astype(np.float32)
        if has_cam:
            block = f[cam_mask]
            present.append(float(np.mean((block - block.mean()) / (block.std() + 1e-6) * template)) > .5)
        if history:
            prev = history[-1]
            change = np.abs(f - prev)
            d = float(change.mean())
            diffs.append(d)
            tiles.append(float(change.reshape(H // 10, 10, W // 10, 10).mean(axis=(1, 3)).max()))
            cams.append(float(np.abs(f[cam_mask] - prev[cam_mask]).mean()) if has_cam else 0.0)
            if d > 12:
                z = snap_zoom(history[-1].astype(np.uint8), frame) or snap_zoom(frame, history[-1].astype(np.uint8))
                if z:
                    snaps.append((i, z))
        else:
            diffs.append(0.0)
            tiles.append(99.0)
            cams.append(0.0)
        if i % k == 0 and len(history) >= k:
            back = history[-k]
            if float(np.abs(f - back).mean()) < CUT_MIN:
                s, fit, border = scale_fit(flow_between(back.astype(np.uint8), frame), cam_mask if has_cam else None)
                still = not has_cam or float(np.abs(f[cam_mask] - back[cam_mask]).mean()) < 4
                samples.append((i / fps, s, fit, border, still))
        if i % max(int(round(fps)), 1) == 0:
            prints.append(fingerprint(frame))
        history.append(f)
        if len(history) > k:
            history.pop(0)
    diff, cam = np.array(diffs, np.float32), np.array(cams, np.float32)
    say("sound")
    audio = mono_audio(path)

    def loud_at(a, b):
        part = audio[int(a * RATE):int(b * RATE)]
        return 20 * np.log10(float(np.sqrt((part ** 2).mean())) + 1e-9) if part.size else -120.0
    cuts = find_cuts(diff, cam, fps, has_cam)
    cut_at = {i for i, _ in cuts}
    events = [{"t": round(i / fps, 2), "kind": kind} for i, kind in cuts]
    events += [{"t": round(i / fps, 2), "kind": "snap zoom", "zoom": z[0], "score": z[1], "margin": z[2]}
               for i, z in snaps if any(abs(i - c) <= 1 for c in cut_at)]
    ramps = find_ramps(samples)
    events += [{"t": a, "end": b, "kind": "zoom ramp", "zoom": z, "fit": f} for a, b, z, f in ramps]
    freezes = find_freezes(np.array(tiles, np.float32), np.array(present, bool) if has_cam else None, fps, loud_at)
    events += [{"t": a, "end": b, "kind": kind, "confidence": c} for a, b, kind, c in freezes]
    events += [{"t": a, "end": b, "kind": "slow motion candidate"} for a, b in find_slowmo(diff, fps, freezes)]
    loud = stings(audio)
    events += [{"t": t, "kind": "loud jump"} for t in loud]
    say("speech")
    speech = speech_of(audio)
    say("music")
    try:
        music = music_of(audio)
        speaking = np.zeros(music.size, bool)
        for a, b in speech:
            speaking[int(a):int(b) + 1] = True
        on = music > .3
        music_summary = {"music_share": round(float(on.mean()), 3),
                         "music_share_while_talking": round(float(on[speaking].mean()), 3) if speaking.any() else None,
                         "music_share_not_talking": round(float(on[~speaking].mean()), 3) if (~speaking).any() else None}
    except Exception as e:      # recorded, not guessed
        music, music_summary = None, {"error": str(e)[:200]}
    hook = find_hook(prints)
    editor_cuts = [e["t"] for e in events if e["kind"] in ("jump cut", "cut")]
    shots = np.diff([0.0] + editor_cuts + [duration])
    count = lambda kind: sum(1 for e in events if e["kind"] == kind)       # noqa: E731
    summary = {
        "minutes": round(minutes, 1), "fps": fps, "webcam": bool(has_cam),
        "per_minute": {kind: round(count(kind) / max(minutes, 1e-6), 2) for kind in
                       ("jump cut", "game cut", "cut", "snap zoom", "zoom ramp", "freeze", "still screen",
                        "slow motion candidate", "loud jump")},
        "shot_median_s": round(float(np.median(shots)), 1),
        "shot_p25_p75_s": [round(float(np.percentile(shots, 25)), 1), round(float(np.percentile(shots, 75)), 1)],
        "pauses": pause_stats(speech, minutes), **music_summary,
        "hook_seconds_reused": len(hook), "hook_matches": hook[:20]}
    return {"tool": VERSION, "measured": time.strftime("%Y-%m-%d %H:%M"), "file": os.path.basename(path),
            "video": meta or {}, "summary": summary, "events": sorted(events, key=lambda e: e["t"]),
            "webcam_box_160x90": list(cam_box) if has_cam else None}


def contact_sheet(path, times, out, offsets=(-0.4, 0.15, 0.8), width=240):
    """One row per time: frames just before, just after and a little after. For judging events by eye."""
    import tempfile
    height = width * 9 // 16
    with tempfile.TemporaryDirectory() as tmp:
        files = []
        for i, t in enumerate(times):
            for j, o in enumerate(offsets):
                f = os.path.join(tmp, "%d_%d.png" % (i, j))
                subprocess.run([tool("ffmpeg"), "-v", "error", "-y", "-ss", "%.2f" % max(t + o, 0), "-i", path,
                                "-frames:v", "1", "-vf", "scale=%d:%d" % (width, height), f])
                if not os.path.exists(f):
                    subprocess.run([tool("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i",
                                    "color=c=black:s=%dx%d" % (width, height), "-frames:v", "1", f])
                files.append(f)
        args = []
        for f in files:
            args += ["-i", f]
        cols = len(offsets)
        layout = "|".join("%d_%d" % ((n % cols) * width, (n // cols) * height) for n in range(len(files)))
        subprocess.run([tool("ffmpeg"), "-v", "error", "-y", *args, "-filter_complex",
                        "xstack=inputs=%d:layout=%s" % (len(files), layout), out], check=True)
    return out


def save(result, out):
    with open(out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False)
