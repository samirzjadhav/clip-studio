"""A long YouTube video from a whole stream, edited the way gaming channels cut theirs.

Measured on ten edited long videos from Indian gaming channels across genres (GTA 6, a gas station and a bottle
smashing simulator, two Phantom Blade Zero videos, Elden Ring, two horror games, Roblox, Forza). All keep the
stream's 16:9 picture with the webcam in a corner, cut with plain hard jump cuts (no transitions), and punch in with
snap zooms of 1.15-1.35x on the game, never the webcam: the webcam stays the same size in its corner while the game
behind it zooms. Death gets a short TV-static glitch on one channel. The pace differs:
    fast (the biggest channel's GTA and simulator videos): a jump cut every 7-10 s, about 0.4 zooms a minute
    by genre: horror about 1.8 zooms a minute; souls-likes and story about 0.4, a jump cut every 15-25 s, fights
                 and cutscenes left whole; racing and multiplayer about 0.25, cut only where nothing happens
    light (channels that barely edit): only long dead stretches go
So:

    1. speech is found across the whole stream (Silero voice detection, which ships with the speech model);
    2. every second is scored for what matters in this game's genre: talking, laughs and yells, kills and deaths and
       the fight before them, a boss's health bar on screen, gunfire in a shooter, sudden loud moments;
    3. the scored seconds are kept and the gaps between them jump-cut away, the pause allowed set by the genre; with
       a target length, the weakest stretches go first and the ones with a kill, death or boss stay;
    4. big moments get a snap zoom on the game, the webcam kept as it was: kills, deaths, a boss going down, your
       laughs and yells, sudden loud moments, as many a minute as the genre's measured pace; a jump forward in time
       gets a zoom transition, and a death in a souls-like or story game a burst of TV static;
    5. YouTube chapters are written for the boss fights, deaths and big moments.
"""
import json
import os
import subprocess
import tempfile

import numpy as np

from . import tighten
from .media import HIDE, input_args
from .paths import tool

PIECE = 600             # seconds of audio read at once for voice detection
# Per genre: (longest pause kept in seconds, snap zooms per minute of finished video), from the measured channels.
GENRE_STYLE = {"horror": (1.0, 1.8), "souls": (2.5, .4), "story": (1.5, .45), "sim": (1.0, .5), "shooter": (1.5, .5),
               "royale": (1.5, .5), "racing": (2.5, .3), "sports": (2.0, .3), "sandbox": (2.0, .25),
               "moba": (1.5, .4), "fighting": (1.5, .5), "stream": (1.0, .2), "": (1.5, .4)}
STYLES = {"fast": (1.0, None), "light": (4.0, .2)}     # None: the genre's zooms, a little more
STYLE_NAMES = (("Match the game", "genre"), ("Fast, a cut every few seconds", "fast"),
               ("Light, close to the stream", "light"))
ZOOM_SPACING = 15       # seconds between zooms at least
GLITCH = .35            # seconds of TV static after a death, the way souls-like videos mark it
PAD = .3                # seconds kept around everything that matters
MIN_PART = 1.5          # a kept stretch shorter than this is not worth a jump cut
GROUP_GAP = 45          # kept stretches this close are rendered by one FFmpeg run
SKIP = 60               # a jump forward of more than this gets a zoom transition
ZOOM_GAME, ZOOM_TRANSITION = 1.2, 1.2
TARGETS = (0, 15, 30, 45)       # minutes; 0 keeps every good part


# ---- what is in the stream
def speech(source, duration, track=0, on_progress=None):
    """[(start, end)] of speech across the whole stream: the streamer and the game's characters."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    from .media import RATE, audio_window
    options = VadOptions(min_silence_duration_ms=300, speech_pad_ms=150)
    out = []
    for a in np.arange(0, duration, PIECE):
        audio = audio_window(source, float(a), min(PIECE, duration - a), track, voice=True)
        for s in get_speech_timestamps(audio, options):
            out.append((float(a) + s["start"] / RATE, float(a) + s["end"] / RATE))
        if on_progress:
            on_progress(min((a + PIECE) / duration, 1.0))
    return out


LANE_NAMES = {"laugh": "Laughing", "shout": "Yelling", "cheer": "Cheering", "gun": "Gunfire", "boom": "Explosions"}
EVENT_NAMES = {"kill": "Kill", "death": "Death", "clutch": "Clutch", "assist": "Assist", "laugh": "Laughing",
               "team_kill": "Team kill"}


def interest(duration, kind, spoken=(), lanes=None, loud=None, screens=None, events=(), detail=False):
    """How much matters in each second of the stream, for this genre. detail: also {reason: its share per second},
    so the long video section can say why each part stays."""
    n = int(duration) + 1
    score = np.zeros(n)
    why = {}

    def add(a, b, value, name):
        lo, hi = max(int(a), 0), max(min(int(b) + 1, n), 0)
        score[lo:hi] += value
        if detail and hi > lo:
            why.setdefault(name, np.zeros(n))[lo:hi] += value
    for a, b in spoken:
        add(a, b, 1.0, "Talking")
    if lanes:
        for name, level, value in (("laugh", .2, 3.0), ("shout", .2, 3.0), ("cheer", .3, 2.0)) + \
                (("gun", .3, 1.5), ("boom", .3, 1.5)) * (kind in tighten.ACTION):
            if name in lanes:
                lane = np.asarray(lanes[name], dtype=np.float64)[:n]
                for s in np.flatnonzero(lane > level):
                    add(s - 1, s + 2, value, LANE_NAMES[name])
    if loud is not None and len(loud):
        loud = np.asarray(loud, dtype=np.float64)[:n]
        usual = np.array([np.median(loud[max(i - 60, 0):i + 60]) for i in range(0, loud.size, 10)]).repeat(10)
        for s in np.flatnonzero(loud > usual[:loud.size] + tighten.LOUD_JUMP):
            add(s - 1, s + 2, 2.0, "Loud moment")
    if screens is not None and kind in tighten.SCREEN and len(screens.get("times", [])):
        from . import screen
        for a, b in screen.runs(screen.smoothed(screens["top"]) > screen.BAR_ON, screens["times"], 10):
            add(a, b, 1.5, "Boss fight")
    for e in events:
        name = (e.get("label") if e["kind"] == "kill" else "") or EVENT_NAMES.get(e["kind"], "")
        if e["kind"] in ("kill", "death", "clutch"):
            add(e["t"] - tighten.LEAD_UP, e["t"] + 4, 4.0, name)
        elif e["kind"] in ("assist", "laugh", "team_kill"):
            add(e["t"] - 3, e["t"] + 2, 2.0, name)
    return (score, why) if detail else score


def reason(why, a, b):
    """Why a stretch matters, in words: its two biggest reasons."""
    lo, hi = int(a), int(b) + 1
    sums = sorted(((float(v[lo:hi].sum()), k) for k, v in why.items()), reverse=True)
    return " + ".join([k for s, k in sums if s > 0][:2]) or "Sound"


def pace(kind, style="genre"):
    """(longest pause kept, zooms per minute) for a genre in an editing style."""
    pause, zooms = GENRE_STYLE.get(kind, GENRE_STYLE[""])
    if style == "fast":
        return STYLES["fast"][0], max(zooms, .6)
    if style == "light":
        return STYLES["light"]
    return pause, zooms


def zoom_picks(parts, events, lanes, loud, rate, duration):
    """The moments worth a snap zoom, best first, as many as the style's rate allows: kills, deaths and clutches,
    then your laughs and yells, then sudden loud moments in the game (a scare, a crash, a blast).
    [(stream time, why)] in time order."""
    inside = lambda t: any(a <= t <= b for a, b in parts)       # noqa: E731
    found = [(5.0, float(e["t"]), (e.get("label") if e["kind"] == "kill" else "") or EVENT_NAMES[e["kind"]])
             for e in events if e["kind"] in ("kill", "death", "clutch") and inside(e["t"])]
    if lanes:
        for name, why in (("laugh", "Your laugh"), ("shout", "Your yell")):
            lane = np.asarray(lanes.get(name, []), dtype=np.float64)
            found += [(3.0 + float(lane[s]), float(s), why) for s in np.flatnonzero(lane > .3) if inside(s)]
    if loud is not None and len(loud):
        loud = np.asarray(loud, dtype=np.float64)
        usual = np.array([np.median(loud[max(i - 60, 0):i + 60]) for i in range(0, loud.size, 10)]).repeat(10)
        jump = loud - usual[:loud.size]
        found += [(1.0 + float(jump[s]) / 10, float(s), "Sudden loud moment")
                  for s in np.flatnonzero(jump > tighten.LOUD_JUMP) if inside(s)]
    kept_minutes = sum(b - a for a, b in parts) / 60
    room = max(int(round(rate * kept_minutes)), len([f for f in found if f[0] >= 5]), 1 if found else 0)
    chosen = []
    for score, t, why in sorted(found, reverse=True):
        if len(chosen) >= room:
            break
        if all(abs(t - c) >= ZOOM_SPACING for c, _ in chosen) or score >= 5:
            chosen.append((t, why))
    return sorted(chosen)


def zoom_moments(parts, events, lanes, loud, rate, duration):
    return [(t, "game") for t, _ in zoom_picks(parts, events, lanes, loud, rate, duration)]


def plan(duration, kind, spoken=(), lanes=None, loud=None, screens=None, events=(), target=0, style="genre"):
    """{"parts": [(start, end)], "zooms": [(stream time, "game")], "glitches": [stream time], "chapters": [...]}.

    style: "genre" (the measured pace for this kind of game), "fast" or "light" (STYLES)."""
    score, why = interest(duration, kind, spoken, lanes, loud, screens, events, detail=True)
    pause, rate = pace(kind, style)
    parts = []
    for s in np.flatnonzero(score > 0):
        if parts and s - parts[-1][1] <= pause:
            parts[-1][1] = int(s) + 1
        else:
            parts.append([int(s), int(s) + 1])
    parts = [[max(a - PAD, 0.0), min(b + PAD, float(duration))] for a, b in parts if b - a >= MIN_PART]
    found = list(parts)
    marked = [e["t"] for e in events if e["kind"] in ("kill", "death", "clutch")]
    if target:
        worth = sorted(parts, key=lambda p: (any(p[0] <= t <= p[1] for t in marked),
                                              float(score[int(p[0]):int(p[1]) + 1].mean())))
        total = sum(b - a for a, b in parts)
        drop = set()
        for p in worth:
            if total <= target * 60:
                break
            if any(p[0] <= t <= p[1] for t in marked):
                break                                       # every kill, death and boss stays
            drop.add(id(p))
            total -= p[1] - p[0]
        parts = [p for p in parts if id(p) not in drop]
    inside = [p for p in parts]
    picks = zoom_picks(inside, events, lanes, loud, rate, duration)
    zooms = [(t, "game") for t, _ in picks]
    glitches = [float(e["t"]) + 1.5 for e in events
                if e["kind"] == "death" and kind in ("souls", "story") and any(a <= e["t"] + 1.5 <= b for a, b in inside)]
    chapters = [(parts[0][0] if parts else 0.0, "Start")]
    for e in sorted(events, key=lambda e: e["t"]):
        title = {"kill": e.get("label") or "Kill", "death": "Death", "clutch": "Clutch"}.get(e["kind"])
        if title and any(a <= e["t"] <= b for a, b in inside) and e["t"] - chapters[-1][0] > 60:
            chapters.append((float(e["t"]) - 10, title))
    kept = {id(p) for p in parts}
    segments, at = [], 0.0
    for p in found:
        if p[0] - at > .05:
            segments.append(gap(score, at, p[0]))
        segments.append({"a": float(p[0]), "b": float(p[1]), "keep": id(p) in kept, "auto": id(p) in kept,
                         "why": reason(why, *p) if id(p) in kept else
                         "Trimmed for length (%s)" % reason(why, *p)})
        at = p[1]
    if duration - at > .05:
        segments.append(gap(score, at, float(duration)))
    return {"parts": [tuple(p) for p in parts], "zooms": zooms, "zoom_why": [w for _, w in picks],
            "glitches": glitches, "chapters": chapters, "segments": segments}


def gap(score, a, b):
    """A stretch jump-cut away, and why."""
    blip = float(score[int(a) + 1:max(int(b), int(a) + 1)].max(initial=0)) > 0
    return {"a": float(a), "b": float(b), "keep": False, "auto": False,
            "why": "Dead air: only a short sound" if blip else "Dead air: no talking or action"}


# ---- the plan as the long video section edits it
def editable(made, duration, kind="", style="genre", minutes=0):
    """The plan in the form the long video section shows and changes: every stretch of the stream kept or cut,
    with why, and every zoom and burst of static that can be switched off."""
    whys = made.get("zoom_why") or [""] * len(made["zooms"])
    return {"version": 1, "duration": float(duration), "kind": kind, "style": style, "minutes": int(minutes),
            "segments": made["segments"],
            "zooms": [{"t": float(t), "why": w, "on": True} for (t, _), w in zip(made["zooms"], whys)],
            "glitches": [{"t": float(t), "why": "Death", "on": True} for t in made["glitches"]],
            "chapters": [[float(t), title] for t, title in made["chapters"]]}


def from_edit(edit):
    """The plan to render from what the section shows: kept stretches side by side become one part."""
    parts = []
    for s in sorted(edit["segments"], key=lambda s: s["a"]):
        if not s["keep"]:
            continue
        if parts and s["a"] - parts[-1][1] < .05:
            parts[-1][1] = s["b"]
        else:
            parts.append([s["a"], s["b"]])
    return {"parts": [tuple(p) for p in parts if p[1] - p[0] >= .2],
            "zooms": sorted((z["t"], "game") for z in edit["zooms"] if z["on"]),
            "glitches": sorted(g["t"] for g in edit["glitches"] if g["on"]),
            "chapters": [tuple(c) for c in edit["chapters"]]}


def segment_at(edit, t):
    """The index of the stretch the stream time t is in."""
    for i, s in enumerate(edit["segments"]):
        if s["a"] <= t < s["b"]:
            return i
    return len(edit["segments"]) - 1 if edit["segments"] and t >= edit["segments"][-1]["a"] else -1


def split(edit, t):
    """Splits the stretch at t in two, so half of it can be kept and half cut. Returns the second half's index."""
    i = segment_at(edit, t)
    if i < 0:
        return -1
    s = edit["segments"][i]
    if t - s["a"] < .3 or s["b"] - t < .3:
        return -1
    edit["segments"][i:i + 1] = [dict(s, b=float(t)), dict(s, a=float(t))]
    return i + 1


def add_zoom(edit, t):
    edit["zooms"].append({"t": float(t), "why": "Added by you", "on": True})
    edit["zooms"].sort(key=lambda z: z["t"])


def in_cut(edit, t):
    i = segment_at(edit, t)
    return i >= 0 and not edit["segments"][i]["keep"]


def edit_summary(edit):
    made = from_edit(edit)
    return {"stream": edit["duration"], "kept": sum(s["b"] - s["a"] for s in edit["segments"] if s["keep"]),
            "cut": sum(s["b"] - s["a"] for s in edit["segments"] if not s["keep"]),
            "parts": len(made["parts"]), "cuts": sum(not s["keep"] for s in edit["segments"]),
            "zooms": sum(1 for z in edit["zooms"] if z["on"] and not in_cut(edit, z["t"])),
            "glitches": sum(1 for g in edit["glitches"] if g["on"] and not in_cut(edit, g["t"])),
            "changed": sum(s["keep"] != s["auto"] for s in edit["segments"])}


def load_edit(path):
    try:
        with open(path, encoding="utf-8") as f:
            edit = json.load(f)
        return edit if edit.get("version") == 1 and edit.get("segments") else None
    except (OSError, ValueError, AttributeError):
        return None


def save_edit(path, edit):
    partial = path + ".part"
    with open(partial, "w", encoding="utf-8") as f:
        json.dump(edit, f)
    os.replace(partial, path)


def speed_of(part):
    """A part is (start, end) or (start, end, speed): a sped-up stretch (COMPRESS) plays speed times as fast."""
    return float(part[2]) if len(part) > 2 else 1.0


def to_output(t, parts):
    """Where stream time t lands in the finished video, or None when it is cut."""
    done = 0.0
    for p in parts:
        a, b, k = p[0], p[1], speed_of(p)
        if a <= t <= b:
            return done + (t - a) / k
        done += (b - a) / k
    return None


def output_length(parts):
    return sum((p[1] - p[0]) / speed_of(p) for p in parts)


def chapters_text(chapters, parts):
    """YouTube chapters for the description: first at 0:00, each at least 10 seconds after the one before."""
    lines, last = [], -10.0
    for t, title in chapters:
        at = to_output(max(t, parts[0][0]), parts) if parts else 0.0
        at = 0.0 if not lines else at
        if at is None or at - last < 10:
            continue
        lines.append("%d:%02d:%02d %s" % (at // 3600, at % 3600 // 60, at % 60, title) if at >= 3600
                     else "%d:%02d %s" % (at // 60, at % 60, title))
        last = at
    return "\n".join(lines) if len(lines) >= 3 else ""


# ---- making the video
def punch_graph(src, w, h, windows, zoom, centre, name):
    """Snap zoom of a w x h picture around centre (x, y shares) while a window (output seconds) is open."""
    if not windows:
        return "", src
    cw, ch = int(w / zoom) // 2 * 2, int(h / zoom) // 2 * 2
    x = int(min(max(centre[0] * w - cw / 2, 0), w - cw))
    y = int(min(max(centre[1] * h - ch / 2, 0), h - ch))
    enable = "+".join("between(t,%.3f,%.3f)" % (a, b) for a, b in windows)
    return ("%ssplit=2[%s0][%s1];[%s1]crop=%d:%d:%d:%d,scale=%d:%d:flags=lanczos[%s2];"
            "[%s0][%s2]overlay=0:0:enable='%s'[%s3];") % (src, name, name, name, cw, ch, x, y, w, h, name, name, name,
                                                          enable, name), "[%s3]" % name


def group(parts):
    """Kept stretches close enough to render together: [[(start, end), ...], ...]."""
    out = []
    for p in parts:
        if out and p[0] - out[-1][-1][1] <= GROUP_GAP:
            out[-1].append(p)
        else:
            out.append([p])
    return out


def glitch_graph(pad, windows, name):
    """A burst of TV static over the picture during the windows (output seconds)."""
    if not windows:
        return "", pad
    enable = "+".join("between(t,%.3f,%.3f)" % (a, b) for a, b in windows)
    return ("%ssplit=2[%s0][%s1];[%s1]noise=alls=100:allf=t,hue=s=0[%s2];[%s0][%s2]overlay=0:0:enable='%s'[%s3];"
            % (pad, name, name, name, name, name, name, enable, name)), "[%s3]" % name


def render_group(source, parts, zooms, out_path, size, fps, cam_centre, transition, encoder, track=0, cam=None,
                 glitches=()):
    """One stretch of the long video: its kept parts joined, its zooms (the webcam kept as it was), any static,
    scaled to size, encoded. cam: the webcam box as shares of the picture (x, y, w, h), or None."""
    from .render import FILTERS  # noqa: F401  (every filter used here is listed there)
    start, end = parts[0][0], parts[-1][1]
    trims, labels = "", ""
    for i, p in enumerate(parts):
        a, b, k = p[0], p[1], speed_of(p)
        video = "setpts=PTS-STARTPTS" if k == 1 else "setpts=(PTS-STARTPTS)/%g" % k
        audio = "asetpts=PTS-STARTPTS" if k == 1 else "asetpts=PTS-STARTPTS,%s,volume=0.5" % tempo(k)
        trims += ("[0:v]trim=start=%.3f:end=%.3f,%s[v%d];[0:a:%d]atrim=start=%.3f:end=%.3f,"
                  "%s[a%d];") % (a - start, b - start, video, i, track, a - start, b - start, audio, i)
        labels += "[v%d][a%d]" % (i, i)
    graph = trims + "%sconcat=n=%d:v=1:a=1[vj][aj];[vj]scale=%d:%d:flags=lanczos,setsar=1[vs];" % (
        labels, len(parts), size[0], size[1])
    local = [(to_output(t, parts), kind) for t, kind in zooms]
    game = [(t - .3, t + 1.2) for t, kind in local if t is not None]
    first = [(0.0, .35)] if transition else []
    windows = game + first
    pad = "[vs]"
    if cam and windows:     # a clean copy of the webcam, from before anything zooms
        x, y, w, h = (int(cam[0] * size[0]), int(cam[1] * size[1]), int(cam[2] * size[0]) // 2 * 2,
                      int(cam[3] * size[1]) // 2 * 2)
        graph += "[vs]split=2[vbase][vcam];[vcam]crop=%d:%d:%d:%d[camclean];" % (w, h, x, y)
        pad = "[vbase]"
    for wins, zoom, name in ((game, ZOOM_GAME, "zg"), (first, ZOOM_TRANSITION, "zt")):
        text, pad = punch_graph(pad, size[0], size[1], wins, zoom, (.5, .5), name)
        graph += text
    if cam and windows:
        enable = "+".join("between(t,%.3f,%.3f)" % (a, b) for a, b in windows)
        graph += "%s[camclean]overlay=%d:%d:enable='%s'[vcamback];" % (pad, x, y, enable)
        pad = "[vcamback]"
    static = [(t, t + GLITCH) for t in (to_output(g, parts) for g in glitches) if t is not None]
    text, pad = glitch_graph(pad, static, "gl")
    graph += text
    graph += "%sfps=%g[vo];[aj]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[ao]" % (pad, fps)
    name, args = encoder
    cmd = [tool("ffmpeg"), "-v", "error", "-y", "-ss", "%.3f" % start, "-t", "%.3f" % (end - start),
           *input_args(source), "-filter_complex", graph, "-map", "[vo]", "-map", "[ao]", "-c:v", name, *args,
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", out_path]
    done = subprocess.run(cmd, capture_output=True, text=True, errors="replace", creationflags=HIDE)
    if done.returncode:
        raise RuntimeError("Making the long video failed: " + done.stderr.strip()[-300:])


def render(source, made, out_path, size=(1920, 1080), fps=30, cam_centre=(.85, .15), on_progress=None, track=0,
           cam=None):
    """The whole long video from a plan, its parts rendered in groups and joined without another encode."""
    from .render import pick_encoder
    encoder = pick_encoder()
    if encoder[0] == "libopenh264":
        encoder = (encoder[0], ["-b:v", "%dk" % (12000 * size[0] * size[1] / (1920 * 1080))])
    groups = group(made["parts"])
    with tempfile.TemporaryDirectory(prefix="clipstudio-long") as tmp:
        files = []
        for i, g in enumerate(groups):
            path = os.path.join(tmp, "%04d.mp4" % i)
            jump = i > 0 and g[0][0] - groups[i - 1][-1][1] > SKIP
            render_group(source, g, made["zooms"], path, size, fps, cam_centre, jump, encoder, track, cam,
                         made.get("glitches", ()))
            files.append(path)
            if on_progress:
                on_progress((i + 1) / len(groups))
        listing = os.path.join(tmp, "parts.txt")
        with open(listing, "w", encoding="utf-8") as f:
            f.write("".join("file '%s'\n" % p.replace("\\", "/") for p in files))
        partial = out_path + ".part.mp4"
        done = subprocess.run([tool("ffmpeg"), "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", listing,
                               "-c", "copy", "-movflags", "+faststart", partial],
                              capture_output=True, text=True, errors="replace", creationflags=HIDE)
        if done.returncode:
            raise RuntimeError("Joining the long video failed: " + done.stderr.strip()[-300:])
        os.replace(partial, out_path)
    return out_path


def tempo(k):
    """atempo filters for a speed-up of k (each atempo goes up to 2x), keeping the pitch."""
    steps = []
    while k > 2.0 + 1e-9:
        steps.append("atempo=2.0")
        k /= 2.0
    steps.append("atempo=%.4g" % k)
    return ",".join(steps)


def summary(made):
    kept = output_length(made["parts"])
    return {"minutes": round(kept / 60, 1), "parts": len(made["parts"]), "zooms": len(made["zooms"]),
            "chapters": len(made["chapters"])}


def save_plan(path, made):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(made, f)
