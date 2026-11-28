"""What is actually on screen, read from frames by a vision model.

Pixel motion cannot tell a locked-camera conversation from a player standing still. This asks Gemini, when a key
is set, to look at low-resolution frames from each stretch and say what it sees. It never fills in a description
the model did not return. With no key, or when the model does not answer, the stretch is marked incomplete.
"""
import base64
import json
import re
import subprocess

import numpy as np

from ..media import HIDE, input_args
from ..paths import tool

ROLES = ("conversation", "cinematic", "dialogue", "combat", "boss", "exploration", "discovery",
         "suspense", "decision", "funny", "repetitive", "idle", "menu", "uncertain")
KEEP_ROLES = {"conversation", "cinematic", "dialogue", "combat", "boss", "exploration", "discovery",
              "suspense", "decision", "funny"}
CUT_ROLES = {"idle", "menu"}
SHORT_ROLES = {"repetitive"}
WINDOW = 90.0          # seconds sent together, so the model sees a scene and not one frame
HOP = 60.0             # the next window starts this soon: 30 seconds are in both windows
EVERY = 15.0           # a frame at least this often
EXTRA = 4              # extra frames where the picture jumps (a cut or a new shot)


def gap(start, end, error=""):
    """A stretch nobody looked at. No description, no score, no made-up confidence."""
    return {"kind": "watch", "start": round(float(start), 2), "end": round(float(end), 2),
            "confidence": 0.0, "source": "vision",
            "data": {"status": "incomplete", "role": "", "visual": "", "gameplay": "", "story": "",
                     "summary": "", "measured": False, "error": error}}


def pick_times(start, end, motion, step=EVERY):
    """Frame times: a regular grid, plus the biggest picture jumps, so a cut is not skipped."""
    start, end = float(start), float(end)
    if end <= start:
        return []
    grid = list(np.arange(start, end, step))
    if not grid or grid[-1] < end - 1:
        grid.append(max(end - 0.5, start))
    motion = np.asarray(motion if motion is not None else [], dtype=np.float64)
    if motion.size >= 3:
        usual = float(np.median(motion))
        jumps = [start + i for i in range(motion.size) if motion[i] > max(usual * 3, usual + 8)]
        jumps = sorted(jumps, key=lambda t: -float(motion[int(round(t - start))]))[:EXTRA]
        for t in jumps:
            if all(abs(t - g) > 2 for g in grid):
                grid.append(t)
    return sorted(t for t in grid if start <= t < end)[:12]


def _json(text):
    text = (text or "").strip()
    try:
        return json.loads(text)
    except ValueError:
        found = re.search(r"\{.*\}", text, re.DOTALL)
        if not found:
            raise
        return json.loads(found.group(0))


def _score(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number > 1:
        number = number / 100.0
    return round(min(max(number, 0.0), 1.0), 3)


def observation(start, end, parsed):
    """One model answer. A missing role or an unreadable answer stays uncertain, with no invented sentence."""
    if not isinstance(parsed, dict):
        return gap(start, end, "the model did not return a description")
    role = str(parsed.get("role") or "").strip().lower()
    if role not in ROLES:
        role = "uncertain"
    visual = str(parsed.get("visual") or "").strip()
    confidence = _score(parsed.get("confidence"))
    status = "complete" if visual and role != "uncertain" and confidence is not None else "uncertain"
    if status != "complete":
        visual = visual if role == "uncertain" else ""
    return {"kind": "watch", "start": round(float(start), 2), "end": round(float(end), 2),
            "confidence": 0.0 if confidence is None else confidence, "source": "vision",
            "data": {"status": status, "role": role if status != "incomplete" else "",
                     "visual": visual, "gameplay": str(parsed.get("gameplay") or "").strip(),
                     "story": str(parsed.get("story") or "").strip(),
                     "audio_note": str(parsed.get("audio_note") or "").strip(),
                     "summary": str(parsed.get("summary") or "").strip()[:400],
                     "visual_score": _score(parsed.get("visual_score")),
                     "gameplay_score": _score(parsed.get("gameplay_score")),
                     "story_score": _score(parsed.get("story_score")),
                     "entertainment_score": _score(parsed.get("entertainment_score")),
                     "measured": confidence is not None and status == "complete"}}


def prompt(game, prior, start, end, times):
    previous = prior.strip() or "nothing yet: this is the start of the recording"
    return (
        "You are watching one stretch of a long gameplay recording. The frames are in time order. "
        "Their times, in seconds from the start of the whole video, are: %s.\n"
        "The stretch is %.1f to %.1f seconds. Game: %s.\n"
        "What the previous stretch was: %s\n\n"
        "Say only what you can see. A quiet frame can be a conversation, a cinematic, a boss, exploring, "
        "or a player waiting. Do not call it empty just because nobody is shouting. "
        "If you cannot tell what is happening, use role \"uncertain\" and leave the sentences short. "
        "Do not invent a plot.\n"
        "role must be one of: %s.\n"
        "Return one JSON object with keys role, visual, gameplay, story, audio_note, summary, "
        "visual_score, gameplay_score, story_score, entertainment_score, confidence. "
        "Scores and confidence are from 0 to 1, and only as sure as you are. summary is one sentence "
        "the next stretch needs in order to follow the story."
        % (", ".join("%.0f" % t for t in times), start, end, game or "unknown", previous, ", ".join(ROLES))
    )


def jpeg(path, t, width=320):
    cmd = [tool("ffmpeg"), "-v", "error", "-ss", "%.3f" % t, *input_args(path), "-frames:v", "1",
           "-vf", "scale=%d:-2" % width, "-f", "image2", "-vcodec", "mjpeg", "-"]
    out = subprocess.run(cmd, capture_output=True, creationflags=HIDE)
    if out.returncode or not out.stdout:
        raise RuntimeError(out.stderr.decode("utf-8", "replace").strip()[-180:] or "could not read a frame")
    return out.stdout


def motion_at(path, start, length):
    """One motion number per second, so a cut can be sampled. Failure returns nothing and the grid is used."""
    w, h = 64, 36
    cmd = [tool("ffmpeg"), "-v", "error", "-ss", "%.3f" % start, "-t", "%.3f" % length, *input_args(path),
           "-an", "-vf", "fps=1,scale=%d:%d" % (w, h), "-pix_fmt", "gray", "-f", "rawvideo", "-"]
    try:
        out = subprocess.run(cmd, capture_output=True, creationflags=HIDE)
    except OSError:
        return []
    n = len(out.stdout) // (w * h)
    if out.returncode or n < 2:
        return []
    gray = np.frombuffer(out.stdout[:n * w * h], np.uint8).reshape(n, h, w).astype(np.float32)
    change = np.r_[0.0, np.abs(np.diff(gray, axis=0)).mean(axis=(1, 2))]
    return [float(x) for x in change[:max(int(np.ceil(length)), 1)]]


def ask_gemini(key, images, text):
    """The model's raw text. Raises when Gemini does not answer."""
    from .. import aicaption
    parts = [{"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(img).decode("ascii")}}
             for img in images]
    parts.append({"text": text})
    body = {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1}}
    last = "no model answered"
    for model in aicaption.models(key):
        try:
            data = aicaption._call("%s/models/%s:generateContent" % (aicaption.API, model), key, body, timeout=90)
            return "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        except Exception as e:
            last = str(e)[:200]
    raise RuntimeError(last)


def windows(start, end):
    start, end = float(start), float(end)
    if end - start <= WINDOW:
        return [(start, end)]
    out, t = [], start
    while t < end - 1:
        w1 = min(t + WINDOW, end)
        out.append((t, w1))
        if w1 >= end:
            break
        t += HOP
    return out


def read_chunk(path, start, end, key="", game="", prior="", ask=None, frames_for=None, motion_for=None):
    """Watch events for start..end. ask(key, images, prompt) -> text. No key: one incomplete event, no frames sent."""
    if not key:
        return [gap(start, end, "no Gemini key in Settings")]
    ask = ask or ask_gemini
    frames_for = frames_for or jpeg
    motion_for = motion_for or (lambda p, a, b: motion_at(p, a, b - a))
    found, carry = [], prior or ""
    for a, b in windows(start, end):
        try:
            times = pick_times(a, b, motion_for(path, a, b - a))
            images = [frames_for(path, t) for t in times]
        except (OSError, RuntimeError) as e:
            found.append(gap(a, b, str(e)[:180]))
            continue
        if not images:
            found.append(gap(a, b, "no frames could be read"))
            continue
        try:
            text = ask(key, images, prompt(game, carry, a, b, times))
            parsed = _json(text)
        except (OSError, RuntimeError, ValueError, TypeError) as e:
            found.append(gap(a, b, str(e)[:180]))
            continue
        item = observation(a, b, parsed)
        if item["data"].get("summary"):
            carry = item["data"]["summary"]
        found.append(item)
    return found
