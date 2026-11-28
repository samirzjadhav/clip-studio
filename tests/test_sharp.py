"""The quick 360p copy first, the 1440p copy alongside (sharp.py)."""
import json
import os

import pytest

from clipstudio import cleanup, facefind, fetch, media, sharp, worker
from clipstudio.db import Library
from clipstudio.editor import signals

SIZES = {"quick": (640, 360), "sharp": (2560, 1440)}


@pytest.fixture
def stream(tmp_path, monkeypatch):
    """A downloaded stream whose source is still its quick copy, waiting for the sharp one."""
    quick = tmp_path / "Stream [abc].360p.mp4"
    quick.write_bytes(b"q" * 10)
    library = Library(str(tmp_path / "library.db"))
    sid = library.add_session("Stream", str(quick), url="https://youtu.be/abc", folder=str(tmp_path))
    library.update_session(sid, reader=str(quick), facecam="468,0,172,141", view="0,0,640,360")
    monkeypatch.setattr(media, "probe", lambda path: dict(zip(("width", "height"), SIZES[
        "sharp" if "1440" in os.path.basename(path) else "quick"]), duration=600.0))
    sharp.start(sid, "https://youtu.be/abc", str(tmp_path), SIZES["quick"], "abc")
    return library, sid, tmp_path


def sharp_file(folder):
    path = folder / "Stream [abc].1440p.mp4"
    path.write_bytes(b"s" * 100)
    return str(path)


def test_scale_box():
    assert sharp.scale_box("468,0,172,141", 4, 4) == "1872,0,688,564"
    assert sharp.scale_box("none", 4, 4) == "none"
    assert sharp.scale_box("", 4, 4) == ""


def test_switch_scales_boxes_and_keeps_what_was_read(stream):
    library, sid, folder = stream
    quick = library.session(sid)["source"]
    facefind.save_timeline(sid, (468, 0, 172, 141), [(10.0, (468, 0, 172, 141)), (300.0, (400, 10, 170, 140))])
    with open(worker.longform_speech_file(sid), "w", encoding="utf-8") as f:
        json.dump({"source": quick, "duration": 600.0, "spoken": [[1, 2]]}, f)
    os.makedirs(os.path.dirname(signals.track_path(sid)), exist_ok=True)
    chunk = os.path.join(os.path.dirname(signals.track_path(sid)), "chunk-0.json")
    with open(chunk, "w", encoding="utf-8") as f:
        json.dump({"key": signals.source_key(quick) + "|speech", "events": []}, f)
    path = sharp_file(folder)

    sharp.switch(library, sid, path)

    s = library.session(sid)
    assert s["source"] == path and s["reader"] == quick       # the quick copy stays, for reading the screen
    assert s["facecam"] == "1872,0,688,564" and s["view"] == "0,0,2560,1440"
    box, timeline = facefind.load_timeline(sid, (1872, 0, 688, 564))
    assert box == (1872, 0, 688, 564) and timeline[1] == (300.0, (1600, 40, 680, 560))
    with open(worker.longform_speech_file(sid), encoding="utf-8") as f:
        assert json.load(f)["source"] == path       # the same sound: no second transcription
    with open(chunk, encoding="utf-8") as f:
        assert json.load(f)["key"] == signals.source_key(path) + "|speech"
    assert sharp.pending(sid) is None


def test_no_webcam_stays_no_webcam(stream):
    library, sid, folder = stream
    library.update_session(sid, facecam="none")
    sharp.switch(library, sid, sharp_file(folder))
    assert library.session(sid)["facecam"] == "none"


def test_wait_downloads_it_when_nothing_else_is(stream, monkeypatch):
    library, sid, folder = stream
    seen = []

    def download(url, into, on_progress):
        on_progress(.5, "half")
        seen.append(url)
        return sharp_file(folder)
    monkeypatch.setattr(fetch, "download", download)
    s = sharp.wait(library, sid, held=True)
    assert seen == ["https://youtu.be/abc"]
    assert s["source"].endswith("1440p.mp4") and s["facecam"] == "1872,0,688,564"
    assert sharp.pending(sid) is None


def test_export_waits_then_switches(stream, monkeypatch):
    library, sid, folder = stream
    sharp.update(sid, path=sharp_file(folder), value=1.0)      # downloaded by the side job, not switched yet
    monkeypatch.setattr(worker, "say", lambda **m: None)
    assert worker.sharp_source(library, sid)["source"].endswith("1440p.mp4")


def test_nothing_waits_once_switched(stream):
    library, sid, folder = stream
    sharp.clear(sid)
    assert sharp.wait(library, sid)["source"].endswith("360p.mp4")


def test_a_failed_download_is_kept_for_a_retry(stream, monkeypatch):
    library, sid, folder = stream

    def broken(*a, **k):
        raise RuntimeError("ERROR: HTTP Error 403")
    monkeypatch.setattr(fetch, "download", broken)
    monkeypatch.setattr(worker, "say", lambda **m: None)
    assert worker.do_sharp(library, sid) == 1
    assert sharp.pending(sid)["error"]
    assert library.session(sid)["source"].endswith("360p.mp4")


def test_fetch_gets_the_quick_copy_first(tmp_path, monkeypatch):
    library = Library(str(tmp_path / "library.db"))
    sid = library.add_session("Stream", "", url="https://youtu.be/abc", folder=str(tmp_path))
    said = []
    monkeypatch.setattr(worker, "say", lambda **m: said.append(m))
    monkeypatch.setattr(worker, "check_plan", lambda *a: None)
    monkeypatch.setattr(fetch, "inspect", lambda url: {"id": "abc", "title": "Stream", "duration": 600})
    monkeypatch.setattr(fetch, "choose_folder", lambda *a, **k: str(tmp_path))
    monkeypatch.setattr(fetch, "youtube_chat", lambda *a: [])
    quick = tmp_path / "Stream [abc].360p.mp4"
    quick.write_bytes(b"q")
    monkeypatch.setattr(fetch, "download_quick_copy", lambda url, folder, on_progress: str(quick))
    monkeypatch.setattr(fetch, "download", lambda *a, **k: pytest.fail("the 1440p copy is the side job's"))
    monkeypatch.setattr(media, "probe", lambda path: {"width": 640, "height": 360, "duration": 600.0})
    monkeypatch.setattr(worker, "do_analyze", lambda library, sid: 0)
    assert worker.do_fetch(library, sid) == 0
    s = library.session(sid)
    assert s["source"] == s["reader"] == str(quick)
    assert {"start": "sharp"} in said
    assert sharp.pending(sid)["quick"] == [640, 360]


def test_fetch_falls_back_to_the_sharp_copy_first(tmp_path, monkeypatch):
    library = Library(str(tmp_path / "library.db"))
    sid = library.add_session("Stream", "", url="https://youtu.be/abc", folder=str(tmp_path))
    monkeypatch.setattr(worker, "say", lambda **m: None)
    monkeypatch.setattr(worker, "check_plan", lambda *a: None)
    monkeypatch.setattr(fetch, "inspect", lambda url: {"id": "abc", "title": "Stream", "duration": 600})
    monkeypatch.setattr(fetch, "choose_folder", lambda *a, **k: str(tmp_path))
    monkeypatch.setattr(fetch, "youtube_chat", lambda *a: [])

    def no_quick(*a, **k):
        raise RuntimeError("no small format")
    monkeypatch.setattr(fetch, "download_quick_copy", no_quick)
    monkeypatch.setattr(fetch, "download", lambda url, folder, on_progress: str(tmp_path / "big.mp4"))
    monkeypatch.setattr(fetch, "download_reader_copy", lambda url, folder: str(tmp_path / "small.mp4"))
    monkeypatch.setattr(worker, "do_analyze", lambda library, sid: 0)
    assert worker.do_fetch(library, sid) == 0
    assert library.session(sid)["source"].endswith("big.mp4")
    assert sharp.pending(sid) is None


def test_removing_a_stream_takes_its_unfinished_download(stream):
    library, sid, folder = stream
    part = folder / "Stream [abc].f271.webm.part"
    part.write_bytes(b"x")
    recordings, exports, own = cleanup.stream_files(library, sid)
    assert str(part) in own and sharp.marker_file(sid) in own


def test_a_start_line_runs_the_download_beside_the_queue(monkeypatch):
    from clipstudio.ui.jobs import Jobs
    jobs = Jobs()
    started = []
    monkeypatch.setattr(jobs, "add_side", lambda job, target: started.append((job, target)))

    class Proc:
        def readAllStandardOutput(self):
            return b'{"stage": "Reading audio", "value": 0.1}\n{"start": "sharp"}\n'
    jobs.current, jobs.proc = ("fetch", 7), Proc()
    jobs._read()
    assert started == [("sharp", 7)] and jobs.final == {}


def test_background_captions_make_the_switch_between_clips(stream, monkeypatch):
    """Captions hold the stream for hours: a downloaded 1440p copy must not wait for them."""
    from clipstudio import analyze
    library, sid, folder = stream
    sharp.update(sid, path=sharp_file(folder), value=1.0)
    library.replace_clips(sid, [{"start": 0, "end": 5, "peak": 1, "score": 5, "reasons": [], "title": "a",
                                 "words": [], "captioned": False}])
    sources = []
    monkeypatch.setattr(analyze, "caption_stored", lambda library, sid, cid, *a, **k: (
        sources.append(library.session(sid)["source"]), library.update_clip(cid, captioned="1")))
    monkeypatch.setattr("clipstudio.transcribe.load_model", lambda name: object())
    monkeypatch.setattr("clipstudio.transcribe.caption_setup", lambda settings, background=False: ("x", False))
    analyze.caption_rest(library, sid)
    assert sources and sources[0].endswith("1440p.mp4") and sharp.pending(sid) is None
    assert library.session(sid)["facecam"] == "1872,0,688,564"


def test_nothing_switches_before_the_download_is_done(stream):
    library, sid, folder = stream
    assert not sharp.switch_if_ready(library, sid)
    assert library.session(sid)["source"].endswith("360p.mp4")


def test_a_new_stream_never_inherits_a_removed_streams_long_video(tmp_path):
    """Stream numbers are used again: a long video once planned itself from a removed stream's event track."""
    from clipstudio import cleanup
    from clipstudio.editor import model
    library = Library(str(tmp_path / "library.db"))
    old = library.add_session("Phantom Blade", "old.mp4")
    os.makedirs(os.path.dirname(signals.track_path(old)), exist_ok=True)
    with open(signals.track_path(old), "w", encoding="utf-8") as f:
        json.dump({"key": "x", "duration": 4162.0, "events": [{"kind": "talk"}]}, f)
    assert signals.load(old, 4162.0) and signals.load(old, 16654.0) is None     # another length: not this stream's
    assert os.path.dirname(signals.track_path(old)) in cleanup.stream_files(library, old)[2]
    library.delete_session(old)
    new = library.add_session("GTA VI", "new.mp4")
    assert new == old and signals.load(new) is None and model.load(new) is None


def test_the_event_track_context_reads_a_real_stream_row(stream):
    """A sqlite row has no .get: this once stopped every rebuild of the event track."""
    library, sid, folder = stream
    library.update_session(sid, game="GTA VI")
    ctx = worker.event_context(library, sid)
    assert ctx["game_name"] == "GTA VI" and ctx["duration"] == 600.0
