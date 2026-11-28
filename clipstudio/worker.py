"""Heavy work runs here, in its own low-priority process, so a native crash cannot take the app down.

The app starts `main.py --worker analyze <session>` or `--worker export <clip>` and reads JSON lines from stdout.
"""
import json
import os
import sys

from . import analyze, fetch, render, sharp
from .db import Library
from .paths import data_dir, downloads_dir, exports_dir
from .settings import Settings


def lower_priority():
    if sys.platform == "win32":
        import ctypes
        k = ctypes.windll.kernel32
        k.SetPriorityClass(k.GetCurrentProcess(), 0x00004000)   # BELOW_NORMAL_PRIORITY_CLASS


def say(**message):
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def parse_facecam(text):
    try:
        values = [int(v) for v in text.split(",")]
    except (AttributeError, ValueError):
        return None
    return tuple(values) if len(values) == 4 and values[2] > 0 and values[3] > 0 else None


def clip_facecam(session, clip):
    """The webcam box for this clip: where the webcam was at the clip's moment, if it moved during the stream."""
    from .facefind import box_at
    return box_at(session["id"], parse_facecam(session["facecam"]), clip["peak"])


class PlanLimit(Exception):
    """The free plan does not cover this stream. Carries the reason, so the app can offer Premium."""
    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


def check_plan(sid, duration):
    from .plans import Gate
    gate = Gate(Settings())
    reason = gate.stream_check(duration, sid)
    if reason:
        raise PlanLimit(reason, gate.stream_message(reason, duration))


def do_analyze(library, sid):
    try:
        from .media import probe
        check_plan(sid, probe(library.session(sid)["source"])["duration"])
    except PlanLimit as e:
        library.update_session(sid, status="failed", error=str(e)[:300])
        say(error=str(e)[:300], upgrade=e.reason)
        return 1
    except Exception:
        pass                    # an unreadable file fails properly inside the analysis, with its own message
    try:
        analyze.run(library, sid, report=lambda stage, value: say(stage=stage, value=round(value, 3)))
        say(done=True)
    except Exception as e:
        library.update_session(sid, status="failed", error=str(e)[:300])
        say(error=str(e)[:300])
        return 1
    return 0


def do_captions(library, sid):
    """Captions the clips analysis saved without a transcript. Stopped for exports, then started again."""
    try:
        analyze.caption_rest(library, sid,
                             report=lambda stage, value, note="": say(stage=stage, value=round(value, 3), note=note))
        say(done=True)
    except Exception as e:
        say(error=str(e)[:300])         # the clips stay; they simply keep waiting for captions
        return 1
    return 0


def do_kills(library, sid):
    """Teach a kill: learn from the marked kills for this stream's game, then find every kill in the stream."""
    try:
        found, added, message = analyze.find_taught_kills(
            library, sid, report=lambda stage, value: say(stage=stage, value=round(value, 3)))
        say(done=True, kills=found, added=added, note=message)
    except Exception as e:
        say(error=str(e)[:300])
        return 1
    return 0


def do_fetch(library, sid):
    """Download a past stream, pick up its chat replay if there is one, then analyze it as usual."""
    session = library.session(sid)
    url = session["url"]
    folder = None
    video_id = ""
    try:
        say(stage="Downloading", value=0, note="Checking the link")
        info = fetch.inspect(url)
        library.update_session(sid, name=(info.get("title") or session["name"])[:120],
                               duration=float(info.get("duration") or 0))
        check_plan(sid, float(info.get("duration") or 0))       # before a multi-GB download, not after
        video_id = info.get("id") or ""
        # A folder the user picked is a promise: it is used or the job stops. Only automatic mode may look elsewhere.
        chosen = session["folder"] or Settings().get("downloads_folder")
        folder = fetch.choose_folder(chosen or downloads_dir(), fetch.size_of(info), video_id,
                                     drives=[] if chosen else None)
        os.makedirs(folder, exist_ok=True)
        say(stage="Downloading", value=0, note="Saving to " + folder)
        try:        # a quick 360p copy first: analysis starts on it while the 1440p copy downloads alongside
            quick = fetch.download_quick_copy(url, folder, lambda v, note: say(
                stage="Downloading", value=round(v, 3), note="Quick 360p copy, so analysis starts sooner. " + note))
            from .media import probe
            small = probe(quick)
        except Exception:
            quick = None        # some streams have no small copy: the sharp one comes first, as before
        if quick:
            library.update_session(sid, source=quick, reader=quick)
            sharp.start(sid, url, folder, (small["width"], small["height"]), video_id)
            say(start="sharp")      # the app downloads the 1440p copy in a process of its own
        else:
            path = fetch.download(url, folder, lambda v, note: say(stage="Downloading", value=round(v, 3), note=note))
            library.update_session(sid, source=path)
            say(stage="Downloading", value=1.0, note="A small copy for reading the screen")
            try:
                library.update_session(sid, reader=fetch.download_reader_copy(url, folder))
            except Exception:
                pass            # the screen is read from the stream itself instead, only slower
        if fetch.platform_of(url) == "youtube" and not library.chat(sid):
            say(stage="Getting chat replay", value=0, note="")
            try:
                rows = fetch.youtube_chat(url, folder)
                if rows:
                    library.add_chat(sid, rows)
            except Exception:
                pass            # a stream with no chat replay is still a stream
    except PlanLimit as e:
        library.update_session(sid, status="failed", error=str(e)[:300])
        say(error=str(e)[:300], upgrade=e.reason)
        return 1
    except Exception as e:
        message = str(e) if isinstance(e, ValueError) else fetch.friendly(e)
        if folder:
            fetch.clean_temp(folder, video_id)
            if fetch.free_space(folder) < 1e9:
                message = "The drive ran out of space. Free some space, then try again."
        library.update_session(sid, status="failed", error=message[:300])
        say(error=message[:300])
        return 1
    return do_analyze(library, sid)


def do_sharp(library, sid):
    """Downloads a stream's 1440p copy alongside other work, then makes it the stream's source (sharp.py)."""
    import time
    mine = sharp.download_lock(sid)
    if not mine:
        say(done=True, busy=True)       # another process is already downloading it
        return 0
    try:
        path = sharp.download(sid, lambda v, note: say(stage="Downloading 1440p", value=round(v, 3), note=note))
    except Exception as e:
        say(error=fetch.friendly(e)[:300])
        return 1
    finally:
        sharp.release(mine)
    while sharp.pending(sid):           # an analysis on the quick copy holds the stream: switch once it is done
        lock = sharp.session_lock(sid)
        if lock:
            try:
                if sharp.pending(sid):
                    sharp.switch(library, sid, path)
            finally:
                sharp.release(lock)
            break
        say(stage="Downloading 1440p", value=1.0, note="Ready. Switching to it once the analysis is done")
        time.sleep(sharp.POLL)
    say(done=True, path=path)
    return 0


def sharp_source(library, sid, stage="Waiting for the 1440p copy"):
    """The stream with its source on the sharp copy: anything that exports waits here, so it never cuts from 360p."""
    if not sharp.pending(sid):
        return library.session(sid)
    return sharp.wait(library, sid, lambda v, note: say(stage=stage, value=round(v, 3),
                                                        note="Waiting for the 1440p copy. " + note))


def longform_request(sid):
    return os.path.join(data_dir(), "longform-%d.json" % sid)


def longform_plan_file(sid):
    """The long video's plan as the long video section shows and edits it (longform.editable)."""
    return os.path.join(data_dir(), "longform-plan-%d.json" % sid)


def longform_speech_file(sid):
    return os.path.join(data_dir(), "longform-speech-%d.json" % sid)


def long_speech(sid, source, duration, report):
    """Speech across the whole stream, kept after the first time: planning again with another length is quick."""
    from . import longform
    path = longform_speech_file(sid)
    try:
        with open(path, encoding="utf-8") as f:
            saved = json.load(f)
        if saved["source"] == source and abs(saved["duration"] - duration) < 1:
            return [tuple(x) for x in saved["spoken"]]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    spoken = longform.speech(source, duration, on_progress=report)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"source": source, "duration": duration, "spoken": spoken}, f)
    return spoken


def stream_words(sid):
    """The words read so far for this stream (any caption quality), for keeping sentences whole."""
    from .paths import words_file
    found = []
    for path in (words_file(sid), words_file(sid)[:-len(".json")] + ".studio.json",
                 words_file(sid)[:-len(".json")] + ".ai.json"):
        try:
            with open(path, encoding="utf-8") as f:
                found += json.load(f).get("words", [])
        except (OSError, ValueError, AttributeError):
            pass
    return sorted(found, key=lambda w: w["s"])


def context_plan(library, sid, request, stage, share=1.0):
    """The context-aware plan (editor/decide.py) from the event track, the game's profile and the words.
    Returns the probe info."""
    from .editor import decide, gameid, model, profiles, signals
    from .media import probe
    session = library.session(sid)
    info = probe(session["source"])
    events = signals.load(sid, info["duration"])
    if events is None or not signals.has_analyzer(sid, "watch", signals.Watch.version):
        ctx = event_context(library, sid)
        events = signals.build(sid, ctx, on_progress=lambda v, name: say(
            stage=stage, value=round(v * .8 * share, 3), note=signals.NOTES.get(name, name)))
    say(stage=stage, value=round(.9 * share, 3), note="Choosing what to keep, cut, speed up and zoom")
    found_profiles = profiles.load_all()[0]
    found = gameid.identify(session, found_profiles, None)
    profile = profiles.get(found["category"], found_profiles)
    style = request.get("style") or "genre"
    pause = {"fast": 1.0, "light": 4.0}.get(style)
    doc = decide.plan(events, info["duration"], profile, found["game"], stream_words(sid),
                      int(request.get("minutes") or 0), pause, signals.load_lanes(sid), signals.load_story(sid))
    doc["identified"], doc["style"] = found, style
    if not model.to_render(model.Plan(doc))["parts"]:
        raise ValueError("Nothing in this stream to keep. Is it silent?")
    model.create(sid, doc)
    return info


def long_plan(library, sid, request, stage, share=1.0):
    """Plans the long video and saves the plan for the long video section. Returns (plan to edit, probe info).
    The context-aware planner (editor/decide.py) unless request["planner"] is "classic"."""
    from . import games, longform, tighten
    from .media import probe
    if request.get("planner", "context") != "classic":
        return None, context_plan(library, sid, request, stage, share)
    session = library.session(sid)
    source = session["source"]
    info = probe(source)
    key = games.key_of(session["game"]) or games.guess(session["name"])
    kind = tighten.genre(key)
    note = "Finding the talking in the whole stream"
    say(stage=stage, value=0.0, note=note)
    spoken = long_speech(sid, source, info["duration"],
                         lambda v: say(stage=stage, value=round(v * .9 * share, 3), note=note))
    say(stage=stage, value=round(.9 * share, 3), note="Choosing what to keep, cut and zoom")
    lanes, loud, screens = tighten.context(sid)
    events = game_events(library, sid, key)
    minutes, style = int(request.get("minutes") or 0), request.get("style") or "genre"
    made = longform.plan(info["duration"], kind, spoken, lanes, loud, screens, events, minutes, style)
    if not made["parts"]:
        raise ValueError("Nothing in this stream to keep. Is it silent?")
    edit = longform.editable(made, info["duration"], kind, style, minutes)
    longform.save_edit(longform_plan_file(sid), edit)      # kept until the decision plan has proved itself
    from .editor import convert, gameid, model, profiles
    doc = convert.from_v1(edit, key or "")
    doc["identified"] = gameid.identify(session, profiles.load_all()[0], screens)
    model.create(sid, doc)                                  # a new plan starts a new undo history
    from .editor import signals
    track = signals.load(sid)
    if track:
        link_signals(sid, track)
    return edit, info


def long_decisions(sid, session=None):
    """The long video's decision plan: the saved one, or one converted from a version 1 plan (saved, so its edits
    have an undo history from now on). None when there is no plan yet. With the session row, a plan that does not
    say which game it is gets identified (editor/gameid.py)."""
    from . import longform, tighten
    from .editor import convert, gameid, model, profiles
    plan = model.load(sid)
    identified = None
    if session is not None and (plan is None or "identified" not in plan.doc):
        identified = gameid.identify(session, profiles.load_all()[0], tighten.context(sid)[2])
    if plan is None:
        edit = longform.load_edit(longform_plan_file(sid))
        if edit:
            doc = convert.from_v1(edit, (identified or {}).get("game", ""))
            if identified:
                doc["identified"] = identified
            plan = model.create(sid, doc)
    elif identified:
        plan.doc["identified"] = identified             # not an edit: no undo step
        for d in plan.decisions:
            d["game"] = d["game"] or identified["game"]
        plan.save()
    return plan


def game_events(library, sid, key):
    """Kills, deaths, assists and clutches found by analysis across the stream's clips, each once."""
    from . import games
    events, boss = [], games.multi_name(key, 1) if games.notice_word(key) == "boss win" else "Kill"
    for clip in library.clips(sid):
        for e in clip["events"]:
            if e["kind"] in ("kill", "death", "clutch", "assist") and \
                    not any(abs(e["t"] - x["t"]) < 1 and e["kind"] == x["kind"] for x in events):
                events.append(dict(e, label=e.get("label") or (boss if e["kind"] == "kill" else "")))
    return events


def event_context(library, sid):
    """Everything the event track's analyzers read (editor/signals.py)."""
    from . import games, screen, tighten, view
    from .analyze import reader_view
    from .editor import signals
    from .media import probe
    from .paths import signals_file
    session = library.session(sid)
    source = session["source"]
    info = probe(source)
    lanes, loud, screens = tighten.context(sid)
    cam = parse_facecam(session["facecam"])
    area = view.parse(session["view"]) or (0, 0, info["width"], info["height"])
    vf = view.game_filter(area, (info["width"], info["height"]))
    read, read_vf, read_cam, read_area = reader_view(session, info, area, cam) or (source, vf, cam, area)
    speech = None
    try:
        with open(longform_speech_file(sid), encoding="utf-8") as f:
            saved = json.load(f)
        if saved["source"] == source and abs(saved["duration"] - info["duration"]) < 1:
            speech = [tuple(x) for x in saved["spoken"]]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    key = games.key_of(session["game"]) or games.guess(session["name"])
    from .settings import Settings
    return {"sid": sid, "source": source, "duration": info["duration"], "track": 0,
            "gemini_key": Settings().get("gemini_key") or "", "game_name": session["game"] or "",
            "audio_tracks": info.get("audio_tracks", 1),
            "key": signals.source_key(source), "signals_key": signals.source_key(signals_file(sid)),
            "lanes": lanes, "loud": loud, "screens": screens, "chat": library.chat(sid),
            "game_events": game_events(library, sid, key), "speech": speech,
            "picture": (read, read_vf, screen.webcam_mask(read_cam, read_area))}


def link_signals(sid, events):
    """Each decision of the long video plan names the events under it (not an edit, so no undo step)."""
    from .editor import model, signals
    plan = model.load(sid)
    if plan is None:
        return
    for d in plan.decisions:
        near = signals.overlapping(events, d["start"], d["end"])
        d["signals"] = [e["id"] for e in near if e["kind"] not in ("scene change",)][:40]
    plan.doc["events"] = len(events)
    plan.save()


def do_events(library, sid):
    """The stream's event track: speech, sounds, screens, game events, chat, still screens and scene changes."""
    from collections import Counter
    from .editor import signals
    try:
        ctx = event_context(library, sid)
        events = signals.build(sid, ctx, on_progress=lambda v, name: say(
            stage="Reading the whole stream", value=round(v, 3), note=signals.NOTES.get(name, name)))
        link_signals(sid, events)
        say(done=True, events=len(events), kinds=dict(Counter(e["kind"] for e in events)))
    except Exception as e:
        say(error=str(e)[-300:])
        return 1
    return 0


def do_words(library, sid):
    """Every word said in the stream, read where the event track marks talking, busiest stretches first."""
    from .editor import signals, words
    from .transcribe import caption_setup, game_hint, load_model, model_for, transcript_for
    try:
        session = library.session(sid)
        events = signals.load(sid, session["duration"])
        if events is None:
            raise ValueError("Read the stream first: the words follow the talking the event track found.")
        settings = Settings()
        mode = settings.get("caption_mode")
        language = settings.get("language") or session["language"] or None
        roman, task = bool(settings.get("roman_script")), "translate" if mode == "english" else "transcribe"
        say(stage="Reading every word", value=0.0, note="Loading the speech model")
        model = load_model(model_for(caption_setup(settings, background=True)[0], mode))
        transcript = transcript_for(sid, model, language, roman, task)
        info_duration = library.session(sid)["duration"] or max(e["end"] for e in events)
        seconds = words.read_all(transcript, model, session["source"], events, info_duration, language, roman, task,
                                 game_hint(session["game"], language, mode),
                                 lambda v, a: say(stage="Reading every word", value=round(v, 3),
                                                  note="Minutes %d to %d" % (a // 60, a // 60 + 10)))
        say(done=True, seconds=round(seconds), coverage=round(words.coverage(transcript, events), 3))
    except Exception as e:
        say(error=str(e)[-300:])
        return 1
    return 0


def classic_parts(library, sid):
    """The classic planner's kept parts for a stream, without saving anything."""
    from . import games, longform, tighten
    from .media import probe
    session = library.session(sid)
    info = probe(session["source"])
    key = games.key_of(session["game"]) or games.guess(session["name"])
    spoken = long_speech(sid, session["source"], info["duration"], lambda v: None)
    lanes, loud, screens = tighten.context(sid)
    return longform.plan(info["duration"], tighten.genre(key), spoken, lanes, loud, screens,
                         game_events(library, sid, key))["parts"]


def context_parts(library, sid):
    """The context-aware planner's kept parts for a stream, without saving anything."""
    from .editor import decide, gameid, model, profiles, signals
    from .media import probe
    session = library.session(sid)
    info = probe(session["source"])
    events = signals.load(sid, info["duration"])
    if events is None:
        events = signals.build(sid, event_context(library, sid))
    found = profiles.load_all()[0]
    ident = gameid.identify(session, found, None)
    doc = decide.plan(events, info["duration"], profiles.get(ident["category"], found), ident["game"],
                      stream_words(sid), lanes=signals.load_lanes(sid))
    return model.to_render(model.Plan(doc))["parts"]


def golden_scores(library, folder=None, report=lambda v: None):
    """Both planners scored against every golden excerpt whose stream is in the library."""
    from .editor import golden
    found = [g for g in golden.load(folder) if library.session(g["sid"]) is not None]
    plans, scores = {}, {}
    for i, g in enumerate(found):
        if g["sid"] not in plans:
            plans[g["sid"]] = (classic_parts(library, g["sid"]), context_parts(library, g["sid"]))
        classic, context = plans[g["sid"]]
        scores[g["name"]] = {"classic": golden.agreement(classic, g["keep"], g["start"], g["end"]),
                             "context": golden.agreement(context, g["keep"], g["start"], g["end"])}
        report((i + 1) / len(found))
    ok, why = golden.verdict(scores)
    return {"scores": scores, "context_may_be_default": ok, "why": why}


def do_golden(library, sid):
    """Scores both long video planners against your golden excerpts."""
    try:
        say(done=True, **golden_scores(library, report=lambda v: say(stage="Scoring the planners", value=v)))
    except Exception as e:
        say(error=str(e)[-300:])
        return 1
    return 0


def read_request(sid):
    try:
        with open(longform_request(sid), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def do_longplan(library, sid):
    """Only the plan: what stays, what is cut and why, the zooms. The long video section shows it to change."""
    from .editor import model
    try:
        long_plan(library, sid, read_request(sid), "Planning the long video")
        say(done=True, **model.summary(model.load(sid)))
    except Exception as e:
        say(error=str(e)[-300:])
        return 1
    return 0


def do_longform(library, sid):
    """A long 16:9 YouTube video from the whole stream (longform.py), with its chapters in a text file beside it.
    It is made from the plan the long video section shows, with any changes made there."""
    from . import longform, view
    from .media import probe
    try:
        request = read_request(sid)
        session = sharp_source(library, sid, "Making a long video")
        source = session["source"]
        from .editor import model
        plan = long_decisions(sid) if request.get("from_plan") else None
        if plan:
            info = probe(source)
        else:
            long_plan(library, sid, request, "Making a long video", .3)
            plan = model.load(sid)
            info = probe(source)
        made = model.to_render(plan)
        if not made["parts"]:
            raise ValueError("Every part is cut. Keep at least one part in the long video section.")
        settings = Settings()
        size = (2560, 1440) if settings.get("export_size") == "1440" and info["height"] >= 1440 else (1920, 1080)
        fps = render.frame_rate("source" if settings.get("export_fps") == "source" else settings.get("export_fps"),
                                info["fps"])
        cam = parse_facecam(session["facecam"])
        area = view.parse(session["view"]) or (0, 0, info["width"], info["height"])
        centre = ((cam[0] + cam[2] / 2 - area[0]) / area[2], (cam[1] + cam[3] / 2 - area[1]) / area[3]) if cam \
            else (.5, .5)
        folder = settings.get("exports_folder") or exports_dir()
        os.makedirs(folder, exist_ok=True)
        name = render.clean_name("Long - " + (request.get("title") or session["name"]))
        if name.count("(") > name.count(")"):
            name = name.rsplit("(", 1)[0].rstrip(" -|")      # cut short mid-bracket: end before it instead
        final = os.path.join(folder, name + ".mp4")
        n = 2
        while os.path.exists(final):
            final = os.path.join(folder, "%s (%d).mp4" % (name, n))
            n += 1
        share = ((cam[0] - area[0]) / area[2], (cam[1] - area[1]) / area[3], cam[2] / area[2], cam[3] / area[3]) \
            if cam else None
        begin = 0.0 if request.get("from_plan") else .3
        longform.render(source, made, final, size, fps, centre,
                        lambda v: say(stage="Making a long video", value=round(begin + v * (1 - begin), 3),
                                      note="Cutting and zooming"), cam=share)
        chapters = longform.chapters_text(made["chapters"], made["parts"])
        with open(os.path.splitext(final)[0] + ".txt", "w", encoding="utf-8") as f:
            f.write((session["name"] or "") + "\n\n" + (chapters + "\n" if chapters else ""))
        say(done=True, path=final, **longform.summary(made))
    except Exception as e:
        say(error=str(e)[-300:])
        return 1
    return 0


def compile_request(sid):
    return os.path.join(data_dir(), "compile-%d.json" % sid)


def do_compile(library, sid):
    """One video from several clips, in stream order: each is rendered exactly as it exports, then joined.

    The clips share one encoder, size and frame rate, so they join without a second encode or any loss.
    """
    import shutil
    import subprocess
    import tempfile
    from .media import HIDE, probe
    from .paths import tool
    from .plans import Gate
    try:
        with open(compile_request(sid), encoding="utf-8") as f:
            request = json.load(f)
        session = sharp_source(library, sid, "Making the compilation")
        clips = [c for c in (library.clip(i) for i in request["clips"]) if c]
        clips.sort(key=lambda c: c["start"])
        if len(clips) < 2:
            raise ValueError("A compilation needs at least two clips.")
        settings = Settings()
        info = probe(session["source"])
        size, fps_choice, enhance = Gate(settings).export_options(
            str(settings.get("export_size")), 120 if settings.get("export_fps") == "source" else int(settings.get("export_fps")),
            settings.get("enhance"))
        out = render.SIZES.get(size, render.SIZES["1080"])
        fps = render.frame_rate("source" if fps_choice == 120 else fps_choice, info["fps"])
        folder = settings.get("exports_folder") or exports_dir()
        os.makedirs(folder, exist_ok=True)
        name = render.clean_name(request.get("title") or "Best of " + session["name"])
        final = os.path.join(folder, name + ".mp4")
        n = 2
        while os.path.exists(final):
            final = os.path.join(folder, "%s (%d).mp4" % (name, n))
            n += 1
        with tempfile.TemporaryDirectory(prefix="clipstudio") as tmp:
            parts = []
            for i, clip in enumerate(clips):
                part_dir = os.path.join(tmp, str(i))
                os.makedirs(part_dir)
                share = (i, len(clips))
                parts.append(render.export_clip(
                    session["source"], dict(clip, title="part"), (info["width"], info["height"]), part_dir,
                    clip_facecam(session, clip),
                    lambda v, note="", share=share: say(stage="Making the compilation", value=round((share[0] + v) / share[1], 3),
                                                        note="Clip %d of %d" % (share[0] + 1, share[1])),
                    info["audio_tracks"] > 0, out=out, fps=fps, enhance=enhance,
                    caption_default=settings.get("caption_style_default"), game=session["game"] or ""))
            listing = render_list = os.path.join(tmp, "parts.txt")
            with open(render_list, "w", encoding="utf-8") as f:
                for path in parts:
                    f.write("file '%s'\n" % path.replace("\\", "/").replace("'", "'\\''"))
            partial = final + ".part.mp4"
            done = subprocess.run([tool("ffmpeg"), "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", listing,
                                   "-c", "copy", "-movflags", "+faststart", partial],
                                  capture_output=True, text=True, errors="replace", creationflags=HIDE)
            if done.returncode:
                raise RuntimeError("Joining the clips failed: " + done.stderr.strip()[-200:])
            shutil.move(partial, final)
        os.remove(compile_request(sid))
        say(done=True, path=final)
    except Exception as e:
        say(error=str(e)[-300:])
        return 1
    return 0


def do_export(library, cid):
    from .media import probe
    clip = library.clip(cid)
    session = library.session(clip["session"])
    try:
        settings = Settings()
        from .transcribe import caption_setup, load_model, model_for
        upgrade = clip["captioned"] == analyze.QUICK      # stand-in words: the best quality writes them first
        if clip["captioned"] in ("0", analyze.AGAIN) or upgrade:    # never export without the best captions
            say(stage="Exporting", value=0.0, note="Writing better captions first" if upgrade else
                "Writing captions first")
            model = load_model(model_for(caption_setup(settings)[0], settings.get("caption_mode")))
            analyze.caption_stored(library, clip["session"], cid, model, settings)
            clip = library.clip(cid)
        session = sharp_source(library, clip["session"], "Exporting")
        info = probe(session["source"])
        folder = settings.get("exports_folder") or exports_dir()
        os.makedirs(folder, exist_ok=True)
        from .plans import Gate
        size, fps_choice, enhance = Gate(settings).export_options(str(settings.get("export_size")),
                                                                 120 if settings.get("export_fps") == "source"
                                                                 else int(settings.get("export_fps")),
                                                                 settings.get("enhance"))
        out = render.SIZES.get(size, render.SIZES["1080"])
        fps = render.frame_rate("source" if fps_choice == 120 else fps_choice, info["fps"])
        path = render.export_clip(session["source"], clip, (info["width"], info["height"]), folder,
                                  clip_facecam(session, clip),
                                  lambda v, note="": say(stage="Exporting", value=round(v, 3), note=note),
                                  info["audio_tracks"] > 0,
                                  out=out, fps=fps, enhance=enhance,
                                  caption_default=settings.get("caption_style_default"), game=session["game"] or "")
        library.update_clip(cid, state="exported", exported=path)
        if Gate(settings).allowed("titles"):        # a ready-to-paste title and hashtags next to the video
            from . import insights
            try:
                with open(os.path.splitext(path)[0] + ".txt", "w", encoding="utf-8") as f:
                    f.write(insights.post_text(library.clip(cid), session["game"] or "", session["language"] or ""))
            except OSError:
                pass
        say(done=True, path=path)
    except Exception as e:
        say(error=str(e)[-300:])        # FFmpeg puts the actual reason at the end
        return 1
    return 0


def schedule_file():
    return os.path.join(data_dir(), "youtube-schedule.json")


def last_slot():
    """When the last scheduled upload goes public. Kept in its own file: the app rewrites settings.json whole."""
    try:
        with open(schedule_file(), encoding="utf-8") as f:
            return float(json.load(f).get("last", 0))
    except (OSError, ValueError, TypeError, AttributeError):
        return 0.0


def do_upload(library, cid):
    """Uploads an exported clip to the streamer's YouTube channel, with the title, description and tags shown in the
    review desk (the streamer's edits, or the ones written from the clip)."""
    import time
    from . import youtube
    clip = library.clip(cid)
    if clip is None:
        say(error="This clip is gone.")
        return 1
    session = library.session(clip["session"])
    settings = Settings()
    try:
        info = youtube.upload_info(clip)
        if info.get("id"):
            say(done=True, video=info["id"], url=youtube.watch_url(info["id"]), already=True)
            return 0
        if not clip["exported"] or not os.path.isfile(clip["exported"]):
            raise youtube.YouTubeError("Export this clip first, then upload it.")
        game = session["game"] or ""
        language = session["language"] or settings.get("language") or ""
        meta = youtube.draft(clip, game, language, settings.get("my_channel") or "", session["url"] or "")
        meta.update({k: info[k] for k in ("title", "description", "tags") if info.get(k)})
        privacy = info.get("privacy") or settings.get("youtube_privacy") or "public"
        gap = float(settings.get("youtube_gap_hours") or 0)
        publish_at, slot = youtube.next_slot(gap, last_slot())
        if privacy != "public":
            publish_at = None           # spacing out is for public videos; unlisted and private go up as they are
        say(stage="Uploading", value=0.0, note="Signing in to YouTube")
        token = youtube.access_token(settings.get("youtube_client_id") or "", settings.get("youtube_client_secret") or "",
                                     settings.get("youtube_token") or "")
        body = youtube.body_for(meta, privacy, publish_at, game, language)
        video = youtube.upload(clip["exported"], body, token,
                               lambda v: say(stage="Uploading", value=round(v, 3), note=""))
        if privacy == "public" and gap:      # the next one goes public gap hours after this one
            with open(schedule_file(), "w", encoding="utf-8") as f:
                json.dump({"last": slot}, f)
        info.pop("error", None)
        library.update_clip(cid, upload={**info, **meta, "privacy": privacy, "id": video, "at": time.time(),
                                         "publish_at": publish_at or 0})
        say(done=True, video=video, url=youtube.watch_url(video), publish_at=publish_at or 0)
    except youtube.YouTubeError as e:
        library.update_clip(cid, upload={**youtube.upload_info(library.clip(cid)), "error": str(e)})
        say(error=str(e))
        return 1
    except Exception as e:
        say(error="The upload failed: " + str(e)[-250:])
        return 1
    return 0


def hold_session(sid):
    """One job per stream, even across app restarts. Windows drops the lock by itself if this process dies."""
    if os.name != "nt":
        return True
    import msvcrt
    handle = open(os.path.join(data_dir(), "session-%d.lock" % sid), "a+b")
    try:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        handle.close()
        return None
    return handle


def attach_streams():
    """A windowed .exe starts with no sys.stdout even when the app gave it a pipe, so reconnect to that pipe."""
    if sys.stdout is None and sys.platform == "win32":
        import ctypes
        import msvcrt
        ctypes.windll.kernel32.GetStdHandle.restype = ctypes.c_void_p
        handle = ctypes.windll.kernel32.GetStdHandle(-11)
        sys.stdout = os.fdopen(msvcrt.open_osfhandle(handle, os.O_WRONLY), "w", encoding="utf-8", errors="replace")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def main(args):
    lower_priority()
    attach_streams()
    library = Library(os.environ.get("CLIPSTUDIO_DB") or None)
    job, target = args[0], int(args[1])
    holds = job in ("analyze", "fetch", "captions", "kills")
    lock = hold_session(target) if holds else True
    if holds and lock:
        try:
            sharp.switch_if_ready(library, target)     # a 1440p copy downloaded while the app was closed
        except Exception:
            pass
    if not lock:
        say(busy=True)
        return 0
    return {"analyze": do_analyze, "fetch": do_fetch, "export": do_export, "captions": do_captions,
            "compile": do_compile, "kills": do_kills, "upload": do_upload,
            "longform": do_longform, "longplan": do_longplan, "events": do_events,
            "words": do_words, "golden": do_golden, "sharp": do_sharp}[job](library, target)
