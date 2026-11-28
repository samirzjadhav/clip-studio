import base64
import hashlib
import json
import os
import re

import numpy as np
import pytest

from clipstudio import captions, chat, detect, fetch, render
from clipstudio.db import Library
from clipstudio.obs import RecordingTracker, auth_string
from clipstudio.roman import to_roman
from clipstudio.worker import parse_facecam

CLASSIC = captions.style_of({"caption_style": {"preset": "classic"}})


@pytest.fixture
def library(tmp_path):
    lib = Library(str(tmp_path / "lib.db"))
    yield lib
    lib.close()


def quiet_stream(seconds=1800, seed=1):
    rng = np.random.default_rng(seed)
    return rng.normal(-32, 1.5, seconds).astype(np.float32)


def test_audio_peak_found_with_no_chat_at_all():
    loud = quiet_stream()
    loud[900:906] = -8
    parts = detect.score_moments(loud, [], [], 1800)
    picks = detect.pick_moments(parts, 1800, limit=3)
    assert picks and abs(picks[0]["peak"] - 902) < 8
    assert parts["chat_trust"] == 0
    assert "Chat spiked" not in " ".join(picks[0]["reasons"])


def test_tiny_chat_cannot_outvote_audio():
    loud = quiet_stream()
    loud[400:405] = -9
    rows = [(1200 + i * 0.3, "twitch", "friend", "hi") for i in range(5)]
    picks = detect.pick_moments(detect.score_moments(loud, rows, [], 1800), 1800, limit=1)
    assert abs(picks[0]["peak"] - 402) < 8


def test_busy_chat_spike_found_on_silent_moment_and_lag_applied():
    rng = np.random.default_rng(2)
    loud = quiet_stream()
    rows = [(float(t), "kick", "v", "hello") for t in rng.uniform(0, 1800, 900)]
    rows += [(1000 + i * 0.1, "twitch", "v", "KEKW") for i in range(120)]
    picks = detect.pick_moments(detect.score_moments(loud, rows, [], 1800, lag=10), 1800, limit=2)
    assert abs(picks[0]["peak"] - 996) < 10
    assert any("Chat spiked" in r for r in picks[0]["reasons"])


def test_lag_is_learned_from_the_stream():
    rng = np.random.default_rng(3)
    loud = quiet_stream(3600)
    rows = [(float(t), "twitch", "v", "x") for t in rng.uniform(0, 3600, 400)]
    for peak in range(200, 3400, 300):
        loud[peak:peak + 4] = -8
        rows += [(peak + 17 + i * 0.1, "twitch", "v", "lol") for i in range(40)]
    n = 3600
    lag = detect.estimate_lag(loud, detect.chat_series([r[0] for r in rows], n))
    assert 13 <= lag <= 21


def test_hotkey_always_comes_first():
    loud = quiet_stream()
    loud[900:906] = -8
    parts = detect.score_moments(loud, [], [(300.0, "hotkey")], 1800)
    picks = detect.pick_moments(parts, 1800, limit=3)
    assert picks[0]["peak"] == 300.0
    assert picks[0]["reasons"] == ["You marked this with the hotkey"]


def test_picks_stay_inside_the_video():
    loud = quiet_stream(120)
    loud[2:5] = -5
    loud[116:119] = -5
    for p in detect.pick_moments(detect.score_moments(loud, [], [], 120), 120, limit=4):
        assert 0 <= p["start"] < p["end"] <= 120


def test_clip_starts_at_a_pause_and_keeps_the_setup():
    words = [{"w": "a", "s": 80.0, "e": 80.4}, {"w": "b", "s": 80.5, "e": 81.0},
             {"w": "setup", "s": 84.0, "e": 84.5}, {"w": "c", "s": 84.6, "e": 85.0},
             {"w": "what", "s": 100.0, "e": 100.3}, {"w": "no", "s": 100.4, "e": 100.8},
             {"w": "way", "s": 102.2, "e": 102.6}, {"w": "end", "s": 105.0, "e": 105.5}]
    pick = {"peak": 100.0, "start": 83.0, "end": 108.0, "score": 3.0, "reasons": ["x"]}
    out = detect.refine_with_words(pick, words)
    assert out["start"] == 84.0
    assert out["end"] == pytest.approx(106.5)      # the breaths inside the reaction do not end the clip


def test_refined_clip_stays_under_a_minute():
    words = [{"w": "x", "s": float(t), "e": t + 0.5} for t in range(0, 200, 2)]
    pick = {"peak": 150.0, "start": 60.0, "end": 158.0, "score": 3.0, "reasons": ["x"]}
    out = detect.refine_with_words(pick, words)
    assert out["end"] - out["start"] <= 59


def test_reanalysis_keeps_finished_work(library):
    sid = library.add_session("s", "v.mp4")
    base = {"peak": 15.0, "score": 1.0, "reasons": ["r"]}
    library.replace_clips(sid, [{**base, "start": 0.0, "end": 30.0}, {**base, "start": 100.0, "end": 130.0}])
    first, second = library.clips(sid)
    library.update_clip(first["id"], state="kept", start=2.0)
    library.replace_clips(sid, [{**base, "start": 5.0, "end": 35.0}, {**base, "start": 200.0, "end": 230.0}])
    clips = library.clips(sid)
    assert [c["start"] for c in clips] == [2.0, 200.0]


def test_deleting_a_session_leaves_the_recording(library, tmp_path):
    video = tmp_path / "stream.mp4"
    video.write_bytes(b"x")
    sid = library.add_session("s", str(video))
    library.add_chat(sid, [(1.0, "twitch", "a", "hi")])
    library.delete_session(sid)
    assert video.exists() and library.sessions() == [] and library.chat(sid) == []


def test_old_chat_is_purged(library):
    sid = library.add_session("s", "v.mp4")
    library.add_chat(sid, [(1.0, "twitch", "a", "hi")])
    library.con.execute("UPDATE chat SET added=0")
    assert library.purge_old_chat() == 1


def test_captions_highlight_each_word_and_use_clip_time():
    words = [{"w": "bhai", "s": 10.0, "e": 10.4}, {"w": "kya", "s": 10.5, "e": 10.8}, {"w": "{bad}", "s": 11.0, "e": 11.4}]
    text = captions.build_ass(words, 10.0, 20.0, CLASSIC)
    lines = [x for x in text.splitlines() if x.startswith("Dialogue")]
    assert len(lines) == 3
    assert lines[0].startswith("Dialogue: 0,0:00:00.00,0:00:00.50")
    assert lines[-1].split(",")[2] == "0:00:01.75"
    assert captions.highlight("FFE100") + "bhai" in lines[0]
    assert "{bad}" not in text and "bad" in text


def test_caption_lines_break_on_pause_and_length():
    words = [{"w": "one", "s": 0, "e": .2}, {"w": "two", "s": .3, "e": .5}, {"w": "three", "s": 2, "e": 2.2}]
    assert [len(x) for x in captions.group_words(words)] == [2, 1]
    long = [{"w": "abcdefghij", "s": i, "e": i + .5} for i in range(4)]
    assert all(len(x) <= 2 for x in captions.group_words(long))


@pytest.mark.parametrize("hindi,roman", [("क्या", "kya"), ("भाई", "bhai"), ("नहीं", "nahi"), ("गया", "gaya"),
                                         ("मारा", "mara"), ("बंदा", "banda"), ("hello", "hello"), ("खतम", "khatam"),
                                         ("देखता", "dekhta"), ("इसको", "isko"), ("समझता", "samajhta"),
                                         ("पिछली", "pichhli"), ("दुश्मन", "dushman"), ("भई", "bhai"),
                                         ("ओो", "oo")])
def test_roman_script(hindi, roman):
    assert to_roman(hindi) == roman


def test_windows_path_survives_filter_escaping():
    assert render.filter_path(r"C:\Temp\a.ass") == "C\\:/Temp/a.ass"


def test_export_names_are_safe():
    assert render.clean_name('what?? no: "way"/') == "what no way"
    assert render.clean_name("...") == "clip"


def test_stack_layout_uses_the_facecam_rectangle():
    graph = render.layout_filter("stack", (1920, 1080), (1500, 700, 400, 300))
    assert "crop=400:300:1500:700" in graph and "vstack" in graph and graph.endswith("[v]")
    framed = render.layout_filter("auto", (1920, 1080), (1500, 700, 400, 300))      # Auto with a webcam is Framed
    assert "crop=400:300:1500:700" in framed and "[game][cam]overlay" in framed
    assert "gblur" in render.layout_filter("auto", (1920, 1080))


@pytest.mark.parametrize("layout,cam", [("stack", (0, 0, 300, 200)), ("blur", None), ("crop", None),
                                        ("float", (0, 0, 300, 200)), ("auto", (0, 0, 300, 200))])
def test_layouts_use_only_filters_the_released_ffmpeg_has(layout, cam):
    graph = render.layout_filter(layout, (1920, 1080), cam)
    names = set(re.findall(r"(?:^|[,;\]])([a-z]+)(?==|,|\[)", graph))
    assert names and names <= set(render.FILTERS), names - set(render.FILTERS)


def test_obs_auth_matches_the_protocol():
    secret = base64.b64encode(hashlib.sha256(b"pwsalt").digest()).decode()
    expected = base64.b64encode(hashlib.sha256((secret + "chal").encode()).digest()).decode()
    assert auth_string("pw", "salt", "chal") == expected


def test_tracker_builds_a_session_from_obs_events(library):
    finished = []
    now = [1000.0]
    tracker = RecordingTracker(library, finished.append, clock=lambda: now[0])
    tracker.handle("RecordStateChanged", {"outputState": "OBS_WEBSOCKET_OUTPUT_STARTED", "outputPath": "a.mkv"})
    now[0] = 1090.0
    assert tracker.mark() == 90.0
    tracker.handle("RecordStateChanged", {"outputState": "OBS_WEBSOCKET_OUTPUT_STOPPED", "outputPath": "a.mkv"})
    sid = finished[0]
    assert library.session(sid)["source"] == "a.mkv"
    assert library.markers(sid) == [(90.0, "hotkey")]
    assert tracker.mark() is None


def test_zunimi_mark_moment_becomes_a_marker(library):
    finished = []
    now = [500.0]
    tracker = RecordingTracker(library, finished.append, clock=lambda: now[0])
    tracker.handle("RecordStateChanged", {"outputState": "OBS_WEBSOCKET_OUTPUT_STARTED", "outputPath": None})
    now[0] = 530.0
    tracker.handle("CustomEvent", {"zunimi": "mark", "label": "Moment 1"})
    tracker.handle("CustomEvent", {"someone": "else"})
    tracker.handle("RecordStateChanged", {"outputState": "OBS_WEBSOCKET_OUTPUT_STOPPED", "outputPath": "z.mp4"})
    assert library.session(finished[0])["source"] == "z.mp4"
    assert library.markers(finished[0]) == [(30.0, "zunimi")]


def test_split_recording_becomes_one_source(library, monkeypatch, tmp_path):
    monkeypatch.setenv("CLIPSTUDIO_DATA", str(tmp_path))
    finished = []
    tracker = RecordingTracker(library, finished.append)
    tracker.handle("RecordStateChanged", {"outputState": "OBS_WEBSOCKET_OUTPUT_STARTED", "outputPath": "a.mkv"})
    tracker.handle("RecordFileChanged", {"newOutputPath": "b.mkv"})
    tracker.handle("RecordStateChanged", {"outputState": "OBS_WEBSOCKET_OUTPUT_STOPPED", "outputPath": "b.mkv"})
    source = library.session(finished[0])["source"]
    assert source.endswith(".ffconcat")
    assert open(source, encoding="utf-8").read().count("file '") == 2


def test_chat_parsers():
    line = ":bob!bob@bob.tmi.twitch.tv PRIVMSG #chan :clip that"
    assert chat.parse_twitch_line(line) == ("bob", "clip that")
    event = '{"content":"nice [emote:1:KEKW]","sender":{"username":"amy"}}'
    assert chat.parse_kick_event("App\\Events\\ChatMessageEvent", event) == ("amy", "nice KEKW")
    assert chat.youtube_id("https://www.youtube.com/live/abcdefghijk?x=1") == "abcdefghijk"


def test_chat_file_import(tmp_path):
    path = tmp_path / "chat.csv"
    path.write_text("12.5,amy,hello, world\nbad line\n", encoding="utf-8")
    assert chat.parse_chat_file(str(path)) == [(12.5, "import", "amy", "hello, world")]


def test_facecam_parsing():
    assert parse_facecam("10,20,300,200") == (10, 20, 300, 200)
    assert parse_facecam("") is None and parse_facecam("1,2,0,4") is None


def test_transcript_edit_keeps_timings():
    words = [{"w": "helo", "s": 1.0, "e": 1.5}, {"w": "wrld", "s": 2.0, "e": 2.5}]
    assert captions.apply_text(words, "hello world") == [{"w": "hello", "s": 1.0, "e": 1.5, "h": "helo"},
                                                         {"w": "world", "s": 2.0, "e": 2.5, "h": "wrld"}]
    spread = captions.apply_text(words, "one two three")
    assert len(spread) == 3 and spread[0]["s"] == 1.0 and spread[-1]["e"] == 2.5
    assert captions.apply_text(words, "   ") == []


def test_saved_replay_becomes_a_marker(library):
    tracker = RecordingTracker(library, lambda sid: None, clock=lambda: 50.0)
    tracker.handle("RecordStateChanged", {"outputState": "OBS_WEBSOCKET_OUTPUT_STARTED", "outputPath": "a.mkv"})
    tracker.handle("ReplayBufferSaved", {"savedReplayPath": "r.mkv"})
    assert library.markers(tracker.sid) == [(0.0, "hotkey")]


def test_reaction_is_not_cut_at_its_first_breath():
    words = [{"w": "oh", "s": 95.0, "e": 95.5}, {"w": "my", "s": 97.4, "e": 97.8}, {"w": "god", "s": 98.6, "e": 99.0},
             {"w": "bro", "s": 100.0, "e": 100.8}, {"w": "later", "s": 120.0, "e": 120.5}]
    pick = {"peak": 95.0, "start": 70.0, "end": 115.0, "score": 3.0, "reasons": ["x"]}
    assert detect.refine_with_words(pick, words)["end"] == pytest.approx(101.4)


def test_dead_air_before_the_first_word_is_trimmed():
    words = [{"w": "wow", "s": 230.0, "e": 230.5}, {"w": "shot", "s": 231.0, "e": 231.5}]
    pick = {"peak": 230.0, "start": 197.0, "end": 242.0, "score": 3.0, "reasons": ["x"]}
    assert detect.refine_with_words(pick, words)["start"] == 224.0


@pytest.mark.parametrize("url,name", [
    ("https://www.youtube.com/watch?v=abcdefghijk", "youtube"), ("https://youtu.be/abcdefghijk", "youtube"),
    ("https://www.youtube.com/live/abcdefghijk", "youtube"), ("https://www.twitch.tv/videos/123456", "twitch"),
    ("https://kick.com/somebody/videos/abc-123", "kick"), ("https://kick.com/video/abc-123", "kick"),
    ("https://example.com/video", ""), ("not a link", ""), ("https://www.twitch.tv/somebody", "")])
def test_platform_from_link(url, name):
    assert fetch.platform_of(url) == name


def test_download_errors_read_like_a_person_wrote_them():
    assert "private" in fetch.friendly("ERROR: [youtube] abc: Private video. Sign in")
    assert "subscribers" in fetch.friendly("ERROR: [twitch] 1: This video is only available to subscribers")
    assert fetch.friendly("ERROR: weird").startswith("Could not get this stream: weird")


GB = 1e9


def spaces(**drives):
    return lambda folder: drives[os.path.abspath(folder)[0].lower()] * GB


def test_a_stream_needs_room_for_both_copies():
    # 5 GB would have "fit" on a drive with 8 GB free, but joining it would then fill the disk.
    with pytest.raises(ValueError, match="GB"):
        fetch.choose_folder("C:\\Videos", 5 * GB, drives=["C:\\"], free=spaces(c=8))
    assert fetch.choose_folder("C:\\Videos", 5 * GB, drives=["C:\\"], free=spaces(c=30)) == "C:\\Videos"


def test_a_full_drive_moves_the_download_to_a_drive_with_room():
    folder = fetch.choose_folder("C:\\Videos", 5 * GB, drives=["C:\\", "D:\\"], free=spaces(c=2, d=120))
    assert folder == os.path.join("D:\\", "Clip Studio", "Past streams")


def test_no_drive_with_room_stops_before_downloading():
    with pytest.raises(ValueError, match="free space"):
        fetch.choose_folder("C:\\Videos", 50 * GB, drives=["C:\\", "D:\\"], free=spaces(c=2, d=20))


def test_parts_already_on_a_drive_win_so_it_can_resume(tmp_path):
    (tmp_path / "Stream [abc].f299.mp4").write_bytes(b"x")
    folder = fetch.choose_folder(str(tmp_path), 5 * GB, "abc", drives=[], free=lambda f: 11 * GB)
    assert folder == str(tmp_path)      # 11 GB is too little from scratch, but enough to finish the join


def test_size_is_estimated_when_the_platform_hides_it():
    assert fetch.size_of({"duration": 100, "requested_formats": [{"tbr": 800}, {"filesize": 500}]}) == 10_000_500
    assert fetch.size_of({"duration": 100}) == 100 * fetch.TYPICAL_BYTES_PER_SECOND


def test_failed_join_leftover_is_removed_but_finished_parts_stay(tmp_path):
    keep = tmp_path / "S [abc].f299.mp4"
    junk = tmp_path / "S [abc].temp.mp4"
    other = tmp_path / "Other [zzz].temp.mp4"
    for f in (keep, junk, other):
        f.write_bytes(b"x")
    fetch.clean_temp(str(tmp_path), "abc")
    assert keep.exists() and other.exists() and not junk.exists()


def test_youtube_chat_replay_parses(tmp_path):
    message = {"addChatItemAction": {"item": {"liveChatTextMessageRenderer": {
        "message": {"runs": [{"text": "no way "}, {"emoji": {"shortcuts": [":fire:"]}}]},
        "authorName": {"simpleText": "amy"}}}}}
    good = {"replayChatItemAction": {"actions": [message], "videoOffsetTimeMsec": "12500"}}
    before = {"replayChatItemAction": {"actions": [message], "videoOffsetTimeMsec": "-3000"}}
    sticker = {"replayChatItemAction": {"actions": [{"addChatItemAction": {"item": {"x": {}}}}],
                                        "videoOffsetTimeMsec": "1"}}
    path = tmp_path / "c.json"
    path.write_text("\n".join(json.dumps(x) for x in (good, before, sticker)) + "\nnot json\n", encoding="utf-8")
    assert fetch.parse_live_chat(str(path)) == [(12.5, "youtube", "amy", "no way :fire:")]


def test_old_libraries_gain_the_link_column(tmp_path):
    import sqlite3
    path = str(tmp_path / "old.db")
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE sessions (id INTEGER PRIMARY KEY, name TEXT NOT NULL, source TEXT NOT NULL, "
                "created REAL NOT NULL, record_start REAL, duration REAL DEFAULT 0, status TEXT DEFAULT 'new', "
                "error TEXT DEFAULT '', chat_lag REAL, facecam TEXT DEFAULT '', language TEXT DEFAULT '')")
    con.commit()
    con.close()
    lib = Library(path)
    assert lib.session(lib.add_session("s", "", url="https://x"))["url"] == "https://x"
    lib.close()


def test_a_chosen_folder_is_never_swapped_for_another_drive():
    with pytest.raises(ValueError, match="Choose another folder"):
        fetch.choose_folder("C:\\Mine", 5 * GB, drives=[], free=spaces(c=8))
    assert fetch.choose_folder("C:\\Mine", 5 * GB, drives=[], free=spaces(c=30)) == "C:\\Mine"


def test_a_session_remembers_its_folder(library):
    sid = library.add_session("s", "", url="https://x", folder="D:\\Streams")
    assert library.session(sid)["folder"] == "D:\\Streams"


def test_one_job_per_stream(tmp_path, monkeypatch):
    from clipstudio import worker
    monkeypatch.setenv("CLIPSTUDIO_DATA", str(tmp_path))
    first = worker.hold_session(7)
    assert first
    assert worker.hold_session(7) is None
    assert worker.hold_session(8)
    first.close()
    assert worker.hold_session(7)


def test_a_paused_job_tree_is_frozen_and_stop_ends_all_of_it(tmp_path):
    """Pause must freeze the worker and what it started (FFmpeg), and Stop must end both even while paused."""
    import subprocess
    import sys
    import time
    from clipstudio.ui.jobs import ProcessGroup
    group = ProcessGroup()
    if not group.can_pause():
        pytest.skip("pausing needs Windows")
    out = tmp_path / "ticks.txt"
    child = "import sys,time\nwhile 1:\n    open(sys.argv[1],'a').write('c')\n    time.sleep(.05)\n"
    parent = ("import subprocess,sys,time\nsubprocess.Popen([sys.executable,'-c',%r,sys.argv[1]])\n"
              "while 1:\n    open(sys.argv[1],'a').write('p')\n    time.sleep(.05)\n") % child
    proc = subprocess.Popen([sys.executable, "-c", parent, str(out)])
    group.add(proc.pid)
    try:
        for _ in range(100):
            if out.exists() and "c" in out.read_text():
                break
            time.sleep(.05)
        assert group.pause(True)
        time.sleep(.3)
        before = out.read_text()
        time.sleep(.6)
        assert out.read_text() == before
        assert group.pause(False)
        time.sleep(.4)
        assert len(out.read_text()) > len(before)
        group.pause(True)
    finally:
        group.kill()
    proc.wait(5)
    assert group.pids() == []


def test_overlapping_clips_recognise_each_second_once(tmp_path, monkeypatch):
    from clipstudio import transcribe
    reads = []

    def fake(model, source, start, length, *a, **k):
        reads.append((round(start, 1), round(start + length, 1)))
        return [{"w": "w%d" % t, "s": t, "e": t + .5} for t in range(int(start) + 1, int(start + length))], "hi"

    monkeypatch.setattr(transcribe, "transcribe_window", fake)
    path = str(tmp_path / "s1.words.json")
    first, _ = transcribe.Transcript(path, "k").get(None, "x", 100, 40)
    assert [w["s"] for w in first] == list(range(100, 140))
    second, _ = transcribe.Transcript(path, "k").get(None, "x", 120, 40)     # half of it was read already
    assert [w["s"] for w in second] == list(range(120, 160))
    assert reads[1][0] >= 138 and len(reads) == 2
    transcribe.Transcript(path, "k").get(None, "x", 110, 20)
    assert len(reads) == 2                                                   # nothing new to read
    transcribe.Transcript(path, "other settings").get(None, "x", 110, 20)
    assert len(reads) == 3


def test_a_vertical_recording_is_used_whole_even_with_a_webcam_marked():
    """A vertical stream already has its webcam on top; stacking it again would show the face twice."""
    cam = (0, 0, 1080, 600)
    assert "vstack" not in render.layout_filter("auto", (1080, 1920), cam)
    assert "[game][cam]overlay" in render.layout_filter("auto", (1920, 1080), (1500, 0, 420, 240))
    assert render.enlargement("auto", (1080, 1920), facecam=cam) == 1.0


def test_shorts_captions_are_the_default_and_break_on_time():
    style = captions.style_of({})
    assert style["preset"] == "shorts" and style["upper"] and style["words"] == 3
    slow = [{"w": "a%d" % i, "s": i * 0.8, "e": i * 0.8 + 0.5} for i in range(3)]
    assert [len(x) for x in captions.group_words(slow, 3, max_span=1.4)] == [2, 1]
    assert [len(x) for x in captions.group_words(slow, 3)] == [3]
    ass = captions.build_ass([{"w": "no", "s": 0.0, "e": 0.3}, {"w": "way", "s": 0.3, "e": 0.6}], 0.0, 2.0, style)
    assert "NO WAY" in ass and "Style: Cap,Arial,100," in ass


def test_caption_places_and_the_middle_sits_between_webcam_and_game():
    style = captions.style_of({})
    assert style["place"] == "middle"
    stacked = captions.caption_y(style, stacked=True)
    bottom_of_text, top_of_text = 1920 - stacked, 1920 - stacked - style["size"] * 1.2
    assert top_of_text < captions.SEAM < bottom_of_text            # the line crosses the webcam / game seam
    assert captions.caption_y(style) == int(960 - style["size"] * .6)
    assert captions.caption_y({**style, "place": "bottom"}) < captions.caption_y(style) < \
        captions.caption_y({**style, "place": "top"})
    assert captions.caption_y({**style, "place": "custom", "y": 777}) == 777
    assert captions.style_of({"caption_style": {"y": 900}})["place"] == "custom"     # older saved heights stay put
    assert captions.tally_y(style, stacked=True) > 1920 - stacked           # the kill counter moves under the caption
    ass = captions.build_ass([{"w": "hi", "s": 0, "e": .3}], 0, 1, style, stacked=True)
    assert ",2,70,70,%d,1" % stacked in ass


def test_the_webcam_is_found_around_the_face_that_stays_put():
    import numpy as np
    from clipstudio import facefind
    rng = np.random.default_rng(1)
    frames = rng.integers(0, 255, (12, 540, 960), dtype=np.uint8)        # a busy, changing game
    frames[:, 300:480, 20:260] = 90                                      # the webcam, with a bright border
    frames[:, 300:302, 20:260] = frames[:, 478:480, 20:260] = 250
    frames[:, 300:480, 20:22] = frames[:, 300:480, 258:260] = 250
    edges = facefind.steady_edges(frames)
    box = facefind.webcam_box(edges, (120, 350, 40, 40), frames.shape[1:])
    assert all(abs(a - b) <= 8 for a, b in zip(box, (20, 300, 240, 180)))     # on the border, a few pixels in
    hits = [(i, 120 + i % 2, 350, 40, 40) for i in range(6)] + [(3, 700, 100, 50, 50)]
    assert facefind.streamer_face(hits, frames.shape[1:]) == (120, 350, 40, 40)
    assert facefind.streamer_face(hits[:2], frames.shape[1:]) is None    # two sightings are not a streamer


def test_the_webcam_spots_follow_a_moved_webcam_and_skip_a_picture_shown_for_a_while():
    from clipstudio import facefind
    main = [(i, 200, 580, 70, 70) for i in range(4, 30)]
    moved = [(i, 205, 510, 72, 72) for i in range(32, 40)]
    picture = [(i, 1590, 170, 75, 75) for i in range(10, 16)]      # a face on screen for a few minutes, far away
    in_game = [(i, 900, 500, 140, 140) for i in (5, 6)]               # same frames as the webcam: another face
    spots = facefind.streamer_spots(main + moved + picture + in_game)
    assert [len(s["frames"]) for s in spots] == [26, 8]
    assert facefind.median_face(spots[1])[:2] == (205, 510)


def test_the_webcam_is_the_still_patch_around_the_face():
    import numpy as np
    from clipstudio import facefind
    rng = np.random.default_rng(3)
    frames = rng.integers(0, 255, (10, 1080, 1920), dtype=np.uint8)    # the game: never the same twice
    frames[:, 480:740, 0:384] = rng.integers(40, 60, (480 - 220, 384), dtype=np.uint8)   # the webcam's still room
    box = facefind.still_box(frames, (200, 580, 70, 70), (1080, 1920))
    assert box and all(abs(a - b) <= 12 for a, b in zip(box, (0, 480, 384, 260)))


def test_each_clip_gets_the_webcam_box_from_its_moment(tmp_path, monkeypatch):
    from clipstudio import facefind
    monkeypatch.setenv("CLIPSTUDIO_DATA", str(tmp_path))
    facefind.save_timeline(7, (0, 480, 384, 260), [(100.0, (12, 409, 384, 260)), (5000.0, (0, 480, 384, 260))])
    assert facefind.box_at(7, (0, 480, 384, 260), 300.0) == (12, 409, 384, 260)
    assert facefind.box_at(7, (0, 480, 384, 260), 4000.0) == (0, 480, 384, 260)
    assert facefind.box_at(7, (4, 462, 404, 296), 300.0) == (4, 462, 404, 296)    # a box drawn by hand wins
    facefind.clear_timeline(7)
    assert facefind.box_at(7, (0, 480, 384, 260), 300.0) == (0, 480, 384, 260)


def test_shorts_moments_see_the_picture_not_just_loudness():
    """Loud over an idle picture is pushed down; loud with a busy picture (a fight) counts fully; movement alone adds
    only a little. Without the picture nothing changes."""
    n = 1800
    loud = np.full(n, -30.0)
    loud[600:604] = -6.0                                   # very loud, but the picture is idle (a lobby, a menu)
    loud[1200:1204] = -6.0                                 # just as loud, in a fight on screen
    motion = np.full(n, 12.0)
    newness = np.full(n, 10.0)
    motion[580:640], newness[580:640] = 1.0, 2.0
    motion[1190:1215] = 45.0
    motion[900:915] = 45.0                                 # a quiet stretch with lots of movement (a walk, a run)
    picture = {"motion": motion, "newness": newness}
    blind = detect.score_moments(loud, [], [], n)
    seeing = detect.score_moments(loud, [], [], n, picture=picture)
    assert abs(blind["curve"][602] - blind["curve"][1202]) < .5          # by sound alone the two are the same
    assert seeing["curve"][602] < .5 * seeing["curve"][1202]             # seeing them, the idle one drops
    assert seeing["curve"][907] < seeing["curve"][1202]                  # movement alone does not beat a loud fight
    picks = detect.pick_moments(seeing, n, limit=1)
    assert 1195 <= picks[0]["peak"] <= 1210 and "Lots happening on screen" in picks[0]["reasons"]
