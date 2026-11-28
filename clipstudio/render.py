"""Renders a finished 9:16 clip with FFmpeg. Uses the GPU encoder when one works, after the stream only."""
import json
import os
import re
import subprocess
import tempfile

from . import edit as clip_edit
from . import effects
from .captions import cam_band, float_rect, game_scaled, zoom_box
from . import games
from . import popups as popup_fx
from . import upscale
from .captions import build_ass, style_of
from .media import HIDE, input_args
from .paths import tool

ENCODERS = [
    ("h264_nvenc", ["-preset", "p5", "-cq", "21", "-b:v", "0"]),
    ("h264_amf", ["-quality", "quality", "-rc", "cqp", "-qp_i", "21", "-qp_p", "23"]),
    ("h264_qsv", ["-global_quality", "21"]),
    ("libx264", ["-preset", "veryfast", "-crf", "20"]),
    ("libopenh264", ["-b:v", "8M"]),
]
FILTERS = ("split", "crop", "scale", "vstack", "setsar", "overlay", "gblur", "colorchannelmixer", "subtitles",
           "trim", "setpts", "concat", "asplit", "atrim", "asetpts", "afade", "volume", "loudnorm", "aresample",
           "highpass", "lowpass", "dynaudnorm", "showinfo", "atadenoise", "cas", "format", "fade", "adelay",
           "amix", "aformat", "select",       # select: screen.py reads 2 frames a second
           "fps", "noise", "hue",             # fps, noise, hue: the long video (longform.py)
           "scdet",                           # scdet: scene changes for the event track (editor/signals.py)
           "atempo")                          # atempo: sped-up (COMPRESS) stretches of the long video
_chosen = None


def pick_encoder():
    """A listed encoder may still fail on this PC, so each is tried on a tiny test render."""
    global _chosen
    if _chosen is None:
        for name, args in ENCODERS:
            test = [tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "color=black:s=256x256:d=0.2", "-c:v", name,
                    *args, "-f", "null", "-"]
            if subprocess.run(test, capture_output=True, creationflags=HIDE).returncode == 0:
                _chosen = (name, args)
                break
        else:
            raise RuntimeError("No working H.264 encoder was found on this PC.")
    return _chosen


def filter_path(path):
    """FFmpeg filter arguments need their own escaping, and Windows drive colons break it otherwise."""
    return path.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def clean_name(text):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", text).strip(" .")
    return name[:60] or "clip"


SIZES = {"720": (720, 1280), "1080": (1080, 1920), "1440": (1440, 2560)}
MAX_FPS = 60
LOW_SOURCE = 720            # a source whose short side is below this is treated as low quality
SHARPEN_FROM = 1.5          # sharpen when the game picture is enlarged this much or more


def even(value):
    return max(int(round(value / 2)) * 2, 2)


def stacking_cam(facecam, size):
    """The webcam box to stack above the game, or None. A vertical recording is already laid out for a phone (often
    with its webcam on top), so it is used whole: stacking its webcam again would show the face twice."""
    if not facecam or not size or size[1] > size[0]:
        return None
    return facecam


UNDER_FRAME = 50        # a Middle caption sits this far under a framed webcam, on the game


def seam(layout, facecam, size, cam_size=0.0, place="top", look=None):
    """Where the webcam meets the game on a 1920-high frame for this resolved layout (captions.seam_of), or False
    when nothing is stacked. Negative when the webcam is at the bottom. For a framed (floating) webcam it is just
    under the frame, so a Middle caption, the pop-ups and the kill counter sit below it. look: edit.settings."""
    cam = stacking_cam(facecam, size)
    if layout == "float" and cam:
        e = {**clip_edit.DEFAULTS, **clip_edit.FRAMED, **(look or {})}
        _, top, _, height = float_rect(cam, (1080, 1920), e["float_size"], e["cam_x"], e["cam_y"],
                                       e["cam_shape"] == "circle", e["cam_zoom"], size)
        return top + height + UNDER_FRAME
    if layout != "stack" or not cam:
        return False
    band = cam_band(cam, size=cam_size)
    return -(1920 - band) if place == "bottom" else band


def resolve(layout, facecam):
    if layout == "auto":
        return "float" if facecam else "blur"           # Auto with a webcam is the Framed look
    return "blur" if layout in ("stack", "float") and not facecam else layout


def enlargement(layout, size, out=(1080, 1920), facecam=None, cam_size=0.0, game_zoom=0.0):
    """How many times bigger the game picture gets on the phone screen."""
    width, height = size
    out_w, out_h = out
    layout = resolve(layout, stacking_cam(facecam, size))
    if layout == "stack":
        area = (out_w, out_h - cam_band(stacking_cam(facecam, size), out, cam_size))
        return game_scaled(size, area, game_zoom)[0] / width
    if layout == "float":
        return game_scaled(size, out, game_zoom)[0] / width
    if layout == "crop":
        return out_h / height
    return out_w / width


def punch(src, w, h, zoom, windows, name):
    """A w x h picture zoomed around its centre during the windows (output seconds). Returns (graph text, new pad).

    A centred crop of a copy is scaled back to full size and laid over the original only while a window is open, so
    the rest of the clip is untouched and the zoom snaps in on the frame of the event.
    """
    if not windows:
        return "", src
    cw, ch = even(w / zoom), even(h / zoom)
    enable = "+".join("between(t,%.3f,%.3f)" % (a, b) for a, b in windows)
    return ("%ssplit=2[%s0][%s1];[%s1]crop=%d:%d:%d:%d,scale=%d:%d:flags=lanczos[%s2];"
            "[%s0][%s2]overlay=0:0:enable='%s'[%s3];") % (
        src, name, name, name, cw, ch, (w - cw) // 2, (h - ch) // 2, w, h, name, name, name, enable, name), \
        "[%s3]" % name


def game_fit(size, area, game_zoom, pan, out_w, pan_y=0.0):
    """The game scaled for an area under or behind the webcam, from the pad before it to [game]. pan and pan_y
    (-1 to 1) pick the part that shows across and up or down."""
    aw, ah = area
    gw, gh = game_scaled(size, area, game_zoom)
    down = (min(max(pan_y, -1.0), 1.0) + 1) / 2
    if gh >= ah:            # the game fills its space; the part that shows slides with the game's position
        return "scale=%d:%d:flags=lanczos,crop=%d:%d:(iw-%d)*%.3f:(ih-%d)*%.3f[game];" % (
            gw, gh, aw, ah, aw, (pan + 1) / 2, ah, down)
    # the game's whole width or near it, a soft copy of it filling above and below
    return ("split=2[g1][g2];[g1]scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,gblur=sigma=%d,"
            "colorchannelmixer=rr=0.8:gg=0.8:bb=0.8[gbg];[g2]scale=%d:%d:flags=lanczos,"
            "crop=%d:%d:(iw-%d)*%.3f:0[gfg];[gbg][gfg]overlay=0:(H-h)*%.3f[game];") % (
        aw, ah, aw, ah, round(24 * out_w / 1080), gw, gh, aw, gh, aw, (pan + 1) / 2, down)


def cam_frame(width, height, out_w):
    """A framed webcam's thin white border, from the webcam picture ending in [cam].

    A copy of the picture faded fully to white is the frame, and the picture, a border smaller, is laid over its
    middle. Every filter used here is in FILTERS, which the release check finds in the shipped LGPL FFmpeg."""
    border = max(round(5 * out_w / 1080), 2)
    return (",split=2[cw][ci];[cw]fade=t=out:st=0:d=0.001:color=white[cbg];[ci]scale=%d:%d:flags=lanczos[cin];"
            "[cbg][cin]overlay=%d:%d[cam];") % (width - 2 * border, height - 2 * border, border, border)


def layout_filter(layout, size, facecam=None, src="[0:v]", pan=0.0, out=(1080, 1920), enhance="off", zooms=None,
                  cam_size=0.0, cam_zoom=1.0, game_zoom=0.0, place="top", shape="box", float_size=.45, cam_x=.27,
                  cam_y=.16, cam_px=0.0, cam_py=0.0, game_py=0.0):
    """Builds the video graph. Output pad is [v]. facecam is (x, y, w, h) in source pixels.

    enhance "auto" cleans compression noise off a low-quality source before enlarging it, and sharpens whenever the
    picture is enlarged a lot. Only LGPL filters may appear here: the released app ships an LGPL FFmpeg, which has no
    boxblur, eq, hqdn3d or smartblur.

    zooms is {"game": [(a, b), ...], "cam": [...]} in output seconds, from effects.output_windows. The game zooms
    around the centre of the source frame, the webcam around the centre of its own box.

    cam_size, cam_zoom and game_zoom are the streamer's Webcam size, Webcam zoom and Game zoom
    (captions.cam_band, captions.zoom_box, captions.game_scaled). place puts the stacked webcam on "top" or at the
    "bottom". layout "float" lays the webcam over the full-screen game at float_size of the width, its middle at
    (cam_x, cam_y), framed in white (captions.float_rect). cam_px and cam_py move what the webcam shows,
    game_py moves the game up or down (pan moves it across).
    """
    out_w, out_h = out
    facecam = stacking_cam(facecam, size)
    layout = resolve(layout, facecam)
    zooms = zooms or {}
    head = ""
    if enhance == "auto" and min(size) < LOW_SOURCE:
        head, src = src + "atadenoise[clean];", "[clean]"
    tail = ",cas=strength=0.6" if enhance == "auto" and \
        enlargement(layout, size, out, facecam, cam_size, game_zoom) >= SHARPEN_FROM else ""
    if layout == "stack":
        cam_h = cam_band(facecam, out, cam_size)
        x, y, w, h = zoom_box(facecam, cam_zoom, size, cam_px, cam_py)
        game_h = out_h - cam_h
        fit = game_fit(size, (out_w, game_h), game_zoom, pan, out_w, game_py)
        cam_punch, cam = punch("[craw]", w, h, effects.ZOOM["cam"], zooms.get("cam"), "zc")
        game_punch, game = punch("[b]", size[0], size[1], effects.ZOOM["game"], zooms.get("game"), "zg")
        return head + (src + "split=2[a][b];[a]crop=%d:%d:%d:%d[craw];" % (w, h, x, y) + cam_punch + game_punch +
                       cam + "scale=%d:%d:force_original_aspect_ratio=increase:flags=lanczos,"
                       "crop=%d:%d:(iw-ow)*%.3f:(ih-oh)*%.3f[cam];"
                       % (out_w, cam_h, out_w, cam_h, (cam_px + 1) / 2, (cam_py + 1) / 2) +
                       game + fit +
                       ("[game][cam]" if place == "bottom" else "[cam][game]") +
                       "vstack=inputs=2,setsar=1%s[v]" % tail)
    if layout == "float":
        circle = False          # the round webcam was taken out; a saved "circle" shows as the framed box
        left, top, cw, ch = float_rect(facecam, out, float_size, cam_x, cam_y, circle, cam_zoom, size)
        x, y, w, h = zoom_box(facecam, cam_zoom, size, cam_px, cam_py)
        cam_punch, cam = punch("[craw]", w, h, effects.ZOOM["cam"], zooms.get("cam"), "zc")
        game_punch, game = punch("[b]", size[0], size[1], effects.ZOOM["game"], zooms.get("game"), "zg")
        return head + (src + "split=2[a][b];[a]crop=%d:%d:%d:%d[craw];" % (w, h, x, y) + cam_punch + game_punch +
                       cam + "scale=%d:%d:force_original_aspect_ratio=increase:flags=lanczos,"
                       "crop=%d:%d:(iw-ow)*%.3f:(ih-oh)*%.3f%s"
                       % (cw, ch, cw, ch, (cam_px + 1) / 2, (cam_py + 1) / 2, cam_frame(cw, ch, out_w)) +
                       game + game_fit(size, out, game_zoom, pan, out_w, game_py) +
                       "[game][cam]overlay=%d:%d,setsar=1%s[v]" % (left, top, tail))
    zoomed, src = punch(src, size[0], size[1], effects.ZOOM["game"], zooms.get("game"), "zg")
    head += zoomed
    if layout == "crop":
        return head + src + "scale=-2:%d:flags=lanczos,crop=%d:%d:(iw-%d)*%.3f:0,setsar=1%s[v]" % (
            out_h, out_w, out_h, out_w, (pan + 1) / 2, tail)
    return head + (src + "split=2[a][b];"
                   "[a]scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,gblur=sigma=%d,"
                   "colorchannelmixer=rr=0.8:gg=0.8:bb=0.8[bg];"
                   "[b]scale=%d:-2:flags=lanczos[fg];"
                   "[bg][fg]overlay=0:(H-h)/2,setsar=1%s[v]") % (
        out_w, out_h, out_w, out_h, round(24 * out_w / 1080), out_w, tail)


def popup_scale(at):
    """popups.scale_at as an FFmpeg expression of the frame time t, for a sticker that appears at `at` seconds."""
    u = "(t-%.3f)" % at
    return ("if(lt({u},{pop}),0.3+{rise}*{u},if(lt({u},{settle}),1.2-{fall}*({u}-{pop}),1+0.03*sin(12*({u}-{settle}))))"
            .format(u=u, pop=popup_fx.POP, settle=popup_fx.SETTLE, rise=(1.2 - .3) / popup_fx.POP,
                    fall=.2 / (popup_fx.SETTLE - popup_fx.POP)))


def popup_graph(stickers, first_input, out, stacked):
    """Lays each sticker over the picture ending in [v]. Returns (graph text that replaces the final [v], inputs)."""
    if not stickers:
        return "[v]", []
    k = out[0] / 1080
    cx, cy = (v * k for v in popup_fx.position(stacked))
    size = popup_fx.SIZE * k
    inputs, text, pad = [], "[pv0];", "[pv0]"
    for i, (at, end, kind, path) in enumerate(stickers):
        idx = first_input + i
        # A GIF plays its own animation from the moment of the kill, looping if it is shorter than the pop-up; a
        # still picture is held. -itsoffset starts the input at that moment and -t ends it with the pop-up, so a
        # sticker never runs on, and eof_action=pass lets the clip carry on after it.
        loop = ["-ignore_loop", "0"] if path.lower().endswith(".gif") else ["-loop", "1"]
        inputs += [*loop, "-t", "%.3f" % (end - at + .1), "-itsoffset", "%.3f" % at, "-i", path]
        width = "max(2,%.1f*%s)" % (size, popup_scale(at))
        text += ("[%d:v]format=rgba,scale=w='%s':h=-1:eval=frame,"
                 "fade=t=in:st=%.3f:d=%.2f:alpha=1,fade=t=out:st=%.3f:d=%.2f:alpha=1[ps%d];"
                 "%s[ps%d]overlay=x='%.1f-w/2':y='%.1f-h/2':eval=frame:eof_action=pass:enable='between(t,%.3f,%.3f)'%s;"
                 % (idx, width, at, popup_fx.FADE_IN, max(end - popup_fx.FADE_OUT, at), popup_fx.FADE_OUT, i,
                    pad, i, cx, cy, at, end, "[v]" if i == len(stickers) - 1 else "[pv%d]" % (i + 1)))
        pad = "[pv%d]" % (i + 1)
    return text[:-1], inputs


def sound_graph(sounds, first_input):
    """Mixes each sound in at its moment over the finished audio [am]. Returns (graph ending in [a], inputs)."""
    inputs, text, labels = [], "", []
    for i, (at, kind, path) in enumerate(sounds):
        idx = first_input + i
        inputs += ["-i", path]
        ms = int(round(at * 1000))
        text += ("[%d:a]aresample=48000,aformat=sample_rates=48000:channel_layouts=stereo,adelay=%d:all=1,"
                 "volume=%.2f[px%d];" % (idx, ms, popup_fx.VOLUME, i))
        labels.append("[px%d]" % i)
    text += "[am]%samix=inputs=%d:duration=first:dropout_transition=0:normalize=0[a]" % ("".join(labels),
                                                                                         len(labels) + 1)
    return text, inputs


def frame_rate(choice, source_fps):
    """The chosen rate, never above the source (copied frames add size, not smoothness) and never above 60."""
    source_fps = source_fps or 30
    wanted = MAX_FPS if choice in ("source", "", None) else int(choice)
    return round(min(wanted, source_fps, MAX_FPS), 3)


def join_parts(clip, kind, track=0):
    """Graph that keeps only the uncut parts. Times are relative to the input, which already starts at the clip start.

    Returns (graph text ending in a ';' or empty, the pad to read from).
    """
    keep = clip_edit.keep_ranges(clip)
    source = "[0:v]" if kind == "v" else "[0:a:%d]" % track
    if len(keep) == 1:
        return "", source
    trim, stamp, name = ("trim", "setpts", "p") if kind == "v" else ("atrim", "asetpts", "q")
    parts = []
    split = "split" if kind == "v" else "asplit"
    labels = "".join("[%s%ds]" % (name, i) for i in range(len(keep)))
    text = "%s%s=%d%s;" % (source, split, len(keep), labels)
    for i, (a, b) in enumerate(keep):
        text += "[%s%ds]%s=start=%.3f:end=%.3f,%s=PTS-STARTPTS[%s%d];" % (
            name, i, trim, a - clip["start"], b - clip["start"], stamp, name, i)
        parts.append("[%s%d]" % (name, i))
    media = "v=1:a=0" if kind == "v" else "v=0:a=1"
    return text + "%sconcat=n=%d:%s[%sall];" % ("".join(parts), len(keep), media, name), "[%sall]" % name


def audio_filters(clip, measured=None):
    """Mute and the user's gain, then loudness, so nothing the user does can make it clip. Fades go last to stay clean."""
    e = clip_edit.settings(clip)
    keep = clip_edit.keep_ranges(clip)
    steps = []
    for a, b in clip_edit.merge(e["mute"]):
        lo, hi = clip_edit.to_output(max(a, keep[0][0]), keep), clip_edit.to_output(min(b, keep[-1][1]), keep)
        if lo is not None and hi is not None and hi > lo:
            steps.append("volume=0:enable='between(t,%.3f,%.3f)'" % (lo, hi))
    if e["gain_db"] and not e["auto_loud"]:
        steps.append("volume=%.2fdB" % e["gain_db"])
    if e["auto_loud"]:
        target = clip_edit.TARGET_LUFS + e["gain_db"]
        loud = "loudnorm=I=%.1f:TP=%.1f:LRA=11" % (max(min(target, -5.0), -40.0), clip_edit.TRUE_PEAK)
        if measured:
            loud += (":measured_I=%s:measured_TP=%s:measured_LRA=%s:measured_thresh=%s:offset=%s:linear=true"
                     % (measured["input_i"], measured["input_tp"], measured["input_lra"], measured["input_thresh"],
                        measured["target_offset"]))
        else:
            loud += ":print_format=json"
        steps.append(loud)
    steps.append("aresample=48000")
    total = clip_edit.length(clip)
    if e["fade_in"] > 0:
        steps.append("afade=t=in:st=0:d=%.2f" % e["fade_in"])
    if e["fade_out"] > 0:
        steps.append("afade=t=out:st=%.2f:d=%.2f" % (max(total - e["fade_out"], 0), e["fade_out"]))
    return ",".join(steps)


def measure_loudness(source, clip, track=0):
    """First half of two-pass loudness: an audio-only read of the clip. Linear gain keeps the voice sounding natural."""
    joined, pad = join_parts(clip, "a", track)
    graph = joined + pad + audio_filters(clip) + "[a]"
    cmd = [tool("ffmpeg"), "-hide_banner", "-nostats", "-ss", "%.3f" % clip["start"],
           "-t", "%.3f" % (clip["end"] - clip["start"]), *input_args(source), "-vn", "-filter_complex", graph,
           "-map", "[a]", "-f", "null", "-"]
    out = subprocess.run(cmd, capture_output=True, text=True, errors="replace", creationflags=HIDE)
    found = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", out.stderr)
    if not found:
        return None
    values = json.loads(found.group(0))
    return values if values["input_i"] not in ("-inf", "inf") else None


def build_command(source, clip, size, out_path, ass_path=None, facecam=None, encoder=None, track=0, audio=True,
                  measured=None, out=(1080, 1920), fps=30, enhance="off", stickers=(), sounds=()):
    """stickers: [(start, end, kind)] and sounds: [(start, kind)] in finished-clip seconds, from popups."""
    joined, pad = join_parts(clip, "v")
    e = clip_edit.settings(clip)
    layout = clip.get("layout", "auto")
    resolved = resolve(layout, stacking_cam(facecam, size))
    zooms = effects.output_windows(clip, resolved)
    graph = joined + layout_filter(layout, size, facecam, pad, e["pan"], out, enhance, zooms, e["cam_size"],
                                   e["cam_zoom"], e["game_zoom"], e["cam_place"], e["cam_shape"], e["float_size"],
                                   e["cam_x"], e["cam_y"], e["cam_px"], e["cam_py"], e["game_py"])
    extra = []
    if stickers:
        laid, extra = popup_graph(list(stickers), 1, out, seam(resolved, facecam, size, e["cam_size"],
                                                               e["cam_place"], e))
        graph = graph[:-3] + laid
    if ass_path:
        graph = graph[:-3] + ",subtitles='%s'[v]" % filter_path(ass_path)
    maps = ["-map", "[v]"]
    if audio:
        joined, pad = join_parts(clip, "a", track)
        if sounds:
            mixed, more = sound_graph(list(sounds), 1 + len(stickers))
            graph += (";" + joined + pad + audio_filters(clip, measured) +
                      ",aformat=sample_rates=48000:channel_layouts=stereo[am];" + mixed)
            extra += more
        else:
            graph += ";" + joined + pad + audio_filters(clip, measured) + "[a]"
        maps += ["-map", "[a]"]
    name, args = encoder or pick_encoder()
    if name == "libopenh264":         # the only encoder with a fixed bitrate, so it grows with size and frame rate
        args = ["-b:v", "%dk" % (8000 * out[0] * out[1] / (1080 * 1920) * (1.5 if fps > 30 else 1))]
    return [tool("ffmpeg"), "-v", "error", "-y", "-progress", "pipe:1", "-nostats",
            "-ss", "%.3f" % clip["start"], "-t", "%.3f" % (clip["end"] - clip["start"]), *input_args(source),
            *extra, "-filter_complex", graph, *maps,
            "-c:v", name, *args, "-pix_fmt", "yuv420p", "-r", "%g" % fps,
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out_path]


def export_clip(source, clip, size, folder, facecam=None, on_progress=None, audio=True, out=(1080, 1920), fps=30,
                enhance="off", caption_default=None, game=""):
    """Writes to a temporary name first, so a crash can never leave a broken file that looks finished."""
    base = clean_name(clip.get("title") or "clip %d" % clip.get("rank", 1))
    final = os.path.join(folder, base + ".mp4")
    n = 2
    while os.path.exists(final):
        final = os.path.join(folder, "%s (%d).mp4" % (base, n))
        n += 1
    partial = final + ".part.mp4"
    length = clip_edit.length(clip)
    e = clip_edit.settings(clip)
    report = on_progress or (lambda value, note="": None)
    with tempfile.TemporaryDirectory(prefix="clipstudio") as tmp:
        share = 0.0                     # the part of the progress bar the AI upscaler uses
        if enhance == "ai":
            enhance = "auto"            # the fast filters still tidy up whatever the AI leaves
            scale = upscale.scale_for(size, enlargement(clip.get("layout", "auto"), size, out, facecam,
                                                        e["cam_size"], e["game_zoom"]))
            if scale:
                share = 0.8
                upscale.install(lambda v: report(0.0, "Getting the AI upscaler (one time, 45 MB) %d%%" % (v * 100)))
                source = upscale.upscale(source, clip["start"], clip["end"], fps, scale, size, tmp,
                                         lambda v: report(v * share, "AI upscaling %dx" % scale))
                clip = clip_edit.shifted(clip, clip["start"])
                size = (size[0] * scale, size[1] * scale)
                facecam = tuple(v * scale for v in facecam) if facecam else None
        measured = measure_loudness(source, clip) if audio and e["auto_loud"] else None
        ass = None
        marks = effects.tally(clip, games.key_of(game))
        if clip.get("words") or e["hook"].strip() or marks:
            ass = os.path.join(tmp, "captions.ass")
            stacked = seam(resolve(clip.get("layout", "auto"), stacking_cam(facecam, size)), facecam, size,
                           e["cam_size"], e["cam_place"], e)
            with open(ass, "w", encoding="utf-8") as f:
                f.write(build_ass(clip_edit.retime_words(clip), 0.0, length,
                                  style_of(clip.get("edit"), caption_default), hook=e["hook"], tally=marks,
                                  stacked=stacked))
        cmd = build_command(source, clip, size, partial, ass, facecam, audio=audio, measured=measured, out=out,
                            fps=fps, enhance=enhance, stickers=popup_fx.stickers(clip), sounds=popup_fx.sounds(clip))
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace",
                                creationflags=HIDE)
        for line in proc.stdout:
            if line.startswith("out_time_us="):
                value = line.split("=", 1)[1].strip()
                if value.isdigit():
                    report(share + (1 - share) * min(int(value) / 1e6 / max(length, 0.1), 1.0), "Exporting")
        err = proc.stderr.read()
        proc.wait()
    if proc.returncode:
        if os.path.exists(partial):
            os.remove(partial)
        raise RuntimeError("Export failed: " + err.strip()[-300:])
    os.replace(partial, final)
    return final
