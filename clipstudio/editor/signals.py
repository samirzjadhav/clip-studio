"""One time-stamped event track for a whole recording, from everything Clip Studio can hear, see and read.

Each analyzer turns one kind of evidence into events {"id", "kind", "start", "end", "confidence", "source", "data"}:

    speech    talking and the silences between it (Silero voice detection)
    team      teammates talking, when OBS recorded voice chat on its own audio track
    sound     laughter, shouts, cheering, gunfire, explosions (YAMNet lanes saved by analysis)
    ambience  footsteps, creaks, doors, thumps, breathing, heartbeats, growls, scary music, whooshes and other
              sound effects (YAMNet classes picked by name from the official class map, editor/yamnet.py). In a
              stream's mixed audio these fire rarely and are not checked by ear yet; their confidence is YAMNet's
              own score
    loud      sudden loud moments (loudness only: weak evidence on its own, and marked so)
    screen    death screens and boss health bars (screen.py's 2-a-second reads)
    game      kills, deaths, assists and clutches found by analysis (HUD reads, taught kill notices)
    chat      bursts of chat
    picture   what is happening on screen, from the reader copy with the webcam left out: still screens (menus,
              maps, loading, black), webcam movement, and from the picture's motion and how new it looks
              (compared with the 4 to 20 seconds before): action (fast movement or combat), new views (moving
              somewhere new, a new scene), idle (almost nothing changes) and sudden visual changes. Per-second motion
              and newness are kept as lanes for scoring
    scenes    hard scene changes, from FFmpeg's scdet on the reader copy

The recording is worked through in 10-minute chunks. Every analyzer's result for every chunk is saved under a key
made of the recording's size and date and the analyzer's version, so a cancelled run carries on from the first
chunk not done, and a new analyzer version recomputes only that analyzer. Events cut by a chunk edge are joined back.
Confidence is what the detector says where it has a score, otherwise a fixed value per kind, stated in DEFAULTS; the
checks by eye are in docs/ai-editor/evaluations.md.
"""
import json
import os
import re
import subprocess

import numpy as np

from ..paths import data_dir

CHUNK = 600
JOIN_GAP = .6           # same-kind events this close across a chunk edge are one event
RUNS = ("speech", "teammate talk", "silence", "action", "new views", "idle", "footsteps", "scary music", "breathing", "heartbeat", "growl", "still screen", "boss bar", "chat burst", "webcam movement", "laugh", "shout",
        "cheer", "gunfire", "explosion")
DEFAULTS = {"speech": .9, "silence": .9, "loud jump": .3, "death screen": .9, "boss bar": .7, "chat burst": .5,
            "still screen": .6, "webcam movement": .4, "game": .9}
SOUNDS = (("laugh", "laugh", .2), ("shout", "shout", .2), ("cheer", "cheer", .3), ("gun", "gunfire", .3),
          ("boom", "explosion", .3))
SILENCE_MIN = 2.0       # seconds without talk before it counts as a silence
STILL_MIN = 3.0         # seconds the game picture must hold for a still screen
STILL_MOTION = 1.0      # mean grey change (0-255) between samples below which the game picture is still
DARK = 25
# What happens on screen (version 2 of the picture reader). Calibrated on a Phantom Blade Zero stream, where the
# game picture's motion had a median of 17 and an 80th percentile of 30, and newness a median of 20: checked by eye,
# 8 of 8 sampled "idle" stretches were idle, 8 of 8 "action" were running or fighting, and 8 of 8 "new views" showed
# something new (4 exploring, 2 fights or cutscene shots, 2 the intro and outro cards). Recheck on other games.
ACTION = 30.0           # smoothed motion over this: fast movement or combat
NEW_VIEW = 22.0         # smoothed newness over this, with some motion: moving somewhere new, a new scene
IDLE_MOTION, IDLE_NEW, IDLE_MIN = 3.0, 8.0, 8.0     # nearly nothing changes, nothing new, for this long
SURPRISE = 35.0         # newness of one second over this, with a jump in motion: a sudden visual change
LOOK_BACK = (4.0, 20.0)
NOTES = {"speech": "Finding the talking", "sound": "Laughs, shouts and game sounds", "loud": "Sudden loud moments",
         "team": "Teammates on the voice chat track", "ambience": "Footsteps, creaks and scary music", "screen": "Death screens and boss bars", "game": "Kills and deaths", "chat": "Chat bursts",
         "picture": "Still screens and webcam movement", "scenes": "Scene changes",
         "watch": "Watching what is on screen"}


def folder(sid):
    return os.path.join(data_dir(), "editor", str(sid), "events")


def track_path(sid):
    return os.path.join(data_dir(), "editor", str(sid), "events.json")


def source_key(path):
    try:
        st = os.stat(path)
        return "%d-%d" % (st.st_size, int(st.st_mtime))
    except OSError:
        return ""


def event(kind, start, end, confidence, source, **data):
    return {"kind": kind, "start": round(float(start), 2), "end": round(float(max(end, start)), 2),
            "confidence": round(float(confidence), 3), "source": source, "data": data}


def runs(on, times, least=0.0, step=1.0):
    """[(start, end)] where on is True for at least `least` seconds; end is the last sample plus one step."""
    out, start = [], None
    for i, v in enumerate(list(on) + [False]):
        if v and start is None:
            start = i
        elif not v and start is not None:
            a, b = float(times[start]), float(times[i - 1]) + step
            if b - a >= least:
                out.append((a, b))
            start = None
    return out


# ---- analyzers
class Analyzer:
    name, version = "", 1

    def prepare(self, ctx):
        """Loads what every chunk shares, once, and only if some chunk is not cached."""

    def inputs(self, ctx):
        """What else this analyzer's results depend on, beyond the recording, so a change makes them stale."""
        return ""

    def run(self, ctx, a, b):
        return []


class Speech(Analyzer):
    name, version = "speech", 1

    def inputs(self, ctx):
        return "whole" if ctx.get("speech") is not None else "chunks"

    def prepare(self, ctx):
        self.whole = ctx.get("speech")          # the long video's saved voice detection, when it exists

    def regions(self, ctx, a, b):
        if self.whole is not None:
            return [(max(s, a), min(e, b)) for s, e in self.whole if e > a and s < b]
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        from ..media import RATE, audio_window
        audio = audio_window(ctx["source"], a, b - a, ctx.get("track", 0), voice=True)
        found = get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=300, speech_pad_ms=150))
        return [(a + s["start"] / RATE, a + s["end"] / RATE) for s in found]

    def run(self, ctx, a, b):
        talk = self.regions(ctx, a, b)
        out = [event("speech", s, e, DEFAULTS["speech"], self.name, detector="silero") for s, e in talk]
        at = a
        for s, e in talk + [(b, b)]:
            if s - at >= SILENCE_MIN:
                out.append(event("silence", at, s, DEFAULTS["silence"], self.name))
            at = max(at, e)
        return out


class Team(Speech):
    """Talk on the second audio track. OBS can record Discord or game voice chat on its own track; then that
    track's talk is the teammates, told apart from the streamer without any voice recognition model."""
    name, version = "team", 1

    def inputs(self, ctx):
        return str(ctx.get("audio_tracks", 1))

    def prepare(self, ctx):
        self.whole = None

    def regions(self, ctx, a, b):
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        from ..media import RATE, audio_window
        audio = audio_window(ctx["source"], a, b - a, 1, voice=True)
        found = get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=300, speech_pad_ms=150))
        return [(a + s["start"] / RATE, a + s["end"] / RATE) for s in found]

    def run(self, ctx, a, b):
        if ctx.get("audio_tracks", 1) < 2:
            return []
        return [event("teammate talk", s, e, DEFAULTS["speech"], self.name, track=1)
                for s, e in self.regions(ctx, a, b)]


class Sound(Analyzer):
    name, version = "sound", 1

    def inputs(self, ctx):
        return ctx.get("signals_key", "")

    def run(self, ctx, a, b):
        lanes = ctx.get("lanes")
        if not lanes:
            return []
        out = []
        for lane_name, kind, level in SOUNDS:
            lane = np.asarray(lanes.get(lane_name, []), dtype=np.float64)
            lo, hi = int(a), min(int(np.ceil(b)), lane.size)
            if hi <= lo:
                continue
            part = lane[lo:hi]
            for s, e in runs(part > level, np.arange(lo, hi), least=1.0):
                peak = float(part[int(s) - lo:int(e) - lo].max())
                out.append(event(kind, s, e, peak, self.name, detector="yamnet", peak=round(peak, 3)))
        return out


class Ambience(Analyzer):
    name, version = "ambience", 1
    LEVEL = .2

    def prepare(self, ctx):
        import onnxruntime
        from ..sound import model_path
        from . import yamnet
        known = yamnet.names()                  # also checks the class map is the expected one
        self.kinds = {kind: cols for kind, cols in yamnet.AMBIENCE.items() if all(c in known for c in cols)}
        self.session = onnxruntime.InferenceSession(model_path(), providers=["CPUExecutionProvider"])

    def scores(self, audio, a, n):
        """{kind: per-second strongest score} for audio starting at second a."""
        from ..sound import CHUNK, HOP, RATE
        out = {kind: np.zeros(n, np.float32) for kind in self.kinds}
        for at in range(0, audio.size, CHUNK * RATE):
            piece = audio[at:at + CHUNK * RATE]
            if piece.size < RATE // 2:
                break
            rows = self.session.run(["output_0"], {"waveform": piece.astype(np.float32)})[0]
            secs = (at / RATE + np.arange(rows.shape[0]) * HOP + HOP).astype(np.int64)
            keep = secs < n
            for kind, cols in self.kinds.items():
                np.maximum.at(out[kind], secs[keep], rows[keep][:, list(cols)].max(axis=1))
        return out

    def run(self, ctx, a, b):
        from ..media import audio_window
        audio = audio_window(ctx["source"], a, b - a, ctx.get("track", 0))
        n = int(np.ceil(b - a)) + 1
        out = []
        for kind, lane in self.scores(audio, a, n).items():
            for s, e in runs(lane > self.LEVEL, np.arange(n), least=1.0):
                peak = float(lane[int(s):int(e)].max())
                out.append(event(kind, a + s, min(a + e, b), peak, self.name, detector="yamnet", peak=round(peak, 3),
                                 checked="not by ear"))
        return out


class Loud(Analyzer):
    name, version = "loud", 1

    def inputs(self, ctx):
        return ctx.get("signals_key", "")

    def run(self, ctx, a, b):
        loud = ctx.get("loud")
        if loud is None or not len(loud):
            return []
        from .. import tighten
        loud = np.asarray(loud, dtype=np.float64)
        out = []
        for s in range(int(a), min(int(np.ceil(b)), loud.size)):
            usual = float(np.median(loud[max(s - 60, 0):s + 60]))
            if loud[s] > usual + tighten.LOUD_JUMP and (s == 0 or loud[s - 1] <= usual + tighten.LOUD_JUMP):
                out.append(event("loud jump", s, s + 1, DEFAULTS["loud jump"], self.name,
                                 db_over=round(float(loud[s] - usual), 1)))
        return out


class Screen(Analyzer):
    name, version = "screen", 1

    def inputs(self, ctx):
        return ctx.get("signals_key", "")

    def run(self, ctx, a, b):
        screens = ctx.get("screens")
        if not screens or not len(screens.get("times", [])):
            return []
        from .. import screen
        out = [event("death screen", t, t + 2, DEFAULTS["death screen"], self.name)
               for t in screen.deaths(screens) if a <= t < b]
        bars = screen.runs(screen.smoothed(screens["top"]) > screen.BAR_ON, screens["times"], 10)
        out += [event("boss bar", max(s, a), min(e, b), DEFAULTS["boss bar"], self.name)
                for s, e in bars if e > a and s < b]
        return out


class Game(Analyzer):
    name, version = "game", 1

    def inputs(self, ctx):
        return digest(sorted((round(e["t"], 2), e["kind"]) for e in ctx.get("game_events", ())))

    def run(self, ctx, a, b):
        return [event(e["kind"], e["t"], e["t"] + 1, DEFAULTS["game"], self.name, label=e.get("label", ""))
                for e in ctx.get("game_events", ()) if a <= e["t"] < b]


class Chat(Analyzer):
    name, version = "chat", 1

    def inputs(self, ctx):
        return str(len(ctx.get("chat", ())))

    def prepare(self, ctx):
        from .. import detect
        times = [t for t, *_ in ctx.get("chat", ())]
        self.series = detect.chat_series(times, int(ctx["duration"]) + 1) if times else None
        self.z = detect.robust_z(self.series) if times else None

    def run(self, ctx, a, b):
        if self.series is None:
            return []
        lo, hi = int(a), min(int(np.ceil(b)), self.series.size)
        out = []
        for s, e in runs(self.z[lo:hi] > 3, np.arange(lo, hi), least=2.0):
            out.append(event("chat burst", s, e, DEFAULTS["chat burst"], self.name,
                             messages=int(self.series[int(s):int(e)].sum())))
        return out


def read_frames(path, start, length, view, size=(192, 108)):
    """[(time, rgb frame)] two a second, as screen.py reads them."""
    from .. import screen
    from ..media import HIDE, input_args
    from ..paths import tool
    w, h = size
    cmd = [tool("ffmpeg"), "-v", "info", "-nostats", "-ss", "%.3f" % start, "-t", "%.3f" % length,
           *input_args(path), "-an", "-vf", screen.sample_filter(view), "-fps_mode", "passthrough",
           "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    out = subprocess.run(cmd, capture_output=True, creationflags=HIDE)
    stamps = [float(m) for m in re.findall(rb"pts_time:([\d.]+)", out.stderr)]
    n = min(len(out.stdout) // (w * h * 3), len(stamps))
    frames = np.frombuffer(out.stdout[:n * w * h * 3], np.uint8).reshape(n, h, w, 3) if n else []
    return [(start + t, f) for t, f in zip(stamps[:n], frames)]


def smooth(x, width=5):
    if len(x) < width:
        return np.asarray(x, dtype=np.float64)
    return np.convolve(np.asarray(x, dtype=np.float64), np.ones(width) / width, "same")


def activity(times, gray, mask, first, last):
    """Per second from first to last: the game picture's motion and how new it looks (0-255 grey differences)."""
    motion = np.r_[0.0, np.abs(np.diff(gray, axis=0))[:, mask].mean(axis=1)]
    small = (gray[:, ::6, ::6] * mask[::6, ::6]).reshape(len(gray), -1)
    newness = np.zeros(len(gray))
    for i, t in enumerate(times):
        back = (times >= t - LOOK_BACK[1]) & (times <= t - LOOK_BACK[0])
        if back.any():
            newness[i] = float(np.min(np.abs(small[back] - small[i]).mean(axis=1)))
    n = int(np.ceil(last - first))
    m, v, c = np.zeros(n), np.zeros(n), np.zeros(n)
    for t, mo, ne in zip(times, motion, newness):
        s = int(t - first)
        if 0 <= s < n and t >= first:
            m[s] += mo
            v[s] += ne
            c[s] += 1
    have = c > 0
    m[have] /= c[have]
    v[have] /= c[have]
    return m, v


def activity_events(first, motion, newness, still=(), source="picture"):
    """Action, new views, idle and sudden visual changes from per-second motion and newness starting at first."""
    if not len(motion):
        return []
    secs = first + np.arange(len(motion))
    ms, ns = smooth(motion), smooth(newness)
    out = []
    for s, e in runs(ms > ACTION, secs, least=2.0):
        out.append(event("action", s, e, .7, source, looks="fast movement or combat",
                         motion=round(float(ms[int(s - first):int(e - first)].mean()), 1)))
    for s, e in runs((ns > NEW_VIEW) & (ms > 5) & (ms <= ACTION), secs, least=3.0):
        out.append(event("new views", s, e, .6, source, looks="moving somewhere new or a new scene"))
    stuck = np.zeros(len(motion), bool)
    for a, b in still:
        stuck[max(int(a - first), 0):max(int(np.ceil(b - first)), 0)] = True
    for s, e in runs((ms < IDLE_MOTION) & (ns < IDLE_NEW) & ~stuck, secs, least=IDLE_MIN):
        out.append(event("idle", s, e, .7, source, looks="almost nothing changes on screen"))
    for i in range(1, len(motion)):
        usual = float(np.median(motion[max(i - 10, 0):i]))
        if newness[i] > SURPRISE and motion[i] > max(2 * usual, 10):
            out.append(event("visual surprise", secs[i], secs[i] + 1, .4, source, looks="a sudden change on screen"))
    out.append(event("activity", first, first + len(motion), 1.0, source,
                     motion=[round(float(x), 1) for x in motion], newness=[round(float(x), 1) for x in newness]))
    return out


def picture_events(samples, mask, step=.5, source="picture", first=None):
    """What is on screen from [(time, rgb frame)]: still screens, webcam movement, and (with first, the time from
    which to report) action, new views, idle and sudden changes. mask is False over the webcam. Samples before first
    only give the look-back for newness."""
    if len(samples) < 3:
        return []
    first = samples[0][0] if first is None else first
    times = np.array([t for t, _ in samples])
    gray = np.array([f.astype(np.float32) @ np.array([.299, .587, .114], np.float32) for _, f in samples])
    game_motion = np.r_[np.inf, np.abs(np.diff(gray, axis=0))[:, mask].mean(axis=1)]
    lum = gray[:, mask].mean(axis=1)
    out = []
    shown = times >= first - 1e-6
    for s, e in runs((game_motion < STILL_MOTION) & shown, times, least=STILL_MIN, step=step):
        inside = (times >= s) & (times < e)
        dark = float(lum[inside].mean()) < DARK
        out.append(event("still screen", s, e, DEFAULTS["still screen"], source,
                         looks="black or loading" if dark else "menu, map or a held picture"))
    if (~mask).any():
        cam_motion = np.r_[0, np.abs(np.diff(gray, axis=0))[:, ~mask].mean(axis=1)]
        usual = float(np.median(cam_motion[1:]))
        for s, e in runs((cam_motion > max(6.0, usual * 3)) & shown, times, least=1.0, step=step):
            out.append(event("webcam movement", s, e, DEFAULTS["webcam movement"], source))
    last = float(times[-1]) + step
    motion, newness = activity(times, gray, mask, first, last)
    out += activity_events(first, motion, newness, [(e["start"], e["end"]) for e in out if e["kind"] == "still screen"],
                           source)
    return out


class Picture(Analyzer):
    name, version = "picture", 2

    def inputs(self, ctx):
        return digest([ctx["picture"][0], ctx["picture"][1], int(ctx["picture"][2].sum())]) if ctx.get("picture")             else "none"

    def run(self, ctx, a, b):
        if not ctx.get("picture"):
            return []
        path, view, mask = ctx["picture"]
        start = max(a - LOOK_BACK[1], 0.0)          # a little before the chunk, for newness at its start
        return picture_events(read_frames(path, start, b - start, view), mask, first=a)


def parse_scdet(text, offset=0.0):
    """[(time, score)] from FFmpeg scdet's log lines."""
    return [(offset + float(t), float(s)) for s, t in
            re.findall(r"lavfi\.scd\.score:\s*([\d.]+),\s*lavfi\.scd\.time:\s*([\d.]+)", text)]


class Scenes(Analyzer):
    name, version = "scenes", 1

    def inputs(self, ctx):
        return digest([ctx["picture"][0]]) if ctx.get("picture") else "none"
    THRESHOLD = 10.0

    def run(self, ctx, a, b):
        if not ctx.get("picture"):
            return []
        from ..media import HIDE, input_args
        from ..paths import tool
        path = ctx["picture"][0]
        cmd = [tool("ffmpeg"), "-v", "info", "-nostats", "-ss", "%.3f" % a, "-t", "%.3f" % (b - a), *input_args(path),
               "-an", "-vf", "fps=10,scale=320:-2,scdet=threshold=%g" % self.THRESHOLD, "-f", "null", "-"]
        out = subprocess.run(cmd, capture_output=True, text=True, errors="replace", creationflags=HIDE)
        return [event("scene change", t, t, min(s / 50, 1.0), self.name, score=round(s, 1))
                for t, s in parse_scdet(out.stderr, a) if a <= t < b]


class Watch(Analyzer):
    """Frames from the recording, read by a vision model when a Gemini key is set. No key: the stretch is incomplete."""
    name, version = "watch", 1

    def __init__(self):
        self.prior = ""

    def inputs(self, ctx):
        return "key" if ctx.get("gemini_key") else "none"

    def run(self, ctx, a, b):
        from . import vision
        path = (ctx.get("picture") or [None])[0]
        if not path:
            return [vision.gap(a, b, "no video to read")]
        found = vision.read_chunk(path, a, b, ctx.get("gemini_key") or "", ctx.get("game_name") or "", self.prior)
        summaries = [e["data"].get("summary") for e in found if (e.get("data") or {}).get("summary")]
        if summaries:
            self.prior = summaries[-1]
        return found


ALL = (Speech, Team, Sound, Ambience, Loud, Screen, Game, Chat, Picture, Scenes, Watch)


# ---- building and reading the track
def digest(value):
    import hashlib
    return hashlib.sha1(json.dumps(value, default=str).encode()).hexdigest()[:12]


def chunks(duration):
    return [(float(a), float(min(a + CHUNK, duration))) for a in np.arange(0, duration, CHUNK)]


def cached(path, key):
    try:
        with open(path, encoding="utf-8") as f:
            saved = json.load(f)
        return saved["events"] if saved.get("key") == key else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save_json(path, data):
    with open(path + ".part", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(path + ".part", path)


def join(events):
    """Events of the same kind and source cut by a chunk edge become one again."""
    out = []
    for e in sorted(events, key=lambda e: (e["kind"], e["source"], e["start"])):
        last = out[-1] if out else None
        if last and e["kind"] in RUNS and last["kind"] == e["kind"] and last["source"] == e["source"] and \
                e["start"] - last["end"] <= JOIN_GAP:
            last["end"] = max(last["end"], e["end"])
            last["confidence"] = max(last["confidence"], e["confidence"])
        else:
            out.append(dict(e))
    return sorted(out, key=lambda e: (e["start"], e["kind"]))


def build(sid, ctx, analyzers=None, on_progress=None):
    """The whole track, reusing every chunk already worked out. Saves it beside the plan and returns the events."""
    analyzers = [a() if isinstance(a, type) else a for a in (analyzers or ALL)]
    os.makedirs(folder(sid), exist_ok=True)
    parts = chunks(ctx["duration"])
    found, done, prepared = [], 0, set()
    for i, (a, b) in enumerate(parts):
        for an in analyzers:
            path = os.path.join(folder(sid), "%s.v%d.%04d.json" % (an.name, an.version, i))
            key = ctx["key"] + "|" + an.inputs(ctx)
            got = cached(path, key)
            if got is None:
                if an.name not in prepared:
                    an.prepare(ctx)
                    prepared.add(an.name)
                got = an.run(ctx, a, b)
                save_json(path, {"key": key, "events": got})
            found += got
            done += 1
            if on_progress:
                on_progress(done / (len(parts) * len(analyzers)), an.name)
    lanes = gather_lanes([e for e in found if e["kind"] == "activity"], ctx["duration"])
    events = join([e for e in found if e["kind"] != "activity"])
    for n, e in enumerate(events):
        e["id"] = "e%d" % (n + 1)
    from . import story as story_map
    story_doc = story_map.assemble(events, ctx.get("gemini_key") or "", ctx.get("game_name") or "")
    save_json(track_path(sid), {"key": ctx["key"], "duration": ctx["duration"],
                                "analyzers": {an.name: an.version for an in analyzers}, "events": events,
                                "lanes": lanes, "story": story_doc})
    return events


def gather_lanes(parts, duration):
    """The per-second picture lanes from each chunk's activity record, as whole-stream lists."""
    if not parts:
        return {}
    n = int(np.ceil(duration))
    out = {"motion": np.zeros(n), "newness": np.zeros(n)}
    for e in parts:
        s = int(e["start"])
        for name in out:
            values = e["data"].get(name, [])
            out[name][s:s + len(values)] = values[:max(n - s, 0)]
    return {k: [round(float(x), 1) for x in v] for k, v in out.items()}


def load_lanes(sid):
    """{"motion": [...], "newness": [...]} per second, or {} when the picture was not read (or with version 1)."""
    try:
        with open(track_path(sid), encoding="utf-8") as f:
            return json.load(f).get("lanes") or {}
    except (OSError, ValueError):
        return {}


SAME_LENGTH = 3.0       # seconds: a track this far from the stream's length was made for another recording


def load(sid, duration=None):
    """The stream's events, or None. With duration, a track of another length is None too: stream numbers are used
    again after a stream is removed, and a removed stream's track must never plan a new one."""
    try:
        with open(track_path(sid), encoding="utf-8") as f:
            track = json.load(f)
        if duration and abs(float(track.get("duration") or 0) - float(duration)) > SAME_LENGTH:
            return None
        return track["events"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def has_analyzer(sid, name, version):
    """Whether the saved track was built with this analyzer at this version. Older tracks are missing it."""
    try:
        with open(track_path(sid), encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return False
    return (saved.get("analyzers") or {}).get(name) == version


def load_story(sid):
    try:
        with open(track_path(sid), encoding="utf-8") as f:
            return json.load(f).get("story")
    except (OSError, ValueError):
        return None


def overlapping(events, start, end, kinds=None):
    return [e for e in events if e["end"] >= start and e["start"] <= end and (kinds is None or e["kind"] in kinds)]
