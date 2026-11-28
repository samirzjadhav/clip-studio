"""Cleanup removes only the app's own leftovers, and AI upscaling picks a sensible size."""
import os
import time

import pytest

from clipstudio import cleanup, edit, transcribe, upscale
from clipstudio.db import Library
from clipstudio.settings import Settings


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CLIPSTUDIO_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("CLIPSTUDIO_EXPORTS", str(tmp_path / "exports"))
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "shared"))
    monkeypatch.setattr("clipstudio.fetch.fixed_drives", lambda: [])
    monkeypatch.setattr("clipstudio.transcribe.strong_pc", lambda: False)     # Auto is Standard on an average PC
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_path / "temp"))
    os.makedirs(tmp_path / "temp")
    return tmp_path


def touch(path, age=0.0, size=10):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"x" * size)
    stamp = time.time() - age
    os.utime(path, (stamp, stamp))
    return path


DAY = 24 * 3600


def test_unused_speech_models_go_and_used_ones_move_out_of_the_shared_folder(home):
    settings = Settings(str(home / "s.json"))
    for name in ("large-v3-turbo", "small", "base", "medium"):
        touch(str(home / "shared" / transcribe.cache_name(name) / "model.bin"))
    touch(str(home / "shared" / "models--someone--else" / "model.bin"))
    freed = cleanup.models(settings)
    kept = set(os.listdir(transcribe.models_dir()))
    assert kept == {transcribe.cache_name("large-v3-turbo"), transcribe.cache_name("base")}
    assert freed == 20                                              # small and medium
    assert os.listdir(home / "shared") == ["models--someone--else"]     # another app's model is never touched


def test_english_captions_keep_the_translation_model(home):
    settings = Settings(str(home / "s.json"))
    settings.set("caption_mode", "english")
    assert "medium" in cleanup.needed_models(settings)


def test_partial_downloads_stay_only_while_their_stream_waits(home):
    library = Library(str(home / "lib.db"))
    settings = Settings(str(home / "s.json"))
    folder = home / "dl"
    settings.set("downloads_folder", str(folder))
    library.add_session("waiting", "", url="https://www.youtube.com/watch?v=AAAAAAAAAAA", folder=str(folder))
    keep = touch(str(folder / "Stream [AAAAAAAAAAA].f299.mp4.part"), DAY)
    gone = touch(str(folder / "Old [BBBBBBBBBBB].f299.mp4.part"), DAY)
    gone_temp = touch(str(folder / "Old [BBBBBBBBBBB].temp.mp4"), DAY)
    fresh = touch(str(folder / "Busy [CCCCCCCCCCC].f140.m4a.part"))     # still being written
    finished = touch(str(folder / "Done [DDDDDDDDDDD].mp4"), DAY)
    cleanup.partial_downloads(library, settings)
    assert os.path.exists(keep) and os.path.exists(fresh) and os.path.exists(finished)
    assert not os.path.exists(gone) and not os.path.exists(gone_temp)


def test_crashed_exports_and_orphans_go(home):
    library = Library(str(home / "lib.db"))
    settings = Settings(str(home / "s.json"))
    sid = library.add_session("alive", "v.mp4")
    data = home / "data"
    alive = touch(str(data / "thumbs" / ("s%d.jpg" % sid)))
    orphan = touch(str(data / "thumbs" / ("s%d_40.jpg" % (sid + 7))))
    old_temp = touch(str(home / "temp" / "clipstudio123" / "captions.ass"), DAY)
    os.utime(home / "temp" / "clipstudio123", (time.time() - DAY,) * 2)
    part = touch(str(home / "exports" / "clip.mp4.part.mp4"), DAY)
    clip = touch(str(home / "exports" / "clip.mp4"), DAY)
    old_tool = touch(str(data / "tools" / "realesrgan-20200101" / "a.exe"))
    new_tool = touch(str(data / "tools" / upscale.NAME / "realesrgan-ncnn-vulkan.exe"))
    cleanup.full(library, settings)
    assert os.path.exists(alive) and os.path.exists(clip) and os.path.exists(new_tool)
    for path in (orphan, part, old_tool, str(home / "temp" / "clipstudio123")):
        assert not os.path.exists(path), path


def test_ai_scale_only_for_low_quality_sources():
    assert upscale.scale_for((360, 640), 3.0) == 3
    assert upscale.scale_for((640, 360), 1.69) == 2
    assert upscale.scale_for((480, 854), 4.0) == 4
    assert upscale.scale_for((1920, 1080), 1.78) == 0           # already good: the fast filters are enough
    assert upscale.scale_for((720, 1280), 1.2) == 0             # hardly enlarged


def test_shifted_clip_keeps_every_time_relative():
    clip = {"start": 100.0, "end": 130.0, "words": [{"w": "hi", "s": 101.0, "e": 101.5}],
            "edit": {"cuts": [[110, 112]], "mute": [[120, 121]], "pan": 0.3}}
    moved = edit.shifted(clip, 100.0)
    assert (moved["start"], moved["end"]) == (0.0, 30.0)
    assert moved["edit"]["cuts"] == [[10, 12]] and moved["edit"]["mute"] == [[20, 21]] and moved["edit"]["pan"] == .3
    assert moved["words"][0]["s"] == 1.0
    assert edit.length(moved) == edit.length(clip)


def _snapshot(name, size):
    folder = os.path.join(transcribe.models_dir(), transcribe.cache_name(name), "snapshots", "abc")
    os.makedirs(folder)
    with open(os.path.join(folder, "config.json"), "w") as f:
        f.write("{}")
    if size is not None:
        with open(os.path.join(folder, "model.bin"), "wb") as f:
            f.truncate(size)
    return folder


def test_a_cut_off_model_download_is_seen_and_removed(home):
    assert transcribe.model_complete("small")                   # not downloaded yet is fine
    _snapshot("small", None)                                    # download stopped before model.bin
    assert not transcribe.model_complete("small")
    transcribe.forget("small")
    assert not os.path.exists(os.path.join(transcribe.models_dir(), transcribe.cache_name("small")))
    _snapshot("base", 2 << 20)
    assert transcribe.model_complete("base")


def test_a_broken_model_is_downloaded_once_more_then_explained(home, monkeypatch):
    import sys
    import types
    calls = []

    class Whisper:
        def __init__(self, name, **kw):
            calls.append(name)
            raise RuntimeError("Unable to open file 'model.bin' in model 'x'")

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=Whisper))
    monkeypatch.setattr(transcribe, "has_cuda", lambda: False)
    _snapshot("small", 2 << 20)
    with pytest.raises(RuntimeError, match="did not download completely"):
        transcribe.load_model("small")
    assert calls == ["small", "small"]
    assert not os.path.exists(os.path.join(transcribe.models_dir(), transcribe.cache_name("small")))


def test_auto_caption_quality_picks_studio_only_on_a_strong_pc(home, monkeypatch):
    settings = Settings(str(home / "s.json"))
    monkeypatch.setattr("clipstudio.voice.available", lambda: True)
    assert transcribe.caption_setup(settings) == ("large-v3-turbo", False)       # the usual pipeline
    monkeypatch.setattr("clipstudio.transcribe.strong_pc", lambda: True)
    assert transcribe.caption_setup(settings) == ("large-v3", True)              # voice separated, large model
    assert "large-v3" in cleanup.needed_models(settings)                         # never deleted while in use
    settings.set("model", "medium")                                              # a choice by hand always wins
    assert transcribe.caption_setup(settings) == ("medium", False)
    settings.set("model", "studio")
    monkeypatch.setattr("clipstudio.voice.available", lambda: False)
    assert transcribe.caption_setup(settings) == ("large-v3", False)             # no separator installed: still runs


def test_hindi_streams_get_the_hinglish_model(home, monkeypatch):
    settings = Settings(str(home / "s.json"))
    monkeypatch.setattr("clipstudio.transcribe.strong_pc", lambda: True)
    monkeypatch.setattr("clipstudio.voice.available", lambda: True)
    settings.set("language", "hi")
    settings.set("roman_script", True)
    assert transcribe.caption_setup(settings) == ("hinglish", False)             # Auto, Hindi in Roman letters
    assert transcribe.caption_setup(settings, background=True) == ("hinglish", False)   # as fast as Standard
    assert "hinglish" in cleanup.needed_models(settings)
    settings.set("model", "ai")
    assert "hinglish" in cleanup.needed_models(settings)                         # what the AI falls back to
    settings.set("roman_script", False)                                          # Devanagari wanted: it can't
    assert transcribe.local_fallback(settings) == "large-v3"
    settings.set("model", "hinglish")
    assert transcribe.caption_setup(settings) == ("large-v3", True)
    settings.set("roman_script", True)
    settings.set("caption_mode", "english")                                      # translation: it can't either
    assert transcribe.caption_setup(settings)[0] != "hinglish"


def test_the_game_announcer_is_taken_out_of_local_captions():
    from clipstudio.gamelines import drop

    def words(text):
        return [{"w": w, "s": i, "e": i + .5} for i, w in enumerate(text.split())]

    said = drop(words("1 enemy remaining, spike down. Hey. Kya maar rahe ho? Last player stand"))
    assert " ".join(w["w"] for w in said) == "Hey. Kya maar rahe ho?"
    said = drop(words("Last round before the switch. We cannot keep our goods after this, spend all. Chalo bhai"))
    assert " ".join(w["w"] for w in said) == "Chalo bhai"
    assert len(drop(words("Pichhe se pada mujhe, spike idhar hai, enemy aa raha"))) == 10    # the streamer's own


def test_a_window_whose_word_timing_crashes_keeps_its_lines_and_tries_another_beam(monkeypatch):
    import numpy as np
    from types import SimpleNamespace as NS

    monkeypatch.setattr(transcribe, "audio_window", lambda *a, **k: np.zeros(16000 * 5, dtype=np.float32))

    def line(text, s):
        return NS(text=text, words=[NS(word=w, start=s + i, end=s + i + .5) for i, w in enumerate(text.split())],
                  avg_logprob=-.2, no_speech_prob=.1, compression_ratio=1.2)

    class Model:
        beams = []

        def transcribe(self, audio, beam_size, **k):
            self.beams.append(beam_size)

            def segments():
                yield line("Arre bhai dekh", 0)
                if beam_size == 5:      # faster-whisper's find_alignment bug on one odd line
                    raise IndexError("boolean index did not match indexed array")
                yield line("chalo chalo", 3)
            return segments(), NS(language="hi")

    model = Model()
    words, _ = transcribe.transcribe_window(model, "rec.mp4", 100.0, 5.0, "hi")
    assert model.beams == [5, 1]
    assert [w["w"] for w in words] == ["Arre", "bhai", "dekh", "chalo", "chalo"]


def test_a_strong_pc_has_many_threads_and_enough_memory(monkeypatch):
    monkeypatch.setattr("clipstudio.transcribe.has_cuda", lambda: False)
    monkeypatch.setattr("os.cpu_count", lambda: 16)
    monkeypatch.setattr("clipstudio.transcribe.ram_gb", lambda: 31.1)
    assert transcribe.strong_pc()
    monkeypatch.setattr("os.cpu_count", lambda: 8)
    assert not transcribe.strong_pc()
    monkeypatch.setattr("clipstudio.transcribe.has_cuda", lambda: True)
    assert transcribe.strong_pc()


def test_the_old_default_model_moves_to_auto_once(home):
    import json
    path = home / "old.json"
    path.write_text(json.dumps({"model": "large-v3-turbo"}))
    settings = Settings(str(path))
    assert settings.get("model") == "auto"
    settings.set("model", "large-v3-turbo")                  # picked by hand afterwards: it stays
    assert Settings(str(path)).get("model") == "large-v3-turbo"
    path.write_text(json.dumps({"model": "medium"}))
    assert Settings(str(path)).get("model") == "medium"


def test_ai_captions_turn_phrases_into_timed_words_and_fall_back_to_local(home, monkeypatch):
    from clipstudio import aicaption
    words = aicaption.to_words([{"start": 1.0, "end": 2.0, "text": "plant karo bhai"},
                                {"start": 0.2, "end": 0.6, "text": "arre"}, {"bad": 1}], 100.0, 30.0)
    assert [w["w"] for w in words] == ["arre", "plant", "karo", "bhai"]
    assert words[1]["s"] == 101.0 and words[-1]["e"] == 102.0
    settings = Settings(str(home / "s.json"))
    settings.set("model", "ai")
    assert transcribe.caption_setup(settings) == ("ai", False)
    assert transcribe.caption_setup(settings, background=True) == ("ai", False)          # AI costs the PC nothing
    assert "large-v3-turbo" in cleanup.needed_models(settings)       # the local stand-in is kept
    # no key: the clip is still captioned, by the local model, and the reason is kept for the progress note
    model = transcribe.AIModel("")
    local = []
    monkeypatch.setattr(transcribe, "load_model", lambda name: local.append(name) or "local")
    real = transcribe.transcribe_window
    monkeypatch.setattr(transcribe, "transcribe_window",
                        lambda m, *a, **k: ([{"w": "hi", "s": 1, "e": 2}], "hi") if m == "local" else real(m, *a, **k))
    words, _ = transcribe.transcribe_window(model, "rec.mp4", 0, 10, "hi")
    assert words and local == ["large-v3-turbo"] and model.fell_back and "Gemini key" in aicaption.last_error


def test_a_busy_or_hanging_gemini_model_is_skipped_and_the_one_that_answers_goes_first(monkeypatch):
    import io
    import urllib.error
    from clipstudio import aicaption
    monkeypatch.setattr(aicaption, "models", lambda key: ["busy", "hangs", "good"])
    monkeypatch.setattr(aicaption.time, "sleep", lambda s: None)
    calls = []

    def fake(url, key, body=None, timeout=120):
        model = url.split("/models/")[1].split(":")[0]
        calls.append(model)
        if model == "busy":
            raise urllib.error.HTTPError(url, 503, "busy", {}, io.BytesIO(b"high demand"))
        if model == "hangs":
            raise TimeoutError("timed out")
        return {"candidates": [{"content": {"parts": [{"text": "[]"}]}}]}
    monkeypatch.setattr(aicaption, "_call", fake)
    aicaption._worked.clear()
    assert aicaption.ask("k", b"ogg", "p") == []
    assert calls == ["busy", "hangs", "good"]           # each tried once, no waiting on the busy or stuck one
    calls.clear()
    aicaption.ask("k", b"ogg", "p")
    assert calls == ["good"]                            # the model that answered goes first next time


def test_a_used_up_free_tier_rests_instead_of_asking_every_clip(monkeypatch):
    import io
    import urllib.error
    from clipstudio import aicaption
    monkeypatch.setattr(aicaption, "models", lambda key: ["a", "b"])
    monkeypatch.setattr(aicaption.time, "sleep", lambda s: None)
    calls = []

    def limited(url, key, body=None, timeout=120):
        calls.append(url)
        raise urllib.error.HTTPError(url, 429, "quota", {}, io.BytesIO(b"quota exceeded"))
    monkeypatch.setattr(aicaption, "_call", limited)
    monkeypatch.setattr(aicaption, "_resting_until", 0.0)
    with pytest.raises(RuntimeError):
        aicaption.ask("k", b"ogg", "p")
    assert len(calls) == 4                                  # each model: one try, one wait-and-retry
    with pytest.raises(RuntimeError, match="used up"):
        aicaption.ask("k", b"ogg", "p")
    assert len(calls) == 4                                  # resting: no more calls for a while


def test_ai_words_land_on_the_speech_the_voice_detector_heard():
    from clipstudio import aicaption
    # Gemini says 1.0-2.0, but the voice was really at 1.4-1.9 and 2.3-2.6 (a short pause between)
    words = aicaption.to_words([{"start": 1.0, "end": 2.0, "text": "plant karo bhai"}], 0.0, 30.0,
                               regions=[(0.0, 0.3), (1.4, 1.9), (2.3, 2.6), (9.0, 10.0)])
    assert words[0]["s"] == 1.4 and words[-1]["e"] == 2.6            # snapped onto the heard speech
    assert all(not 1.9 < w["s"] < 2.3 for w in words)                 # no word starts inside the pause
    assert words[0]["e"] - words[0]["s"] > words[-1]["e"] - words[-1]["s"] - .2     # "plant" gets more time than "bhai"
    # nothing heard nearby: the phrase keeps its own times
    alone = aicaption.to_words([{"start": 5.0, "end": 6.0, "text": "arre"}], 0.0, 30.0, regions=[(0.0, 0.3)])
    assert alone[0]["s"] == 5.0 and alone[0]["e"] == 6.0


def test_many_clips_share_one_gemini_request(home, monkeypatch):
    from clipstudio import aicaption
    monkeypatch.setattr(aicaption, "audio_clip", lambda *a: b"ogg")
    monkeypatch.setattr(aicaption, "speech_regions", lambda *a: None)
    asked = []

    def fake_ask(key, audios, prompt):
        asked.append(len(audios))
        assert "Audio 1 to Audio 3" in prompt
        return [{"audio": 1, "phrases": [{"start": 1, "end": 2, "text": "plant karo"}]},
                {"audio": 3, "phrases": [{"start": 0.5, "end": 1, "text": "bhai"}]}]
    monkeypatch.setattr(aicaption, "ask", fake_ask)
    out = aicaption.transcribe_many("k", "rec.mp4", [(100, 30), (200, 30), (300, 30)])
    assert asked == [3]                                              # one request for three clips
    assert [w["w"] for w in out[0]] == ["plant", "karo"] and out[0][0]["s"] == 101.0
    assert out[1] == [] and out[2][0]["s"] == 300.5


def test_busy_gemini_models_rest_instead_of_costing_a_request_every_clip(monkeypatch):
    import io
    import urllib.error
    from clipstudio import aicaption
    monkeypatch.setattr(aicaption, "models", lambda key: ["busy", "good"])
    monkeypatch.setattr(aicaption, "_cooling", {})
    monkeypatch.setattr(aicaption, "_worked", {})
    calls = []

    def fake(url, key, body=None, timeout=120):
        model = url.split("/models/")[1].split(":")[0]
        calls.append(model)
        if model == "busy":
            raise urllib.error.HTTPError(url, 503, "busy", {}, io.BytesIO(b"high demand"))
        return {"candidates": [{"content": {"parts": [{"text": "[]"}]}}]}
    monkeypatch.setattr(aicaption, "_call", fake)
    aicaption.ask("k", b"a", "p")
    aicaption._worked.clear()                                        # even without remembering the good one...
    aicaption.ask("k", b"a", "p")
    assert calls == ["busy", "good", "good"]                         # ...the busy one is not asked again


def test_groq_backs_up_gemini_with_real_word_timings(monkeypatch):
    from clipstudio import aicaption, groqcaption, transcribe
    monkeypatch.setattr(aicaption, "transcribe", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("busy")))
    monkeypatch.setattr(groqcaption, "audio_clip", lambda *a: b"ogg")
    sent = {}

    def fake_post(key, body, content_type, timeout=60):
        sent["body"], sent["type"] = body, content_type
        return {"language": "hi", "words": [{"word": "क्या", "start": 0.5, "end": 0.8},
                                            {"word": "subscribe", "start": 5.0, "end": 5.5}],
                "segments": [{"start": 0, "end": 1, "text": "क्या", "avg_logprob": -0.3},
                             {"start": 5, "end": 6, "text": "subscribe", "avg_logprob": -0.2}]}
    monkeypatch.setattr(groqcaption, "_post", fake_post)
    model = transcribe.AIModel("gemini-key", "groq-key")
    words, _ = transcribe.transcribe_window(model, "rec.mp4", 100.0, 30.0, "hi")
    assert words == [{"w": "kya", "s": 100.5, "e": 100.8}]           # Roman letters, stream time, no invented words
    assert model.fell_back and b'name="timestamp_granularities[]"' in sent["body"]
    assert b"whisper-large-v3" in sent["body"] and sent["type"].startswith("multipart/form-data; boundary=")


def test_an_ai_phrase_looping_over_and_over_is_cut_to_two():
    from clipstudio import aicaption
    phrases = [{"start": i, "end": i + .8, "text": "Arre bhai Kya hi mara"} for i in range(5)]
    phrases.append({"start": 6, "end": 7, "text": "GG"})
    words = aicaption.to_words(phrases, 0.0, 30.0)
    assert " ".join(w["w"] for w in words) == "Arre bhai Kya hi mara Arre bhai Kya hi mara GG"


def test_the_model_that_answered_and_the_busy_ones_are_remembered_between_runs(home, monkeypatch):
    import io
    import urllib.error
    from clipstudio import aicaption
    monkeypatch.setattr(aicaption, "models", lambda key: ["busy", "lite"])
    monkeypatch.setattr(aicaption, "_cooling", {})
    monkeypatch.setattr(aicaption, "_worked", {})
    calls = []

    def fake(url, key, body=None, timeout=120):
        model = url.split("/models/")[1].split(":")[0]
        calls.append(model)
        if model == "busy":
            raise urllib.error.HTTPError(url, 503, "busy", {}, io.BytesIO(b"high demand"))
        return {"candidates": [{"content": {"parts": [{"text": "[]"}]}}]}
    monkeypatch.setattr(aicaption, "_call", fake)
    aicaption.ask("k", b"a", "p")
    aicaption._worked.clear()                   # a new caption job is a new process: memory is empty...
    aicaption._cooling.clear()
    aicaption.ask("k", b"a", "p")
    assert calls == ["busy", "lite", "lite"]    # ...but the saved state sends it straight to the one that works


def test_a_clip_the_ai_skipped_in_a_batch_is_asked_again(monkeypatch):
    from clipstudio import aicaption
    monkeypatch.setattr(aicaption, "audio_clip", lambda source, start, length, track=0: str(start).encode())
    talk = [(1.0, 9.0)]
    monkeypatch.setattr(aicaption, "speech_regions", lambda source, start, length, track=0: [] if start == 300 else talk)
    asked = []

    def fake_ask_many(key, audios, *rest):
        asked.append([a.decode() for a in audios])
        if len(asked) == 1:             # the batch skips clips 2 (speech) and 3 (silent)
            return {1: [{"start": 1, "end": 2, "text": "plant karo"}]}
        if len(asked) == 2:             # the follow-up gets clip 2
            return {1: [{"start": 1, "end": 2, "text": "jaldi heal"}]}
    monkeypatch.setattr(aicaption, "ask_many", fake_ask_many)
    out = aicaption.transcribe_many("k", "rec.mp4", [(100, 30), (200, 30), (300, 30)])
    assert asked == [["100", "200", "300"], ["200"]]          # only the one with speech is asked again
    assert [w["w"] for w in out[1]] == ["jaldi", "heal"] and out[2] == []

    asked.clear()
    monkeypatch.setattr(aicaption, "ask_many", lambda key, audios, *rest: asked.append(len(audios)) or
                        ({1: [{"start": 1, "end": 2, "text": "hi"}]} if len(asked) == 1 else {}))
    out = aicaption.transcribe_many("k", "rec.mp4", [(100, 30), (200, 30)])
    assert out[1] is None                                     # still skipped: left for its own request later
