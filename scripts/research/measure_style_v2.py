"""How an edited gaming video is cut, telling the editor's jump cuts from the game's own camera cuts.

The webcam sits in one corner for the whole video and moves smoothly, so when the editor skips time the webcam jumps;
when only the game's camera cuts, the webcam does not. Also counts snap zooms and where they point (the webcam corner
or the game), and how loud the audio jumps (sound effects and music stings).
usage: measure_style_v2.py <video> <name> [out folder]

The exact method behind docs/research/measurements/*_style2.json (run 2026-11-23); only the paths were made portable.
Its known limits are listed in docs/research/creator-editing-research.md: kept as the record of how those numbers
were made, not as the method for new measurements."""
import json
import os
import subprocess
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from clipstudio.paths import tool  # noqa: E402

src, name = sys.argv[1], sys.argv[2]
OUT = sys.argv[3] if len(sys.argv) > 3 else "."
W, H, FPS = 320, 180, 10
raw = subprocess.run([tool("ffmpeg"), "-v", "error", "-i", src, "-an", "-vf",
                      "fps=%d,scale=%d:%d,format=gray" % (FPS, W, H), "-f", "rawvideo", "-"], capture_output=True).stdout
n = len(raw) // (W * H)
frames = np.frombuffer(raw[:n * W * H], np.uint8).reshape(n, H, W)
minutes = n / FPS / 60

# the webcam: of small blocks along the screen's edges, the steadiest one that still has detail (a face, a room)
step = frames[::10].astype(np.float32)
blocks = {}
for by in range(0, H, 30):
    for bx in range(0, W, 32):
        if 0 < by < H - 30 and 0 < bx < W - 32:
            continue                                    # the middle of the screen is the game
        part = step[:, by:by + 30, bx:bx + 32]
        if float(part.std(axis=(1, 2)).mean()) > 12:
            blocks[(by, bx)] = float(np.median(np.abs(np.diff(part, axis=0)).mean(axis=(1, 2))))
(by0, bx0) = min(blocks, key=blocks.get)
cr, cc = slice(by0, by0 + 30), slice(bx0, bx0 + 32)
has_cam = blocks[(by0, bx0)] < .5 * np.median(list(blocks.values()))
cam = "%s %s" % ("top" if by0 < H / 2 else "bottom", "left" if bx0 < W / 2 else "right")

small = frames[:, ::4, ::4].astype(np.float32)
diff = np.abs(np.diff(small, axis=0)).mean(axis=(1, 2))
cam_diff = np.abs(np.diff(frames[:, cr, cc].astype(np.float32), axis=0)).mean(axis=(1, 2))
base = np.array([np.median(diff[max(i - 30, 0):i + 30]) for i in range(len(diff))])
cam_base = np.array([np.median(cam_diff[max(i - 30, 0):i + 30]) for i in range(len(cam_diff))])
peaks = [i for i in range(1, len(diff) - 1) if diff[i] > max(18, base[i] * 4) and diff[i] >= diff[i - 1]
         and diff[i] >= diff[i + 1]]


def punch(before, after):
    best = (0.0, None)
    for z in (1.15, 1.25, 1.35, 1.5, 1.7, 2.0, 2.5):
        w, h = int(W / z), int(H / z)
        part = cv2.resize(after, (w, h), interpolation=cv2.INTER_AREA)
        _, score, _, loc = cv2.minMaxLoc(cv2.matchTemplate(before, part, cv2.TM_CCOEFF_NORMED))
        if score > best[0]:
            best = (score, (z, (loc[0] + w / 2) / W, (loc[1] + h / 2) / H))
    return best[1] if best[0] > .75 else None


events = []
for i in peaks:
    b, a = frames[i], frames[min(i + 1, n - 1)]
    zin, zout = punch(b, a), punch(a, b)
    if zin or zout:
        z, x, y = zin or zout
        near_cam = has_cam and abs(x - (cc.start + cc.stop) / 2 / W) < .2 and abs(y - (cr.start + cr.stop) / 2 / H) < .25
        events.append({"t": round(i / FPS, 1), "kind": "zoom in" if zin else "zoom out", "zoom": z,
                       "on": "webcam" if near_cam else "game"})
    else:
        jump = has_cam and cam_diff[i] > max(10, cam_base[i] * 5)
        events.append({"t": round(i / FPS, 1), "kind": "jump cut" if jump else ("game cut" if has_cam else "cut")})

cuts = [e["t"] for e in events if e["kind"] in ("jump cut", "cut")]
shots = np.diff([0] + cuts + [n / FPS]) if cuts else np.array([n / FPS])
counts = {k: sum(e["kind"] == k for e in events) for k in ("jump cut", "game cut", "cut", "zoom in", "zoom out")}
zoom_on = {k: sum(e.get("on") == k for e in events) for k in ("webcam", "game")}
# loud jumps: sound effects, stings and meme sounds stand out over the stream audio
pcm = subprocess.run([tool("ffmpeg"), "-v", "error", "-i", src, "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                     capture_output=True).stdout
audio = np.frombuffer(pcm[:len(pcm) // 2 * 2], "<i2").astype(np.float32) / 32768
sec = audio[:len(audio) // 800 * 800].reshape(-1, 800)
level = 20 * np.log10(np.sqrt((sec ** 2).mean(axis=1)) + 1e-6)          # 10 per second
usual = np.array([np.median(level[max(i - 100, 0):i + 100]) for i in range(0, len(level), 20)]).repeat(20)[:len(level)]
stings = int(sum(1 for i in range(1, len(level)) if level[i] > usual[i] + 12 and level[i - 1] < usual[i - 1] + 6))
summary = {"name": name, "minutes": round(minutes, 1), "webcam": cam if has_cam else "none",
           "per_minute": {k: round(v / minutes, 2) for k, v in counts.items()}, "zoom_on": zoom_on,
           "zooms": sorted(set(round(e["zoom"], 2) for e in events if "zoom" in e)),
           "shot_median_s": round(float(np.median(shots)), 1),
           "shot_p25_p75_s": [round(float(np.percentile(shots, 25)), 1), round(float(np.percentile(shots, 75)), 1)],
           "loud_stings_per_minute": round(stings / minutes, 2)}
print(json.dumps(summary))
json.dump({"summary": summary, "events": events}, open(os.path.join(OUT, "%s_style2.json" % name), "w"))
