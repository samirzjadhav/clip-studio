"""Hinglish captions: typed spelling, the game's names, phrase-aware lines, edits that keep their timing."""
from types import SimpleNamespace

import pytest

import numpy as np

from clipstudio import captions, hinglish, transcribe, vocab


def W(text, start=0.0, step=.4):
    return [{"w": t, "s": round(start + i * step, 2), "e": round(start + i * step + .3, 2)}
            for i, t in enumerate(text.split())]


def said(words):
    return " ".join(w["w"] for w in words)


# ---- spelling


def test_textbook_spelling_becomes_typed_hinglish():
    heard = W("Nahin yah vaala mainne ismen kuchh achchha dekha. Kyon chaahie shaayad?")
    out = hinglish.respell(heard)
    assert said(out) == "Nahi ye wala maine isme kuch accha dekha. Kyu chahiye shayad?"
    assert out[0]["h"] == "Nahin" and "h" not in out[5] or out[5]["h"] == "kuchh"
    assert [(w["s"], w["e"]) for w in out] == [(w["s"], w["e"]) for w in heard]      # timing untouched


def test_spelling_that_depends_on_the_next_word():
    assert said(hinglish.respell(W("is ke lie kar die"))) == "is ke liye kar diye"
    assert said(hinglish.respell(W("I will die here"))) == "I will die here"        # the English word stays
    assert said(hinglish.respell(W("tell a lie"))) == "tell a lie"
    assert said(hinglish.respell(W("main sikh raha hoon"))) == "main seekh raha hoon"


def test_spelling_never_adds_drops_or_translates():
    heard = W("Are bhai ye enemy kidhar se aa gaya, mereko dikha hi nahin!")
    out = hinglish.respell(heard)
    assert said(out) == "Are bhai ye enemy kidhar se aa gaya, mereko dikha hi nahi!"
    assert len(out) == len(heard)
    assert said(hinglish.respell(W("bhai usko knock kar diya"))) == "bhai usko knock kar diya"


def test_spelling_keeps_capitals_and_punctuation():
    assert hinglish.spell("Nahin!") == "Nahi!" and hinglish.spell("NAHIN") == "NAHI" and hinglish.spell("(vah)") == "(wo)"


def test_roman_from_devanagari_uses_the_same_spelling():
    from clipstudio.roman import to_roman
    out = transcribe.finish([{"w": to_roman("यह"), "s": 0, "e": .3}, {"w": to_roman("वह"), "s": .4, "e": .7}], True)
    assert said(out) == "ye wo"


# ---- the game's names


def test_a_misheard_name_is_found_by_sound():
    words = W("Aaj Luziya se khel rahe hain, Jaison bhi hai")
    found = {said(words[f["i"]:f["i"] + f["n"]]): f for f in vocab.check(words, "gta6")}
    assert found["Luziya"]["term"] == "Lucia" and found["Luziya"]["sure"]
    assert found["Jaison"]["term"] == "Jason" and not found["Jaison"]["sure"]       # close, but only a suggestion


def test_everyday_words_and_other_numbers_are_never_names():
    words = W("waise saare base pe chalo, GTA 5 aur PlayStation 6 aur streams")
    assert vocab.check(words, "valorant") == [] or all(f["term"] not in ("Sage", "Raze", "Vyse") for f in
                                                       vocab.check(words, "valorant"))
    assert not any(f["term"] in ("GTA 6", "PlayStation") for f in vocab.check(words, "gta6"))


def test_a_name_is_changed_only_when_the_audio_agrees(monkeypatch):
    words = W("Aaj Luziya se khelenge")
    monkeypatch.setattr(transcribe, "verify", lambda *a, **k: True)
    out = transcribe.names(object(), "rec.mp4", words, "gta6")
    assert said(out) == "Aaj Lucia se khelenge" and out[1]["h"] == "Luziya"
    assert (out[1]["s"], out[1]["e"]) == (words[1]["s"], words[1]["e"])
    monkeypatch.setattr(transcribe, "verify", lambda *a, **k: False)
    out = transcribe.names(object(), "rec.mp4", words, "gta6")
    assert said(out) == "Aaj Luziya se khelenge" and out[1]["maybe"] == "Lucia"     # flagged, never guessed


def test_the_audio_check_listens_with_the_name_as_a_hint(monkeypatch):
    asked = {}

    class Model:
        def transcribe(self, audio, **options):
            asked.update(options)
            words = [SimpleNamespace(word=w, start=k * .4, end=k * .4 + .3) for k, w in enumerate(["Aaj", "Lucia", "se"])]
            return [SimpleNamespace(text=" Aaj Lucia se", words=words)], None
    monkeypatch.setattr(transcribe, "audio_window", lambda *a, **k: np.zeros(32000, np.float32))
    # the audio is read from 1.5 s before the word (here from 0 s); "Lucia" comes back at 0.4-0.7 s, where it was said
    assert transcribe.verify(Model(), "rec.mp4", .4, .7, "Lucia") and asked["hotwords"] == "Lucia"
    assert not transcribe.verify(Model(), "rec.mp4", .4, .7, "Vice City")
    assert not transcribe.verify(Model(), "rec.mp4", 5.0, 5.4, "Lucia")       # heard elsewhere is not heard here


def test_remembered_fixes_apply_on_later_streams():
    vocab.remember([("Gameonsamir", "GAMEONSAMIR"), ("loosie", "Lucia")])
    out = transcribe.finish(W("welcome to gameonsamir, loosie aayi"), True)
    assert said(out) == "welcome to GAMEONSAMIR, Lucia aayi" and out[2]["h"] == "gameonsamir,"
    vocab.forget("loosie")
    assert "loosie" not in vocab.user_vocab()["replace"]


def test_unsure_words_are_marked_for_checking():
    out = transcribe.finish([{"w": "fkn", "s": 0, "e": .2, "p": .2}, {"w": "bhai", "s": .3, "e": .5, "p": .9}], True)
    assert out[0].get("u") and not out[1].get("u")


# ---- timing


def test_a_word_starting_in_the_pause_moves_to_its_speech(monkeypatch):
    import faster_whisper.vad as v
    monkeypatch.setattr(v, "get_speech_timestamps", lambda audio, opts: [{"start": 16000, "end": 32000}])
    words = [{"w": "bhai", "s": 10.6, "e": 11.4}, {"w": "sun", "s": 11.5, "e": 11.8}]
    out = transcribe.snap_to_speech(words, np.zeros(48000, np.float32), 10.0)
    assert out[0]["s"] == 11.0 and out[1] == words[1]


def test_lines_do_not_split_a_phrase():
    words = W("bhai usko knock kar diya aur phir hum log nikal gaye")
    lines = [said(x) for x in captions.group_words(words, 4)]
    assert all(not line.split()[0] in ("diya", "kar", "ko", "se", "hai") for line in lines[1:])
    assert "".join(lines).replace(" ", "") == said(words).replace(" ", "")


def test_an_edit_keeps_the_other_words_timing():
    words = W("bhai Luziya ka chhota bhai hai", 10.0)
    out = captions.apply_text(words, "bhai Lucia ka chhota bhai hai yaar")
    assert [(w["s"], w["e"]) for w in out[:6]] == [(w["s"], w["e"]) for w in words]
    assert out[1]["h"] == "Luziya" and out[-1]["w"] == "yaar" and out[-1]["s"] >= words[-1]["e"]
    two = captions.apply_text(words, "bhai Lucia Caminos ka chhota bhai hai")
    assert two[1]["s"] == words[1]["s"] and two[2]["e"] == words[1]["e"]        # the two share the heard word's time
    assert [(w["s"], w["e"]) for w in two[3:]] == [(w["s"], w["e"]) for w in words[2:]]


def test_corrections_are_single_misheard_words():
    before = W("bhai Luziya ka chhota bhai")
    after = captions.apply_text(before, "bhai Lucia ka chhota bhai hai na")
    assert captions.corrections(before, after) == [("Luziya", "Lucia")]


def test_saved_clips_are_respelled_once(tmp_path):
    from clipstudio.db import Library
    from clipstudio.settings import Settings
    library = Library(str(tmp_path / "library.db"))
    sid = library.add_session("Stream", "rec.mp4")
    library.replace_clips(sid, [{"start": 0, "end": 5, "peak": 1, "score": 5, "reasons": [], "title": "Nahin yah kya",
                                 "words": W("Nahin yah kya hua")}])
    settings = Settings(str(tmp_path / "settings.json"))
    assert hinglish.respell_library(library, settings) == 1
    clip = library.clips(sid)[0]
    assert clip["title"] == "Nahi ye kya" and said(clip["words"]) == "Nahi ye kya hua" and clip["words"][0]["h"] == "Nahin"
    assert hinglish.respell_library(library, settings) == 0         # once per spelling version


def test_names_get_their_capitals_and_music_junk_goes(monkeypatch):
    monkeypatch.setattr(transcribe, "verify", lambda *a, **k: pytest.fail("capitals need no listening"))
    out = transcribe.names(object(), "rec.mp4", W("ye jason aur free fire"), "gta6")
    assert said(out) == "ye Jason aur free fire"            # Free Fire is not a GTA 6 name
    out = transcribe.finish(W("DDDDDDDD Aaaaah bhai hahaha"), True)
    assert said(out) == "Aaaaah bhai hahaha"


def test_a_name_heard_in_pieces_is_found():
    for heard in ("honi munh shaah ka bhi copy kiya", "Bhai honi musha ye"):
        words = hinglish.respell(W(heard))          # "munh" is respelled "muh" first, an everyday word
        found = vocab.check(words, "phantomblade")
        assert found and found[0]["term"] == "Onimusha" and found[0]["sure"], heard
    assert vocab.check(W("muh se bol"), "phantomblade") == []      # an everyday word alone is never a name


def test_a_fix_that_sounds_nothing_alike_is_remembered_as_a_word_not_a_swap():
    data = vocab.remember([("Accept", "backstab"), ("honimusha", "Onimusha")])
    assert "accept" not in data["replace"] and "backstab" in data["terms"]
    assert data["replace"]["honimusha"] == "Onimusha"
    assert "backstab" in vocab.hints("phantomblade")


def test_a_second_listen_only_suggests_what_sounds_like_the_word(monkeypatch):
    words = [{"w": "Accept", "s": 10.0, "e": 10.5, "u": 1}, {"w": "Step", "s": 12.0, "e": 12.4, "u": 1}]
    heard = {10.0: [{"w": "backstab", "s": 10.0, "e": 10.5}], 12.0: [{"w": "Onimusha", "s": 12.0, "e": 12.4}]}
    monkeypatch.setattr(transcribe, "relisten", lambda m, src, s, e, hint, *a, **k: heard[s])
    out = transcribe.suggest(object(), "rec.mp4", words, "phantomblade")
    assert out[0]["maybe"] == "backstab" and out[0]["w"] == "Accept"       # a suggestion, never a swap
    assert "maybe" not in out[1]                    # "Onimusha" for "Step" is the hint talking


def test_a_word_stretched_over_a_silence_moves_to_its_speech(monkeypatch):
    import faster_whisper.vad as v
    monkeypatch.setattr(v, "get_speech_timestamps", lambda audio, opts: [{"start": 0, "end": 16000 * 6},
                                                                         {"start": 16000 * 20, "end": 16000 * 22}])
    out = transcribe.snap_to_speech([{"w": "backstab", "s": 5.7, "e": 20.9}], np.zeros(16000 * 25, np.float32), 0.0)
    assert out[0]["s"] == 20.0


def test_one_confirmed_name_counts_for_the_same_sound_in_the_clip(monkeypatch):
    checked = []
    monkeypatch.setattr(transcribe, "verify", lambda m, src, s, e, term, *a: checked.append(s) or s < 1)
    words = hinglish.respell(W("honi munh shaah bhai honi munh shaah ye"))
    out = transcribe.names(object(), "rec.mp4", words, "phantomblade")
    assert said(out) == "Onimusha bhai Onimusha ye" and len(checked) == 1
