"""Speech to word timings with faster-whisper. Runs after the stream, in the worker process only."""
import ctypes
import json
import os
import re
import shutil
from collections import Counter

import numpy as np

from .media import audio_window
from .paths import data_dir
from .roman import to_roman

# Romanised and Devanagari "subscribe" too: on a Hindi stream it came out as "sabsakvaib". A line saying subscribe
# is only dropped when it is short and Whisper doubted it: a creator's own "channel ko subscribe kar do" is speech.
HALLUCINATIONS = re.compile(r"(thanks? for watching|subtitles? by|amara\.org)", re.I)
SUBSCRIBE = re.compile(r"(subscribe|s[au]bs\w{0,3}(kr|kv|cr)\w*b|सब्?स्?क्?राइब|सबसक)", re.I)
JUNK = re.compile(r"^\W*([b-df-hj-np-tv-z])\1{3,}\W*$", re.I)    # "DDDDDDDD" from music; "aaaah" stays
UNSURE_WORD = .35
CONTEXT = 3.0           # seconds heard each side of a name being checked: less makes Whisper loop
HINTED = .35            # a second listen's suggestion must sound at least this much like the word heard
LONG_WORD = 1.5         # seconds: no spoken word is this long unless it is a scream, which has no pause inside       # a word Whisper gave less than this chance is marked for the user to check
# On noisy game audio Whisper can drift into a script nobody spoke, such as Telugu or Chinese in the middle of Hindi.
SCRIPTS = {"hi": "ऀ-ॿ", "mr": "ऀ-ॿ", "ne": "ऀ-ॿ", "bn": "ঀ-৿",
           "as": "ঀ-৿", "ta": "஀-௿", "te": "ఀ-౿", "en": ""}
SURE = 0.9              # a window may differ from the stream's language only when Whisper is this certain
VOTES = 6               # windows sampled to decide the stream's language
# large-v3-turbo names Hindi speech as English with 0.85-0.99 confidence, then writes invented English. A small model
# named the same real stream correctly in 10 of 11 windows, so a small model decides and the large one transcribes.
LANGUAGE_MODEL = "base"
LOW_CONFIDENCE = -1.2   # segments below this average log probability read as noise
SILENT = 0.6            # Whisper's own no-speech rule: this likely to be silence...
UNSURE = -1.0           # ...and this unsure of the words, together, means nobody was speaking
REPEATING = 2.4         # compression ratio above this is the same words looping
GAME_WORDS = {"Valorant": "Valorant, Jett, Reyna, Sage, Omen, Phoenix, Raze, Sova, Killjoy, Cypher, Viper, spike, "
                          "defuse, plant, clutch, ace, headshot, one tap, Vandal, Phantom, Operator, rotate, push"}


def game_hint(game, language, mode="spoken"):
    """Game words help Whisper spell agent names, but only in English: on a real Hindi stream the English word list
    made large-v3-turbo translate everything ("The fiend has hit, brother" for "dushman ko lag gaya bhai") and
    leave whole fights uncaptioned. Without it the same windows came out as the Hinglish that was spoken."""
    if mode == "english" or (language or "").startswith("en"):
        return GAME_WORDS.get(game)
    return None


def has_cuda():
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0 and _cuda_libraries_present()
    except Exception:
        return False


def _cuda_libraries_present():
    """A driver alone is not enough: Whisper also needs the cuBLAS runtime, which is an optional download."""
    for name in ("cublas64_12.dll", "cublas64_13.dll"):
        try:
            ctypes.WinDLL(name)
            return True
        except OSError:
            pass
    return False


# Where faster-whisper fetches each model the app offers, so cleanup knows them without importing it.
REPOS = {"large-v3": "Systran/faster-whisper-large-v3",
         "large-v3-turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo", "medium": "Systran/faster-whisper-medium",
         "small": "Systran/faster-whisper-small", "base": "Systran/faster-whisper-base",
         "hinglish": "Hub84/faster-whisper-hinglish-prime"}
# Whisper retrained on Hindi and Hinglish speech that writes what it hears in Roman letters, the way Hinglish is typed
# (Oriserve's Whisper-Hindi2Hinglish, Apache-2.0). Apex, built on large-v3-turbo, is as fast as Standard and is used
# when its converted copy is in the models folder; otherwise the older Prime (large-v3) copy above is downloaded.
HINGLISH_FOLDER = "hinglish-apex"


def hinglish_local():
    """The Apex copy in the models folder, or None."""
    path = os.path.join(models_dir(), HINGLISH_FOLDER)
    try:
        return path if os.path.getsize(os.path.join(path, "model.bin")) > 1 << 20 else None
    except OSError:
        return None


def models_dir():
    """The app's own model folder, so an update can remove unused models without touching other apps' files."""
    path = os.path.join(data_dir(), "models", "whisper")
    os.makedirs(path, exist_ok=True)
    return path


def cache_name(name):
    return "models--" + REPOS[name].replace("/", "--")


def shared_cache():
    return os.environ.get("HF_HUB_CACHE") or os.path.join(
        os.environ.get("HF_HOME") or os.path.join(os.path.expanduser("~"), ".cache", "huggingface"), "hub")


def adopt(name):
    """Older versions kept models in the shared Hugging Face folder. Moving one is instant and saves a re-download."""
    if name not in REPOS:
        return
    mine, theirs = os.path.join(models_dir(), cache_name(name)), os.path.join(shared_cache(), cache_name(name))
    if not os.path.isdir(mine) and os.path.isdir(theirs):
        try:
            os.replace(theirs, mine)
        except OSError:
            shutil.move(theirs, mine)       # another drive


class AIModel:
    """Stands in for a speech model when captions come from Gemini (aicaption). When the AI cannot answer (no key,
    every model busy, the free tier's daily limit, no internet) the clip is captioned by Groq's free Whisper when a
    Groq key is set (groqcaption), else by the best local model."""
    clipstudio_name = "ai"          # transcribe.AI_MODEL

    def __init__(self, key, groq_key="", local_name=None):
        self.key = key
        self.groq_key = groq_key
        self.local_name = local_name or (STUDIO_MODEL if strong_pc() else USUAL_MODEL)
        self.fallback = None
        self.fell_back = False

    def local(self):
        if self.fallback is None:
            self.fallback = load_model(self.local_name)
        return self.fallback


def load_model(name="large-v3-turbo", device=None):
    if name == AI_MODEL:
        from .settings import Settings
        settings = Settings()
        return AIModel((settings.get("gemini_key") or "").strip(), (settings.get("groq_key") or "").strip(),
                       local_fallback(settings))
    model = _load(name, device)
    model.clipstudio_name = name        # a cached transcript is only reused with the model that wrote it
    return model


def model_complete(name):
    """False when a downloaded model has no usable model.bin: a download that was cut off, a file an antivirus
    took, or a link to a removed blob. Faster-whisper falls back to such a folder when Hugging Face can't be
    reached, then fails with "Unable to open file 'model.bin'". A model not downloaded yet counts as fine."""
    if name not in REPOS:
        return True
    snapshots = os.path.join(models_dir(), cache_name(name), "snapshots")
    if not os.path.isdir(snapshots):
        return True
    for snapshot in os.listdir(snapshots):
        try:
            if os.path.getsize(os.path.join(snapshots, snapshot, "model.bin")) > 1 << 20:   # follows links
                return True
        except OSError:
            pass
    return False


def forget(name):
    """Removes a broken download so the next load fetches the model again."""
    if name in REPOS:
        shutil.rmtree(os.path.join(models_dir(), cache_name(name)), ignore_errors=True)


# ---- caption quality: Hinglish for Hindi streams, Studio on a strong PC, the usual pipeline everywhere else; AI when
# chosen
AI_MODEL = "ai"
HINGLISH_MODEL = "hinglish"
STUDIO_MODEL = "large-v3"       # slower than turbo, but much better on Hindi and Hinglish
USUAL_MODEL = "large-v3-turbo"
STRONG_THREADS = 12             # logical processors, e.g. an 8-core Ryzen 7 or Core i7 with SMT
STRONG_RAM_GB = 16


def ram_gb():
    """Installed memory in GB, or 0 when it cannot be read."""
    try:
        class Status(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                        ("free", ctypes.c_ulonglong), ("page_total", ctypes.c_ulonglong),
                        ("page_free", ctypes.c_ulonglong), ("virtual_total", ctypes.c_ulonglong),
                        ("virtual_free", ctypes.c_ulonglong), ("extended", ctypes.c_ulonglong)]
        status = Status()
        status.length = ctypes.sizeof(Status)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
        return status.total / 1024 ** 3
    except Exception:
        return 0.0


def strong_pc():
    """True when this PC can run Studio captions in reasonable time: an NVIDIA card Whisper can use, or a CPU with
    many threads and enough memory for the large model and the voice separator together."""
    if has_cuda():
        return True
    return (os.cpu_count() or 0) >= STRONG_THREADS and ram_gb() >= STRONG_RAM_GB - .5


def pc_summary():
    return "%d threads, %d GB memory%s" % (os.cpu_count() or 0, round(ram_gb()), ", NVIDIA card" if has_cuda() else "")


def hinglish_fits(settings):
    """The Hinglish model only writes Hindi speech in Roman letters: a Hindi stream, Roman script, no translation."""
    return ((settings.get("language") or "") == "hi" and bool(settings.get("roman_script"))
            and settings.get("caption_mode") != "english")


def local_fallback(settings):
    """The model that captions when the AI cannot."""
    if hinglish_fits(settings):
        return HINGLISH_MODEL
    return STUDIO_MODEL if strong_pc() else USUAL_MODEL


def caption_setup(settings, background=False):
    """(speech model, separate the voice first) for these settings. "auto" picks Studio on a strong PC.

    background: the bulk pass over every clip of a stream. Studio would keep the PC busy for most of a day on a long
    stream, so that pass uses Standard; the shortlist, exports and Caption again still get Studio. AI costs the PC
    nothing, so with AI every clip gets it (a clip the AI could not do is marked quick and retried at export)."""
    choice = settings.get("model") or "auto"
    if choice == "auto":
        choice = HINGLISH_MODEL if hinglish_fits(settings) else "studio" if strong_pc() else USUAL_MODEL
    if choice == HINGLISH_MODEL:
        if hinglish_fits(settings):
            return HINGLISH_MODEL, False
        choice = "studio" if strong_pc() else USUAL_MODEL       # another language: the usual choice
    if choice == "studio" and background:
        return USUAL_MODEL, False
    if choice == "ai":
        return AI_MODEL, False
    if choice == "studio":
        from .voice import available
        return STUDIO_MODEL, available()
    return choice, False


def quality_name(settings):
    """What the captions are written with, in the words the settings page uses."""
    model, separate = caption_setup(settings)
    if model == AI_MODEL:
        return "AI (Gemini)"
    if model == HINGLISH_MODEL:
        return "Hinglish"
    if model == STUDIO_MODEL:
        return "Studio" + ("" if separate else " (without game-sound removal)")
    return {USUAL_MODEL: "Standard", "medium": "Balanced", "small": "Fast"}.get(model, model)


def _load(name, device):
    from faster_whisper import WhisperModel
    device = device or ("cuda" if has_cuda() else "cpu")
    try:
        adopt(name)
    except OSError:
        pass                                # then it is simply downloaded again

    def build():
        where = (hinglish_local() or REPOS[name]) if name == HINGLISH_MODEL else name
        return WhisperModel(where, device=device, compute_type="int8_float16" if device == "cuda" else "int8",
                            cpu_threads=max((os.cpu_count() or 4) - 2, 4), download_root=models_dir())

    if not model_complete(name):
        forget(name)
    try:
        return build()
    except RuntimeError as e:
        if "model.bin" not in str(e) or name not in REPOS:
            raise
    forget(name)                            # damaged on disk: download it once more
    try:
        return build()
    except RuntimeError as e:
        if "model.bin" not in str(e):
            raise
        forget(name)
        raise RuntimeError("The speech model (%s) did not download completely. Check your internet connection "
                           "and try again (it can be over 1 GB)." % name) from None


def model_for(name, mode):
    """large-v3-turbo was not trained to translate, so English captions need a model that was."""
    return "medium" if mode == "english" and "turbo" in name else name


def stream_language(source, picks, track=0, model=None):
    """Votes across the stream, because one window can be wrong. Returns None if nothing could be heard."""
    model = model or load_model(LANGUAGE_MODEL)
    votes = Counter()
    step = max(len(picks) // VOTES, 1)
    for pick in picks[::step][:VOTES]:
        audio = audio_window(source, pick["start"], min(pick["end"] - pick["start"], 30), track)
        if audio.size < 16000:
            continue
        try:
            for language, chance in model.detect_language(audio, vad_filter=True)[2]:
                votes[language] += chance
        except (ValueError, RuntimeError, IndexError):
            continue            # a window with no speech has nothing to vote with
    return votes.most_common(1)[0][0] if votes else None


def readable(word, language):
    """False for a word in a script this language does not use."""
    extra = SCRIPTS.get(language)
    if extra is None:
        return True
    return not re.search(r"[^\W\d_]", re.sub("[A-Za-zÀ-ɏ%s]" % extra, "", word))


def trusted(segment):
    """Game noise makes Whisper invent words, so doubtful segments are dropped.

    Silence is judged the way Whisper itself does: a high no-speech score only counts with low confidence too. The
    translating model gives real Hinglish speech no-speech scores of 0.7 to 0.85 (measured on a real stream), so a
    no-speech score alone threw away good English captions.
    """
    if HALLUCINATIONS.search(segment.text):
        return False
    if SUBSCRIBE.search(segment.text) and (len(segment.text.split()) <= 6 or segment.no_speech_prob > .3):
        return False
    if segment.no_speech_prob > SILENT and segment.avg_logprob < UNSURE:
        return False
    return segment.avg_logprob >= LOW_CONFIDENCE and segment.compression_ratio <= REPEATING


def loose(text):
    return re.sub(r"[^\w]+", " ", text.lower()).strip()


def drop_loops(segments, keep=2):
    """Whisper can get stuck saying one line over and over ("Go there." seven times in a row on a real stream).
    A line may repeat once, as people do ("idhar hai, idhar hai"); more than that is a loop."""
    out, run = [], 0
    for segment in segments:
        run = run + 1 if out and loose(segment.text) == loose(out[-1].text) else 1
        if run <= keep:
            out.append(segment)
    return out


def transcribe_window(model, source, start, length, language=None, roman=True, track=0, task="transcribe",
                      hotwords=None, separate=False):
    """Returns ([{"w","s","e"}], language) with times in stream time. separate: take the game sound out first."""
    if isinstance(model, AIModel):
        from . import aicaption
        model.fell_back = False
        try:
            if not model.key:
                raise RuntimeError("no Gemini key in Settings")
            words, spoken = aicaption.transcribe(model.key, source, start, length, language, roman, track, task)
            return finish(words, roman and task == "transcribe", spoken or language), spoken
        except Exception as e:
            aicaption.last_error = str(e)[:200]
            model.fell_back = True
        if model.groq_key and task == "transcribe":
            from . import groqcaption
            try:
                words, spoken = groqcaption.transcribe(model.groq_key, source, start, length, language, roman, track)
                return finish(words, roman, spoken or language), spoken
            except Exception as e:
                groqcaption.last_error = str(e)[:200]
        from .voice import available
        return transcribe_window(model.local(), source, start, length, language, roman, track, task, hotwords,
                                 available() and strong_pc())
    hinglish = getattr(model, "clipstudio_name", "") == HINGLISH_MODEL
    if separate:
        from .voice import voice_window
        audio = voice_window(source, start, length, track)
    else:
        audio = audio_window(source, start, length, track, voice=True)
    if audio.size < 1600:
        return [], language or ""
    # The Hinglish model was trained with the English language token (its model card's own setting): with "hi" it
    # missed whole lines on a real Valorant stream and looped "ja ja ja" in the gaps.
    def read(beam):
        """The segments heard, and whether the whole window was read. faster-whisper's word timing can fail on a
        line of a single odd token (an IndexError in find_alignment, seen on a GTA stream); the lines read before it
        are kept instead of losing the window and stopping the whole captions job."""
        segments, info = model.transcribe(audio, language="en" if hinglish else language or None, task=task,
                                          word_timestamps=True, vad_filter=True,
                                          vad_parameters={"min_silence_duration_ms": 400},
                                          condition_on_previous_text=False, beam_size=beam,
                                          hotwords=None if hinglish else hotwords)
        heard = []
        try:
            for segment in segments:
                heard.append(segment)
        except IndexError:
            return heard, info, False
        return heard, info, True

    heard, info, whole = read(5)
    if not whole:                       # another beam usually decodes that line differently and reads it all
        again, again_info, whole = read(1)
        if whole or len(again) > len(heard):
            heard, info = again, again_info
    spoken = (language or "hi") if hinglish else info.language
    words = []
    for segment in drop_loops(heard):
        if not trusted(segment):
            continue
        for w in segment.words or []:
            text = w.word.strip()
            if hinglish and text.strip(".,!?").lower() == "nan":
                continue                # the Hinglish model's filler for the silence at the end of a window
            if text.startswith("'") and words:
                words[-1]["w"] += text  # "ma 'am" comes out as two words
                words[-1]["e"] = round(start + w.end, 3)
                continue
            if text and readable(text, "en" if task == "translate" or hinglish else spoken):
                words.append({"w": to_roman(text) if roman else text,
                              "s": round(start + w.start, 3), "e": round(start + w.end, 3),
                              "p": round(float(getattr(w, "probability", 1.0)), 2)})
    words = snap_to_speech(words, audio, start)
    from .gamelines import drop
    return finish(drop(words), (roman or hinglish) and task == "transcribe", spoken), spoken


def snap_to_speech(words, audio, offset):
    """Whisper often starts a word a little before it is said, in the pause before it, so its caption showed early.
    A word starting outside speech moves its start to where the speech under it begins (Silero VAD, as faster-whisper
    uses). On a real Hinglish stream this took words starting in silence from 6.9% to 0.6%; the median move was
    0.28 s and none moved more than 0.42 s. Ends and the words themselves are untouched."""
    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        regions = [(offset + r["start"] / 16000, offset + r["end"] / 16000) for r in get_speech_timestamps(
            audio, VadOptions(min_silence_duration_ms=150, speech_pad_ms=30))]
    except Exception:
        return words
    out = []
    for w in words:
        if not any(a <= w["s"] <= b for a, b in regions):
            later = [a for a, _ in regions if w["s"] < a < w["e"] - .05]
            if later:
                w = dict(w, s=round(later[0], 3))
        if w["e"] - w["s"] > LONG_WORD:
            # stretched over a silence ("backstab" timed from the end of the sentence before it, 15 s early):
            # it is said in the last stretch of speech under it
            last = [a for a, _ in regions if w["s"] < a < w["e"] - .1]
            if last:
                w = dict(w, s=round(last[-1], 3))
        out.append(w)
    return out


def finish(words, hinglish, language=None):
    """The same last steps for every provider: typed-Hinglish spelling (hinglish.py) when Hindi is written in Roman
    letters, the corrections the user approved (vocab.py), and a mark on words the model was unsure of. Spelling
    only: no word is added, dropped or swapped for another, so every timing stays as heard."""
    from . import hinglish as spelling, vocab
    words = [w for w in words if not JUNK.match(w["w"])]
    if hinglish and (language or "hi").startswith(("hi", "ur", "en")):
        words = spelling.respell(words)
    words = vocab.apply_user(words)
    return [dict(w, u=1) if w.get("p", 1) < UNSURE_WORD and not w.get("u") else w for w in words]


def verify(model, source, start, end, term, track=0, separate=False):
    """Listens again to start..end, with 3 s around it for context and the term as a hint. True when the model then
    writes the term itself at that spot: the audio agrees with the correction. A model that cannot be asked (the AI)
    never confirms."""
    from . import vocab
    heard = relisten(model, source, start, end, term, track, separate, pad=CONTEXT)
    near = [re.sub(r"[^\w'/-]", "", x["w"]) for x in heard if x["e"] > start - .3 and x["s"] < end + .3]
    want, n = vocab.sound(term), len(term.split())
    return any(vocab.similarity(vocab.sound(" ".join(near[i:i + k])), want) >= vocab.SURE
               for k in {n, n + 1, max(n - 1, 1)} for i in range(len(near) - k + 1))


def relisten(model, source, start, end, hint, track=0, separate=False, pad=.4):
    """The words heard in start..end (stream time, with pad seconds each side) when listening again with a hint, or
    []."""
    if isinstance(model, AIModel) or not hasattr(model, "transcribe"):
        return []
    a = max(start - pad, 0)
    if separate:
        from .voice import voice_window
        audio = voice_window(source, a, end - a + pad, track)
    else:
        audio = audio_window(source, a, end - a + pad, track, voice=True)
    if audio.size < 1600:
        return []
    hinglish = getattr(model, "clipstudio_name", "") == HINGLISH_MODEL
    try:
        segments, _ = model.transcribe(audio, language="en" if hinglish else None, beam_size=5, word_timestamps=True,
                                       condition_on_previous_text=False, hotwords=hint, vad_filter=False)
        return [{"w": w.word.strip(), "s": a + w.start, "e": a + w.end} for s in segments for w in s.words or []]
    except (IndexError, RuntimeError, ValueError):
        return []


def suggest(model, source, words, game_key, track=0, separate=False):
    """Words the model was unsure of, listened to again with the game's words as hints. When that turns up one of
    them there ("Accept" was "backstab"), the word gets it as a suggestion ("maybe"). Never changed by itself: a hint
    can talk the model into hearing what it hints."""
    from . import vocab
    terms = vocab.hints(game_key)
    lower = {t.lower(): t for t in terms}
    hint = ", ".join(terms)
    out = list(words)
    for i, w in enumerate(words):
        if not w.get("u") or w.get("maybe"):
            continue
        heard = relisten(model, source, w["s"], w["e"], hint, track, separate, pad=CONTEXT)
        near = [x for x in heard if x["e"] > w["s"] - .3 and x["s"] < w["e"] + .3]
        tokens = [re.sub(r"[^\w'/-]", "", x["w"]).lower() for x in near]
        for n in (3, 2, 1):
            found = next((lower[" ".join(tokens[k:k + n])] for k in range(len(tokens) - n + 1)
                          if " ".join(tokens[k:k + n]) in lower), None)
            if found and found.lower() != re.sub(r"[^\w'/-]", "", w["w"]).lower() and vocab.similarity(
                    vocab.sound(w["w"]), vocab.sound(found)) >= HINTED:      # a hint alone can make the model hear it
                out[i] = dict(w, maybe=found)
                break
    return out


def names(model, source, words, game_key, track=0, separate=False):
    """The game's names and words in their right spelling (vocab.check): a sure match is changed only once the audio
    agrees (verify), keeping what was heard in "h"; anything less is marked "maybe" for the user to decide. Once the
    audio has agreed for one place, the same heard sound elsewhere in the clip is the same name."""
    from . import vocab
    found = vocab.check(words, game_key)
    said = [(vocab.sound(" ".join(w["w"] for w in words[f["i"]:f["i"] + f["n"]])), f["term"]) for f in found]
    confirmed = set()
    for f, key in sorted(zip(found, said), key=lambda x: x[0]["i"]):
        if f["sure"] and key not in confirmed and (f.get("case") or verify(
                model, source, words[f["i"]]["s"], words[f["i"] + f["n"] - 1]["e"], f["term"], track, separate)):
            confirmed.add(key)
    for f, key in sorted(zip(found, said), key=lambda x: -x[0]["i"]):
        i, n = f["i"], f["n"]
        if key in confirmed:
            words = vocab.replace(words, i, n, f["term"])
        else:
            words = words[:i] + [dict(words[i], maybe=f["term"])] + words[i + 1:]
    return suggest(model, source, words, game_key, track, separate)


EDGE = 1.5              # audio read on each side of a missing stretch, so words cut at its edges are heard whole
LONGEST_READ = 90       # seconds recognised in one go


class Transcript:
    """The words of one stream, filled in as clips need them. Clips overlap and every clip is read with padding, so
    without this the same speech was recognised two or three times over."""

    def __init__(self, path, key, separate=False):
        self.path, self.key, self.separate = path, key, separate
        self.spans, self.words = [], []
        try:
            with open(path, encoding="utf-8") as f:
                saved = json.load(f)
            if saved.get("key") == key:
                self.spans, self.words = saved["spans"], saved["words"]
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def missing(self, start, end, planned=()):
        """The stretches of start..end nobody has read yet (nor plans to: planned spans count as read)."""
        out, at = [], start
        for a, b in sorted(list(self.spans) + list(planned)):
            if b <= at or a >= end:
                continue
            if a > at:
                out.append((at, a))
            at = max(at, b)
        if at < end:
            out.append((at, end))
        return [(a, b) for a, b in out if b - a >= 1.0]

    def get(self, model, source, start, length, language=None, roman=True, track=0, task="transcribe",
            hotwords=None):
        """The same as transcribe_window, reading only what no earlier clip has read."""
        end = start + length
        passing = []
        for a, b in self.missing(max(start, 0.0), end):
            for c in np.arange(a, b, LONGEST_READ):
                c = float(c)
                d = min(c + LONGEST_READ, b)
                lo = max(c - EDGE, 0.0)
                heard, _ = transcribe_window(model, source, lo, d - lo + EDGE, language, roman, track, task, hotwords,
                                             self.separate)
                heard = [w for w in heard if c <= (w["s"] + w["e"]) / 2 < d]
                if getattr(model, "fell_back", False):
                    passing += heard        # local words standing in for the AI: used now, not kept for next time
                    continue
                self.words += heard
                self.spans.append([c, float(d)])
        self.words.sort(key=lambda w: w["s"])
        self.spans = merge(self.spans)
        self.save()
        out = sorted(self.words + passing, key=lambda w: w["s"])
        out = [w for w in out if w["e"] > start and w["s"] < end]
        return finish(out, (roman or getattr(model, "clipstudio_name", "") == HINGLISH_MODEL) and task == "transcribe",
                      language), language or ""

    def pieces(self, start, length, planned=()):
        """The reads get() would make for this window: [(c, d, read_start, read_length)]."""
        out = []
        for a, b in self.missing(max(start, 0.0), start + length, planned):
            for c in np.arange(a, b, LONGEST_READ):
                c = float(c)
                d = min(c + LONGEST_READ, b)
                lo = max(c - EDGE, 0.0)
                out.append((c, float(d), lo, d - lo + EDGE))
        return out

    def keep(self, c, d, heard):
        """Words read for the stretch c..d (with padding around it): the ones in the stretch are kept."""
        self.words += [w for w in heard if c <= (w["s"] + w["e"]) / 2 < d]
        self.spans.append([c, d])
        self.words.sort(key=lambda w: w["s"])
        self.spans = merge(self.spans)

    def save(self):
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"key": self.key, "spans": self.spans, "words": self.words}, f, ensure_ascii=False)
            os.replace(tmp, self.path)
        except OSError:
            pass                # then the next clip simply reads its speech again


def merge(spans):
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1] + .01:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def transcript_for(sid, model, language, roman, task, separate=False):
    """A stream's saved words, reused only when they were heard the same way: same model, language, script, task
    and voice separation. Changing caption quality reads the speech fresh."""
    from .paths import words_file
    name = getattr(model, "clipstudio_name", "")
    key = "|".join(str(v) for v in (name, language or "", bool(roman), task, "voice" if separate else ""))
    path = words_file(sid)
    if name == AI_MODEL:                        # each quality has its own file, so none pushes another's words out
        path = path[:-len(".json")] + ".ai.json"
    elif separate or name == STUDIO_MODEL:
        path = path[:-len(".json")] + ".studio.json"
    return Transcript(path, key, separate)
