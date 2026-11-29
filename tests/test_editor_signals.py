"""The event track: cached 10-minute chunks that survive cancelling, joined edges, and what each analyzer finds."""
import numpy as np
import pytest

from clipstudio.editor import signals


class Counting(signals.Analyzer):
    name, version = "count", 1

    def __init__(self, stop_after=None):
        self.calls, self.stop_after = [], stop_after

    def run(self, ctx, a, b):
        if self.stop_after is not None and len(self.calls) >= self.stop_after:
            raise KeyboardInterrupt("cancelled")             # the job is killed part way
        self.calls.append(a)
        return [signals.event("speech", 10 if a == 0 else a, b, .9, self.name)]   # one talk across every edge


def ctx(duration=2500.0, **more):
    return dict({"duration": duration, "key": "size-date", "source": "v.mp4"}, **more)


def test_a_cancelled_build_carries_on_from_the_first_chunk_not_done():
    first = Counting(stop_after=2)
    with pytest.raises(KeyboardInterrupt):
        signals.build(7, ctx(), [first])
    assert first.calls == [0.0, 600.0]
    second = Counting()
    events = signals.build(7, ctx(), [second])
    assert second.calls == [1200.0, 1800.0, 2400.0]           # the two finished chunks came from the cache
    talk = [e for e in events if e["kind"] == "speech"]
    assert [(e["start"], e["end"]) for e in talk] == [(10.0, 2500.0)]       # joined across every chunk edge
    assert signals.load(7)[0]["id"] == "e1"


def test_a_new_version_or_new_inputs_redo_only_that_analyzer():
    signals.build(8, ctx(1200), [Counting()])
    newer = Counting()
    newer.version = 2
    signals.build(8, ctx(1200), [newer])
    assert len(newer.calls) == 2
    again = Counting()
    again.version = 2
    signals.build(8, ctx(1200), [again])
    assert again.calls == []
    game = signals.Game()
    found = signals.build(8, ctx(1200, game_events=[{"t": 100.0, "kind": "kill", "label": "Boss down"}]), [game])
    assert [(e["kind"], e["data"]["label"]) for e in found] == [("kill", "Boss down")]
    found = signals.build(8, ctx(1200, game_events=[{"t": 100.0, "kind": "kill"}, {"t": 700.0, "kind": "death"}]),
                          [signals.Game()])
    assert [e["kind"] for e in found] == ["kill", "death"]     # new clips found more events: not stale


def test_speech_gives_talk_and_the_silences_between():
    sp = signals.Speech()
    c = ctx(600, speech=[(5, 20), (21, 30), (60, 70)])
    sp.prepare(c)
    got = [(e["kind"], e["start"], e["end"]) for e in sp.run(c, 0, 600)]
    assert ("silence", 30, 60) in got and ("silence", 0, 5) in got and ("silence", 70, 600) in got
    assert ("silence", 20, 21) not in got                    # a 1 s pause is not a silence


def test_sounds_and_loudness_with_loudness_marked_weak():
    lanes = {k: np.zeros(600) for k in ("laugh", "shout", "cheer", "gun", "boom")}
    lanes["laugh"][100:103] = .7
    loud = np.full(600, -30.0)
    loud[300] = -10.0
    c = ctx(600, lanes=lanes, loud=loud)
    laugh = signals.Sound().run(c, 0, 600)
    assert [(e["kind"], e["start"], e["confidence"]) for e in laugh] == [("laugh", 100, .7)]
    jump = signals.Loud().run(c, 0, 600)
    assert [(e["kind"], e["start"]) for e in jump] == [("loud jump", 300)] and jump[0]["confidence"] <= .3


def frames(n, still=(), cam_moves=(), dark=False):
    rng = np.random.default_rng(1)
    base = rng.integers(40, 200, (108, 192, 3)).astype(np.uint8)
    out = []
    for i in range(n):
        f = base.copy() if i in still else rng.integers(40, 200, (108, 192, 3)).astype(np.uint8)
        if dark and i in still:
            f = (f // 12).astype(np.uint8)
        if i in cam_moves:
            f[:30, 150:] = rng.integers(0, 255, (30, 42, 3))
        elif out:
            f[:30, 150:] = out[-1][1][:30, 150:]
        out.append((i * .5, f))
    return out


def test_still_screens_and_webcam_movement_from_frames():
    mask = np.ones((108, 192), bool)
    mask[:30, 150:] = False                                    # the webcam corner
    got = signals.picture_events(frames(40, still=range(10, 20)), mask)
    still = [e for e in got if e["kind"] == "still screen"]
    assert len(still) == 1 and still[0]["start"] == pytest.approx(5.5) and still[0]["end"] == pytest.approx(10.0)
    assert still[0]["data"]["looks"] == "menu, map or a held picture"
    moving = signals.picture_events(frames(40, cam_moves=range(30, 34)), mask)
    assert any(e["kind"] == "webcam movement" and 14 <= e["start"] <= 15.5 for e in moving)
    black = signals.picture_events(frames(40, still=range(10, 20), dark=True), mask)
    assert any(e["data"].get("looks") == "black or loading" for e in black)


def test_scdet_lines_are_read_with_the_chunk_offset():
    text = "[Parsed_scdet_4 @ 0] lavfi.scd.score: 17.797, lavfi.scd.time: 2\nother\n" \
           "[Parsed_scdet_4 @ 0] lavfi.scd.score: 31.5, lavfi.scd.time: 410.3"
    assert signals.parse_scdet(text, 600) == [(602.0, 17.797), (1010.3, 31.5)]


def test_overlapping_finds_events_under_a_decision():
    evs = [{"kind": "laugh", "start": 10, "end": 12}, {"kind": "speech", "start": 30, "end": 40}]
    assert [e["kind"] for e in signals.overlapping(evs, 11, 31)] == ["laugh", "speech"]
    assert signals.overlapping(evs, 13, 29) == []


def test_words_are_read_only_where_there_is_talk_busiest_chunk_first(tmp_path, monkeypatch):
    from clipstudio import transcribe
    from clipstudio.editor import words
    reads = []

    def fake_window(model, source, start, length, *a, **k):
        reads.append(round(start, 1))
        return [{"w": "bhai", "s": start + 2, "e": start + 2.4}], "hi"
    monkeypatch.setattr(transcribe, "transcribe_window", fake_window)
    events = [{"kind": "speech", "start": 30, "end": 40}, {"kind": "speech", "start": 40.5, "end": 50},
              {"kind": "speech", "start": 700, "end": 710}, {"kind": "death", "start": 705, "end": 706}]
    t = transcribe.Transcript(str(tmp_path / "w.json"), "k")
    assert words.order(events, 1200)[0] == 600.0                    # the chunk with the death goes first
    assert words.stretches(events, 0, 600) == [(29.7, 50.3)]        # near talk joined and padded
    read = words.read_all(t, None, "v.mp4", events, 1200)
    assert reads[0] > 600 and len(reads) == 2 and read == pytest.approx(20.6 + 10.6, abs=.1)
    assert words.coverage(t, events) == pytest.approx(1.0)
    assert words.read_all(t, None, "v.mp4", events, 1200) == 0       # all read: nothing again


def test_teammates_come_from_a_second_audio_track_only(tmp_path):
    import subprocess
    from clipstudio.paths import tool
    one = signals.Team()
    assert one.run(ctx(600, audio_tracks=1), 0, 600) == []          # one track: nothing to tell apart
    path = str(tmp_path / "two.mkv")
    subprocess.run([tool("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=160x90:d=6",
                    "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono", "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono",
                    "-map", "0", "-map", "1", "-map", "2", "-t", "6", "-c:v", "libx264", "-c:a", "aac", path],
                   check=True)
    seen = []
    team = signals.Team()
    team.regions = lambda c, a, b: seen.append((a, b)) or [(1.0, 2.5)]
    got = team.run(ctx(6, audio_tracks=2, source=path), 0, 6)
    assert [(e["kind"], e["start"], e["data"]["track"]) for e in got] == [("teammate talk", 1.0, 1)] and seen


def test_every_yamnet_class_the_app_reads_has_the_right_name():
    from clipstudio import sound
    from clipstudio.editor import yamnet
    names = yamnet.names()
    assert {names[i] for i in sound.GROUPS["laugh"]} == {"Laughter", "Giggle", "Snicker", "Belly laugh",
                                                          "Chuckle, chortle"}
    assert {names[i] for i in sound.GROUPS["shout"]} == {"Shout", "Bellow", "Whoop", "Yell", "Screaming"}
    assert [names[i] for i in sound.GROUPS["boom"]] == ["Explosion"]
    assert names[421] == "Gunshot, gunfire" and names[132] == "Music"
    assert names[48] == "Walk, footsteps" and names[276] == "Scary music" and names[480] == "Creak"


def test_ambience_turns_yamnet_scores_into_events(monkeypatch):
    from clipstudio import media
    from clipstudio.editor import yamnet
    amb = signals.Ambience()
    amb.kinds = dict(yamnet.AMBIENCE)

    class Fake:
        def run(self, outputs, feed):
            rows = np.zeros((int(feed["waveform"].size / 16000 / .48), 521), np.float32)
            rows[20:26, 48] = .5                     # footsteps from about 10 s to 13 s
            return [rows]
    amb.session = Fake()
    monkeypatch.setattr(media, "audio_window", lambda *a, **k: np.zeros(16000 * 60, np.float32))
    got = amb.run(ctx(60, source="v.mp4"), 600, 660)
    assert [(e["kind"], round(e["start"]), e["data"]["checked"]) for e in got] == [("footsteps", 610, "not by ear")]
