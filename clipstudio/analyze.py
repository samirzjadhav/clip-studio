"""The post-stream pipeline. Three passes make it fast on any PC:

1. Audio, chat and hotkeys rank the whole stream in about the time FFmpeg takes to read the audio. Sound tagging rides
   along on that same read and finds laughter and gunfire.
2. The game picture is found inside the recording (a vertical stream stacks the webcam over a cropped game), and
   its keyframes are read for Valorant's own scoreboard, which is how kills and deaths are found. Every kill is then
   checked for being the streamer's own. Other games use the kill notice they were taught (teach.py).
3. Speech recognition then runs on the best clips first, so the review desk opens quickly. Every other moment found
   is saved as a clip too, and a separate background job captions those one by one afterwards.
"""
import json
import os
import shutil

import numpy as np

from . import detect, games, hud, media, sharp, teach, view
from . import edit as clip_edit
from .paths import clip_thumb, session_thumb, signals_file, words_file
from .settings import Settings

WINDOW_PAD = 10         # extra audio around a candidate, so the transcript can find where the thought began
ALL_MOMENTS = 250       # a sanity cap on clips per stream: every kill round and every death is a clip now
SAVED_LANES = ("laugh", "gun", "boom", "shout", "cheer")     # sound lanes kept for jobs that run later
OUTSIDE_GAME = .5        # a laugh in a lobby or menu ranks this much lower than one in the game


def make_previews(source, sid, picks, report):
    for i, pick in enumerate(picks):
        report("Making previews", i / max(len(picks), 1))
        media.frame_png(source, pick["peak"], clip_thumb(sid, pick["peak"]), 480)
    if picks:
        try:
            shutil.copyfile(clip_thumb(sid, picks[0]["peak"]), session_thumb(sid))
        except OSError:
            pass


def make_tagger(duration):
    """Sound tagging is a bonus: without it, or offline on the first run, analysis still finishes."""
    try:
        from .sound import Tagger
        return Tagger(duration)
    except Exception:
        return None


def game_view(library, sid, source, info):
    """Where the game is in this recording, found once and remembered. Returns (area, layout, ffmpeg filter).

    view.stride(area, size) says how blurry that picture is once enlarged, for the HUD reader."""
    size = (info["width"], info["height"])
    session = library.session(sid)
    area = view.parse(session["view"])
    layout = "remembered"
    if not area:
        area, layout = view.find_game_area(source, size, info["duration"])
        library.update_session(sid, view="%d,%d,%d,%d" % area)
    return area, layout, view.game_filter(area, size)


def find_webcam(library, sid, source, info, report=lambda stage, value: None):
    """Marks the streamer's webcam by itself, so clips stack it over the game with no box drawn by hand. A box the
    user drew (or "none", for no webcam) is never replaced, and a vertical recording is used whole anyway."""
    session = library.session(sid)
    if session["facecam"] or info["height"] > info["width"]:
        return
    report("Finding your webcam", 0.0)
    try:
        from . import facefind
        box, timeline = facefind.find_webcams(source, info["duration"], (info["width"], info["height"]))
    except Exception:           # no OpenCV, or a recording it cannot read: the box can still be drawn by hand
        return
    if box:
        facefind.save_timeline(sid, box, timeline)
        library.update_session(sid, facecam="%d,%d,%d,%d" % box)


def which_game(settings, session):
    """The stream's own game if it has one, then a game the title names, then the main game in Settings, then a
    stream that is not a game ("podcast", "just chatting") named in the title.

    A title like "chill stream" is not enough to stop reading the main game's HUD: run() falls back to the title's
    kind of stream only when the HUD is not on screen."""
    named = games.guess(session["name"])
    return (games.key_of(session["game"]) or (named if games.is_game(named) else "")
            or games.key_of(settings.get("game")) or named)


def read_game(source, info, report, vf="scale=1920:1080", k=1):
    """Valorant's HUD through the game picture. Returns (game or None, a sentence on what was seen).

    k: view.stride, so a 360p or 720p download is read as well as a 1080p recording."""
    try:
        times, slots, strips = hud.scan(source, info["duration"], lambda v: report("Reading the game", v), vf, k)
    except (OSError, ValueError, RuntimeError) as e:
        return None, "The video could not be read for the game: %s" % str(e)[:80]
    game = hud.read_game(times, slots, strips)
    return game, ("Followed %d rounds" % game["rounds"]) if game else hud.diagnose(times, slots)


def credit_kills(source, game, lanes, vf, report):
    """Looks at every kill for the streamer's own skull banner. Returns (own [(t, round)], team bursts)."""
    events = detect.located(game, lanes)
    deaths = {e["round"]: e["from"] for e in events if e["kind"] == "you_down"}
    groups = detect.bursts(events)

    def look(burst):
        # The banner shows somewhere between the keyframe before the drop and the one after it. Streams cut with
        # sparse keyframes (YouTube downloads: one every 5 s) need the whole gap, not a fixed few seconds.
        start = min(min(e["from"] for e in burst), burst[0]["at"]) - 1.5
        return hud.own_kills(source, start, max(burst[-1]["t"], burst[-1]["at"]) + 2.5, vf)

    own, team = [], []
    for i, (burst, seen) in enumerate(zip(groups, parallel(look, groups))):
        report("Checking kills", i / max(len(groups), 1))
        times = detect.mine(seen, deaths.get(burst[0]["round"]))
        own += [(t, burst[0]["round"]) for t in times]
        if not times:
            team.append(burst)
    return own, team


def parallel(fn, items):
    """fn over items, a few at a time and in order. Each call mostly waits on its own FFmpeg process, so a few run
    side by side; more would only fight the rest of the PC for the CPU."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=max(min((os.cpu_count() or 4) // 3, 4), 1)) as pool:
        yield from pool.map(fn, items)


def load_lanes(sid):
    """The sound lanes saved by analysis, for jobs that run later. Missing lanes read as silence."""
    try:
        with np.load(signals_file(sid)) as z:
            lanes = {k: z[k].astype(np.float32) for k in SAVED_LANES if k in z.files}
    except (OSError, ValueError):
        return None
    if not lanes:
        return None
    n = max(v.size for v in lanes.values())
    for k in SAVED_LANES:
        lanes.setdefault(k, np.zeros(n, dtype=np.float32))
    return lanes


def other_view(source):
    """The game filter for a recording outside this job's stream, found from the recording itself."""
    try:
        info = media.probe(source)
    except (OSError, RuntimeError, ValueError):
        return "scale=1920:1080"
    size = (info["width"], info["height"])
    return view.game_filter(view.find_game_area(source, size, info["duration"])[0], size)


def find_taught_kills(library, sid, report=lambda stage, value: None):
    """Teach a kill: learns from every kill marked for this stream's game, then finds them all in this stream.

    Returns (kills found, clips added, what was learned).
    """
    session = library.session(sid)
    key = games.key_of(session["game"])
    if not key:
        raise ValueError("Choose this stream's game in the review desk first.")
    source = session["source"]
    info = media.probe(source)
    _, _, vf = game_view(library, sid, source, info)
    marked = teach.examples(key)
    for e in marked:            # kills marked before a stream's game area was known
        if not e.get("view"):
            e["view"] = vf if e["source"] == source else other_view(e["source"])
    here = [e["t"] for e in marked if e["source"] == source]
    report("Learning your kill", 0.0)
    pos, after, before, negatives = teach.gather(marked, (source, vf, info["duration"], here),
                                                 lambda v: report("Learning your kill", v))
    model, message = teach.learn(pos, after, before, negatives, key)
    if model is None:
        raise ValueError(message)
    teach.save(key, model)
    lanes = load_lanes(sid)
    spans = teach.windows(lanes["gun"] if lanes else None, info["duration"])
    kills = teach.scan(source, vf, model, spans, lambda v: report("Finding every kill", v))
    moments = detect.fight_moments(kills, lanes, info["duration"], key)
    added = library.add_kill_clips(sid, moments)
    make_previews(source, sid, moments, report)
    seen = json.loads(session["report"] or "{}")
    seen.update(reader="taught", kills=len(kills), why="")
    library.update_session(sid, report=json.dumps(seen))
    return len(kills), added, message


def placeholder(pick):
    """A title for a clip that has no transcript yet. The transcript replaces it later."""
    return {"kills": "Kill", "deaths": "Death reaction", "funny": "Funny moment",
            "marked": "Marked moment"}.get((pick.get("tags") or ["hype"])[0], "Hype moment")


def caption(model, source, pick, settings, language, game="", refine=True, keep_title=True, sid=None,
            separate=None):
    """Speech recognition for one clip. refine=False keeps the clip's edges, for clips the user already changed.

    A title from the game (Kill, Death reaction) or from the user stays; otherwise the words spoken at the peak become
    the title.
    """
    from .transcribe import caption_setup, game_hint, transcribe_window, transcript_for
    mode = settings.get("caption_mode")
    separate = caption_setup(settings)[1] if separate is None else separate
    start = max(pick["start"] - WINDOW_PAD, 0.0)
    length = pick["end"] - start + WINDOW_PAD
    roman, task = bool(settings.get("roman_script")), "translate" if mode == "english" else "transcribe"
    # With the stream known, speech another clip already needed is reused instead of recognised again.
    cuts = (pick.get("edit") or {}).get("cuts")
    windows = [(max(a - 2, 0.0), b - a + 4) for a, b in clip_edit.keep_ranges(pick)] if cuts else [(start, length)]
    words = []
    for at, span in windows:        # a montage keeps a few seconds here and there of a long fight: only those are read
        if sid is not None:
            heard, _ = transcript_for(sid, model, language, roman, task, separate).get(
                model, source, at, span, language, roman, task=task, hotwords=game_hint(game, language, mode))
        else:
            heard, _ = transcribe_window(model, source, at, span, language, roman, task=task,
                                         hotwords=game_hint(game, language, mode), separate=separate)
        words += [w for w in heard if not words or w["s"] > words[-1]["s"]]
    if mode != "english":
        from .transcribe import names
        try:
            words = names(model, source, words, games.key_of(game), separate=separate)
        except Exception:
            pass                # a name left as heard is better than no captions
    refine = refine and not (pick.get("edit") or {}).get("cuts")       # cuts only fit the clip's own edges
    out = detect.refine_with_words(pick, words) if refine else dict(pick)
    out["words"] = [w for w in words if w["e"] > out["start"] and w["s"] < out["end"]]
    for tag, why in detect.speech_tags(out, out["words"]):
        out["tags"] = list(out.get("tags") or []) + [tag]
        out["reasons"] = list(out.get("reasons") or []) + [why]
    own = pick.get("title") if keep_title else ""
    out["title"] = own or detect.title_from(words, pick["peak"]) or placeholder(pick)
    out["captioned"] = True
    if sid is not None and settings.get("auto_tighten") and not cuts and refine:
        out = tightened(out, sid, game)
    return out


_context = {}


def tightened(clip, sid, game=""):
    """The clip with its dead air cut out (tighten.py), what counts as dead air set by the game's genre."""
    from . import tighten
    if sid not in _context:
        _context.clear()
        _context[sid] = tighten.context(sid) + (tighten.picture(sid),)
    lanes, loud, screens = _context[sid][:3]
    cuts = tighten.cuts_for(clip, clip.get("words") or [], tighten.genre(games.key_of(game)), lanes, loud, screens,
                            _context[sid][3])
    if not cuts:
        return clip
    edit = dict(clip.get("edit") or {})
    edit["cuts"] = clip_edit.merge(list(edit.get("cuts") or []) + cuts)
    return dict(clip, edit=edit)


QUICK = "quick"         # captioned by the background pass at Standard; an export upgrades it first
AGAIN = "again"         # Caption again: waits for the best quality


def caption_stored(library, sid, cid, model, settings, separate=None, mark="1"):
    """Captions one saved clip. Edges move only for clips nobody has touched yet.

    mark is what the clip's captioned field becomes: "1" for the best quality the settings ask for, "quick" for the
    background pass's Standard words, which an export replaces with the best ones first."""
    session, clip = library.session(sid), library.clip(cid)
    if clip is None:
        return                  # removed while it waited
    untouched = clip["state"] == "new" and not clip["edit"]
    # The placeholder only stood in for a transcript; a game title (Kill) or one the user typed is kept.
    keep = clip["title"] != placeholder(clip) or (clip["tags"] or [""])[0] in ("kills", "deaths")
    done = caption(model, session["source"], clip, settings, settings.get("language") or session["language"] or None,
                   session["game"], refine=untouched, keep_title=keep, sid=sid, separate=separate)
    if getattr(model, "fell_back", False):
        mark = QUICK            # the AI could not answer: local words for now, the AI tries again at export
    fields = {"words": done["words"], "title": done["title"], "captioned": mark, "tags": json.dumps(done["tags"])}
    if done["reasons"] != clip["reasons"]:
        fields["reasons"] = json.dumps(done["reasons"])
    if untouched:
        fields.update(start=done["start"], end=done["end"], score=done["score"], reasons=json.dumps(done["reasons"]))
        if (done.get("edit") or {}).get("cuts"):
            fields["edit"] = done["edit"]           # the dead air taken out as it was captioned
    library.update_clip(cid, **fields)


def prefetch_ai(library, sid, model, settings, clips):
    """Reads the speech of the next few clips with one AI request, so captioning them makes no request of its own.
    The words go into the stream's transcript, where caption() finds them. Nothing happens when the model is not the
    AI, or only one clip is left (caption() reads it as usual)."""
    from . import aicaption
    from .transcribe import AIModel, transcript_for
    if not isinstance(model, AIModel) or not model.key:
        return 0
    session = library.session(sid)
    language = settings.get("language") or session["language"] or None
    roman = bool(settings.get("roman_script"))
    task = "translate" if settings.get("caption_mode") == "english" else "transcribe"
    transcript = transcript_for(sid, model, language, roman, task)
    reads = []
    for clip in clips:
        start = max(clip["start"] - WINDOW_PAD, 0.0)
        reads += transcript.pieces(start, clip["end"] - start + WINDOW_PAD, [[c, d] for c, d, _, _ in reads])
        if len(reads) >= aicaption.BATCH or sum(r[3] for r in reads) >= aicaption.BATCH_SECONDS:
            break
    reads = reads[:aicaption.BATCH]
    if len(reads) < 2:
        return 0
    try:
        heard = aicaption.transcribe_many(model.key, session["source"], [(lo, n) for _, _, lo, n in reads],
                                          language, roman, 0, task, session["game"] or "")
    except Exception as e:
        aicaption.last_error = str(e)[:200]
        return 0                # each clip then tries on its own, falling back to the backup
    for (c, d, _, _), words in zip(reads, heard):
        if words is not None:           # None: the AI skipped it twice; the clip asks on its own later
            transcript.keep(c, d, words)
    transcript.save()
    return len(reads)


def caption_rest(library, sid, settings=None, report=lambda stage, value, note="": None):
    """The background pass: captions every clip analysis saved without a transcript, best first.

    Clips marked by Caption again get the best quality; the rest get the background quality (transcribe.caption_setup).
    """
    settings = settings or Settings()
    waiting = library.uncaptioned(sid)
    if not waiting:
        return 0
    from .transcribe import caption_setup, load_model, model_for
    best, quick = caption_setup(settings), caption_setup(settings, background=True)
    models = {}

    def model_of(setup):
        name = model_for(setup[0], settings.get("caption_mode"))
        if name not in models:
            report("Captioning more clips", 0.0, "Loading the speech model")
            models[name] = load_model(name)
        return models[name]

    # The list is read again before every clip: a clip marked by Caption again while this pass runs goes next,
    # instead of waiting for (or being missed by) a pass that started before it was asked for.
    done, total = 0, len(waiting)
    while waiting:
        sharp.switch_if_ready(library, sid)     # between two clips: this pass holds the stream for hours
        clip = next((c for c in waiting if c["captioned"] == AGAIN), waiting[0])
        setup = best if clip["captioned"] == AGAIN else quick
        ahead = [clip] + [c for c in waiting if c["id"] != clip["id"] and
                          (best if c["captioned"] == AGAIN else quick) == setup]
        prefetch_ai(library, sid, model_of(setup), settings, ahead)
        caption_stored(library, sid, clip["id"], model_of(setup), settings, separate=setup[1],
                       mark="1" if setup == best else QUICK)
        done += 1
        waiting = library.uncaptioned(sid)
        total = max(total, done + len(waiting))
        report("Captioning more clips", done / total, "%d of %d" % (done, total))
    return done


def picture_lanes(library, sid, session, info, area, vf, report=lambda stage, value: None):
    """Per second, how much the game picture moves and how new it looks (editor/signals.py's measures), from the
    small reader copy with the webcam left out. None when it cannot be read: analysis carries on by sound."""
    from concurrent.futures import ThreadPoolExecutor
    from . import screen
    from .editor import signals
    from .worker import parse_facecam
    try:
        cam = parse_facecam(library.session(sid)["facecam"])
        read, read_vf, read_cam, read_area = reader_view(session, info, area, cam) or (session["source"], vf, cam,
                                                                                       area)
        mask = screen.webcam_mask(read_cam, read_area)
        n = int(np.ceil(info["duration"]))
        motion, newness = np.zeros(n), np.zeros(n)
        pieces = signals.chunks(info["duration"])

        def one(piece):
            a, b = piece
            start = max(a - signals.LOOK_BACK[1], 0.0)
            samples = signals.read_frames(read, start, b - start, read_vf)
            if len(samples) < 3:
                return a, None, None
            times = np.array([t for t, _ in samples])
            gray = np.array([f.astype(np.float32) @ np.array([.299, .587, .114], np.float32) for _, f in samples])
            m, v = signals.activity(times, gray, mask, a, b)
            return a, m, v
        report("Watching the picture", 0.0)
        with ThreadPoolExecutor(max_workers=max(min((os.cpu_count() or 4) // 3, 3), 1)) as pool:
            for i, (a, m, v) in enumerate(pool.map(one, pieces)):
                if m is not None:
                    s = int(a)
                    motion[s:s + len(m)] = m[:n - s]
                    newness[s:s + len(v)] = v[:n - s]
                report("Watching the picture", (i + 1) / len(pieces))
        return {"motion": motion, "newness": newness}
    except Exception:
        return None


def reader_view(session, info, area, cam):
    """(path, view filter, webcam, game area) of the stream's small reader copy, scaled to it, or None when there is
    none or it is not the same stream (another length)."""
    path = session["reader"] if "reader" in session.keys() else ""
    if not path or not os.path.isfile(path):
        return None
    try:
        small = media.probe(path)
    except (OSError, RuntimeError, ValueError):
        return None
    if abs(small["duration"] - info["duration"]) > 3 or not small["width"]:
        return None
    k = small["width"] / info["width"]

    def scaled(box):
        return tuple(int(round(v * k)) for v in box) if box else box
    small_area = scaled(area)
    return path, view.game_filter(small_area, (small["width"], small["height"])), scaled(cam), small_area


def wanted(settings):
    return {name: int(settings.get("want_" + name)) / 100 for name in ("funny", "kills", "deaths", "hype")}


def run(library, sid, settings=None, report=lambda stage, value: None, model=None):
    settings = settings or Settings()
    session = library.session(sid)
    source = session["source"]
    library.update_session(sid, status="analyzing", error="")
    try:
        os.remove(words_file(sid))      # a new analysis may use other settings: speech is read fresh
    except OSError:
        pass
    for kind in (".studio.json", ".ai.json"):
        try:
            os.remove(words_file(sid)[:-len(".json")] + kind)
        except OSError:
            pass
    info = media.probe(source)
    library.update_session(sid, duration=info["duration"])

    report("Reading audio", 0.0)
    tagger = make_tagger(info["duration"])
    loud = media.loudness_per_second(source, on_progress=lambda v: report("Reading audio", v), total=info["duration"],
                                     tap=tagger.feed if tagger else None)
    lanes = tagger.finish() if tagger else None
    key = which_game(settings, session)

    def sharp_now():
        """Kill banners and the round bar are small: they are read from the 1440p copy, never the quick 360p one
        (sharp.py). Waits for it (downloading it here if nothing else is) and moves this analysis onto it."""
        nonlocal session, source, info, area, layout, vf
        if not sharp.pending(sid):
            return
        session = sharp.wait(library, sid, lambda v, note="": report("Waiting for the 1440p copy", v), held=True)
        source = session["source"]
        info = media.probe(source)
        area, layout, vf = game_view(library, sid, source, info)

    if key == "valorant":
        sharp_now()
    area, layout, vf = game_view(library, sid, source, info)
    find_webcam(library, sid, source, info, report)
    seen = {"layout": layout, "area": list(area), "game": games.name_of(key), "reader": "", "why": ""}
    game = None
    if key in ("", "valorant"):
        game, seen["why"] = read_game(source, info, report, vf, view.stride(area, (info["width"], info["height"])))
        if game:
            key = "valorant"
            seen["reader"] = "valorant"
        elif not games.key_of(session["game"]) and games.guess(session["name"]) in games.GAMES:
            key = games.guess(session["name"])      # no Valorant HUD, and the title says a podcast, IRL...
            seen["game"] = games.name_of(key)
    picture = picture_lanes(library, sid, session, info, area, vf, report)
    report("Finding moments", 0.5)
    parts = detect.score_moments(loud, library.chat(sid), library.markers(sid), info["duration"],
                                 lag=session["chat_lag"], lanes=lanes, picture=picture)
    first = int(settings.get("max_clips"))
    picks = detect.pick_moments(parts, info["duration"], ALL_MOMENTS, int(settings.get("clip_length")))
    # Lobbies, agent select, loading screens and the buy phase can be loud, but nobody wants a clip of them. In a
    # shooter the game is on where there is gunfire; the HUD, when it can be read, also says when a round is on.
    before = len(picks)
    if game:
        picks = [p for p in picks if p["score"] >= 100 or (hud.is_live(game, p["peak"]) and
                                                           detect.in_action(lanes, p["peak"]))]
    elif games.GAMES.get(key, {}).get("kind") == "shooter":
        picks = [p for p in picks if p["score"] >= 100 or detect.in_action(lanes, p["peak"])]
    seen["not_in_game"] = before - len(picks)
    moments = list(picks)
    if lanes:
        laughs = detect.laugh_moments(lanes, info["duration"])
        shooter = games.GAMES.get(key, {}).get("kind") == "shooter"
        for m in laughs:    # a laugh in the lobby can still be funny, so it stays, below the moments in the game
            outside = (not hud.is_live(game, m["peak"])) if game else (shooter and not detect.in_action(lanes, m["peak"]))
            if outside:
                m["score"] *= OUTSIDE_GAME
                m["reasons"] = m["reasons"] + ["Outside a round"]
        moments += laughs
    lesson = teach.load(key) if key and not game else None
    if game or key == "valorant" or lesson is not None:
        sharp_now()
    if game:
        own, team = credit_kills(source, game, lanes, vf, report)
        # Kills the top bar never saw (Team Deathmatch, a kill just before dying): the banner is swept over all gunfire.
        spans = teach.windows(lanes["gun"] if lanes else None, info["duration"])
        swept, helped = hud.banner_marks(source, spans, vf, lambda v: report("Finding your kills", v))
        extra = detect.banner_only(swept, game, own)
        assists = detect.banner_only(helped, game, own + extra)     # never on a kill of theirs; not while spectating
        for e in game["events"]:        # the stream's timeline pins only the streamer's own kills
            if e["kind"] == "enemy_down":
                e["mine"] = any(r == e["round"] and e["from"] - 1.5 <= t <= e["t"] + 2.5 for t, r in own)
        moments += detect.game_moments(game, lanes, info["duration"], own + extra, team, key, assists)
        game["events"] += [{"t": t, "kind": "own_kill", "round": r} for t, r in extra]   # a pin on the timeline
        for t, r in assists:            # the assist's pin sits on the enemy it was for, or on its own
            down = [e for e in game["events"] if e["kind"] == "enemy_down" and not e.get("mine") and
                    e["round"] == r and e["from"] - 1.5 <= t <= e["t"] + 2.5]
            if down:
                down[0]["assist"] = True
            else:
                game["events"].append({"t": t, "kind": "own_assist", "round": r})
        kinds = [e["kind"] for e in game["events"]]
        seen.update(rounds=game["rounds"], kills=len(own) + len(extra), assists=len(assists),
                    team_kills=kinds.count("enemy_down") - len(own),
                    deaths=kinds.count("you_down"), clutches=kinds.count("clutch"))
    elif key == "valorant":
        # The top bar is out of the picture, but the kill banner is in the middle of every layout.
        spans = teach.windows(lanes["gun"] if lanes else None, info["duration"])
        kills, helped = hud.banner_marks(source, spans, vf, lambda v: report("Finding your kills", v))
        moments += detect.fight_moments(kills, lanes, info["duration"], key)
        helped = [t for t in helped if not any(abs(t - k) < detect.SAME_KILL for k in kills)]
        moments += [detect.assist_moment(t, lanes, info["duration"]) for t in helped]
        seen.update(reader="banner", kills=len(kills), assists=len(helped))
    elif lesson is not None:
        spans = teach.windows(lanes["gun"] if lanes else None, info["duration"])
        kills = teach.scan(source, vf, lesson, spans, lambda v: report("Finding your kills", v))
        moments += detect.fight_moments(kills, lanes, info["duration"], key)
        seen.update(reader="taught", kills=len(kills), why="")
    elif key and not games.taught(key):
        seen.update(reader="none", why=games.no_notice(key))
    elif key and key != "valorant":
        word = games.notice_word(key)
        seen["why"] = ("%s is read from a %s notice you teach it once: pause on two of them in the review desk and "
                       "press This frame shows my %s." % (games.name_of(key), word, word))
    screens = None
    if not game and key != "valorant" and games.reads_screen(key):
        # Death screens and boss health bars: souls-likes and most action and story games show both.
        from . import screen
        from .worker import parse_facecam
        cam = parse_facecam(library.session(sid)["facecam"])
        read, read_vf, read_cam, read_area = reader_view(session, info, area, cam) or (source, vf, cam, area)
        screens = screen.scan(read, info["duration"], read_vf, read_cam, read_area,
                              lambda v: report("Reading the screen", v))
        if screens is not None:
            found, counts = detect.screen_moments(screens, lanes, info["duration"], key)
            moments += found
            seen.update(screen=counts)
    moments += detect.genre_moments(games.genre_of(key), loud, lanes, info["duration"])
    weights = games.genre_weights(key, wanted(settings))
    picks = detect.select(moments, first, weights)          # the best, with a mix of kinds: captioned now
    rest = [m for m in detect.select(moments, ALL_MOMENTS, weights)
            if not any(detect.overlaps(m, p) for p in picks)]   # every other moment: captioned in the background
    library.update_session(sid, chat_lag=parts["lag"], game=games.name_of(key), report=json.dumps(seen))
    saved = {k: v.astype(np.float16) for k, v in (lanes or {}).items() if k in SAVED_LANES}
    seen_picture = {k: np.asarray(v, dtype=np.float16) for k, v in (picture or {}).items()}
    np.savez_compressed(signals_file(sid), curve=parts["curve"].astype(np.float16), loud=loud.astype(np.float16),
                        events=json.dumps(game["events"] if game else []), **saved, **seen_picture,
                        **{"screen_" + k: v.astype(np.float32) for k, v in (screens or {}).items()})

    report("Loading speech model", 0.0)
    mode = settings.get("caption_mode")
    if model is None and picks:
        from .transcribe import caption_setup, load_model, model_for
        model = load_model(model_for(caption_setup(settings)[0], mode))
    language = settings.get("language") or None
    if model is not False and picks and not language:
        report("Finding the language", 0.0)
        from .transcribe import stream_language
        language = stream_language(source, picks)
    done = []
    for i, pick in enumerate(picks):
        report("Writing captions", i / max(len(picks), 1))
        done.append(caption(model, source, pick, settings, language, games.name_of(key), sid=sid)
                    if model is not False else pick)
    done += [dict(m, title=m.get("title") or placeholder(m), captioned=False) for m in rest]
    done.sort(key=lambda p: p["score"], reverse=True)
    library.replace_clips(sid, done)
    make_previews(source, sid, done, report)
    library.update_session(sid, status="ready", language=language or "")
    library.purge_old_chat()
    report("Done", 1.0)
    return done
