"""AI captions with Google Gemini (free API key from aistudio.google.com/apikey).

Local speech models struggle with fast Hinglish over game sound: they mishear words, and they caption the game's own
voice lines ("One enemy remaining") as if the streamer said them. Gemini listens to the clip's audio and is told to
write down only the streamer, in Hinglish the way people type it. It gives short phrases with times; each phrase's
words are spread across its time, which is plenty for captions of three words at a time.

Only the clip windows being captioned are sent, as small compressed audio. The free tier has rate limits, so calls
wait and retry, and the caller falls back to the local model when the AI cannot answer.
"""
import base64
import json
import re
import subprocess
import time
import urllib.error
import urllib.request

import os

from .media import HIDE, input_args
from .paths import data_dir, tool

API = "https://generativelanguage.googleapis.com/v1beta"
PREFERRED = ("gemini-3.5-flash", "gemini-3-flash-preview")     # answered well on real Hinglish clips
TRIES = 10                  # models to try before giving up: on busy days most Flash models refuse for a while
_order = {}
_worked = {}                # key: the model that last answered, tried first next time
WAIT = 45                   # seconds for one answer: a minute of audio takes about ten; longer means it is stuck
last_error = ""
_resting_until = 0.0        # after every model said the free limit is used up: local captions until then
REST = 15 * 60             # why the last call fell back to the local model, for the progress note

PROMPT = """You are writing burned-in captions for a gaming YouTube Short.

Transcribe ONLY what the streamer says: the person talking live on the microphone.
Do NOT transcribe the game: no character dialogue, announcer or agent voice lines (for example "Spike planted",
"One enemy remaining", "Dropping a smoke"), cutscenes, music lyrics, or teammates' radio voice lines.
{script}
Keep slang, names and game words as said (bhai, yaar, arre, clutch, plant, Jett, Reyna).
Do not translate, summarise or add words that were not said. If the streamer says nothing, return an empty list.
{context}
Return JSON: a list of phrases in the order spoken, each {{"start": seconds, "end": seconds, "text": "..."}}.
Times are seconds from the start of this audio, with one decimal. Keep each phrase to 1-5 words, so the times stay
close to when each word is said."""

ROMAN = ("Write Hindi words in Roman letters, the way Indians type Hinglish on YouTube (kya, bhai, yaar, nahi, "
         "theek hai, kar raha hai), and English words in English. Never use Devanagari.")
NATIVE = "Write Hindi in Devanagari script and English words in English."
ENGLISH = "Write the words in English, exactly as spoken."


def audio_clip(source, start, length, track=0):
    """The window as small mono Ogg Opus, which Gemini reads and which keeps a minute well under a megabyte."""
    cmd = [tool("ffmpeg"), "-v", "error", "-ss", "%.3f" % max(start, 0), "-t", "%.3f" % length, *input_args(source),
           "-map", "0:a:%d" % track, "-ac", "1", "-ar", "16000", "-c:a", "libopus", "-b:a", "32k", "-f", "ogg", "-"]
    out = subprocess.run(cmd, capture_output=True, creationflags=HIDE)
    if out.returncode or not out.stdout:
        raise RuntimeError("could not read the audio: " + out.stderr.decode("utf-8", "replace").strip()[-150:])
    return out.stdout


def _call(url, key, body=None, timeout=120):
    headers = {"x-goog-api-key": key}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8") if body is not None else None,
                                 method="POST" if body is not None else "GET", headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def models(key):
    """Model names change often, so the key is asked which Flash models it can use: newest first, full before lite."""
    if key in _order:
        return _order[key]
    found = []
    try:
        for m in _call(API + "/models?pageSize=1000", key, timeout=30).get("models", []):
            name = m.get("name", "").split("/", 1)[-1]
            if "generateContent" not in (m.get("supportedGenerationMethods") or []) or "flash" not in name:
                continue
            if any(x in name for x in ("image", "tts", "live", "embed", "thinking", "native-audio", "omni")):
                continue
            found.append(name)
    except urllib.error.HTTPError as e:
        if e.code in (400, 401, 403):
            raise RuntimeError("the Gemini key was not accepted. Check it in Settings.") from None
    except (OSError, ValueError):
        pass

    def version(name):
        nums = re.findall(r"\d+(?:\.\d+)?", name)
        return float(nums[0]) if nums else 0.0
    found.sort(key=lambda n: (-version(n), "lite" in n, "preview" in n or "exp" in n, len(n)))
    order = [m for m in PREFERRED if m in found] + [m for m in found if m not in PREFERRED]
    _order[key] = (order or list(PREFERRED))[:TRIES]
    return _order[key]


COOL = 10 * 60             # a model that said busy, limited or hung is left alone this long
_cooling = {}               # model: when it may be asked again
requests_made = 0           # how many calls this run made, for the progress note


def state_file():
    return os.path.join(data_dir(), "gemini-state.json")


def load_state(key):
    """What earlier runs learned, kept between app starts (every caption job is a new process): the model that
    answered, the ones resting, and whether the free allowance is used up."""
    global _resting_until
    try:
        with open(state_file(), encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return
    now = time.time()
    if saved.get("worked") and key not in _worked:
        _worked[key] = saved["worked"]
    for model, until in (saved.get("cooling") or {}).items():
        if until > now:
            _cooling[model] = max(_cooling.get(model, 0), until)
    _resting_until = max(_resting_until, float(saved.get("resting_until") or 0))


def save_state(key):
    now = time.time()
    try:
        with open(state_file(), "w", encoding="utf-8") as f:
            json.dump({"worked": _worked.get(key, ""), "resting_until": _resting_until,
                       "cooling": {m: t for m, t in _cooling.items() if t > now}}, f)
    except OSError:
        pass


def ask(key, audios, prompt):
    """One call with one or more audio clips, trying each model that is not resting. Returns the parsed JSON.

    Every refusal costs a request from the free allowance, so a model that is busy (503), rate limited (429) or hangs
    is left alone for COOL seconds instead of being asked again for every clip."""
    global _resting_until, requests_made
    if isinstance(audios, bytes):
        audios = [audios]
    parts = []
    for i, audio in enumerate(audios, 1):
        if len(audios) > 1:
            parts.append({"text": "Audio %d:" % i})
        parts.append({"inline_data": {"mime_type": "audio/ogg", "data": base64.b64encode(audio).decode("ascii")}})
    parts.append({"text": prompt})
    body = {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1}}
    load_state(key)
    now = time.time()
    if now < _resting_until:
        raise RuntimeError("the free Gemini limit is used up for now; the backup captions are used until it resets")
    order = models(key)
    if _worked.get(key) in order:
        order = [_worked[key]] + [m for m in order if m != _worked[key]]
    order = [m for m in order if _cooling.get(m, 0) <= now]
    if not order:
        raise RuntimeError("every Gemini model is busy right now; the backup captions are used for a few minutes")
    last, limited = "no model answered", 0
    for model in order:
        for attempt in range(2):
            try:
                requests_made += 1
                data = _call("%s/models/%s:generateContent" % (API, model), key, body,
                             timeout=min(WAIT + 5 * (len(audios) - 1), 90))
                text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
                result = json.loads(text)
                _worked[key] = model
                save_state(key)
                return result
            except urllib.error.HTTPError as e:
                detail = e.read()[:200].decode("utf-8", "replace")
                last = "%s: HTTP %d %s" % (model, e.code, detail)
                if e.code in (400, 401, 403) and "API key" in detail:
                    raise RuntimeError("the Gemini key was not accepted. Check it in Settings.") from None
                if e.code == 404 and model in _order.get(key, []):
                    _order[key].remove(model)       # retired: never asked again in this run
                if e.code == 429:
                    if attempt == 0:
                        time.sleep(8)   # the free tier allows a few calls a minute: wait once
                        continue
                    limited += 1
                if e.code in (429, 500, 502, 503):
                    _cooling[model] = time.time() + COOL
                break                   # the next model usually answers at once
            except (KeyError, IndexError, ValueError, OSError) as e:
                last = "%s: %s" % (model, str(e)[:150])
                if isinstance(e, TimeoutError) or "timed out" in str(e):
                    _cooling[model] = time.time() + COOL
                    break               # a model that hangs is skipped, not waited on twice
                if attempt == 0:
                    continue
                break
    if limited and limited == len(order):
        _resting_until = time.time() + REST
    save_state(key)
    raise RuntimeError("Gemini did not answer (%s)" % last[:200])


SNAP = .6               # how far a phrase may move to meet the speech the voice detector heard


def speech_regions(source, start, length, track=0):
    """[(a, b)] seconds from the window's start where someone is speaking, from the voice detector faster-whisper
    ships with. Fast on any CPU: about a second for a minute of audio."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    from .media import RATE, audio_window
    audio = audio_window(source, start, length, track)
    found = get_speech_timestamps(audio, VadOptions(threshold=.4, min_silence_duration_ms=150, speech_pad_ms=40))
    return [(r["start"] / RATE, r["end"] / RATE) for r in found]


def spread(tokens, parts):
    """Times for the tokens across the speech in parts [(a, b)], longer words getting more time."""
    weights = [len(t) + 1 for t in tokens]
    total_w = float(sum(weights))
    total_t = sum(b - a for a, b in parts)

    def at(share):          # the moment `share` of the way through the speech, skipping the pauses between parts
        left = share * total_t
        for a, b in parts:
            if left <= b - a:
                return a + left
            left -= b - a
        return parts[-1][1]
    out, done = [], 0.0
    for t, w in zip(tokens, weights):
        out.append((t, at(done / total_w), at((done + w) / total_w)))
        done += w
    return out


def to_words(phrases, offset, length, regions=None):
    """Phrases with rough times become word timings in stream time.

    Gemini's times are only near the speech, so each phrase is matched to the speech the voice detector heard within
    SNAP seconds of it, and its words are laid along that speech, skipping pauses. Without detected speech nearby a
    phrase keeps its own times, its words sharing them by length."""
    words, last = [], 0.0
    items = []
    for p in phrases if isinstance(phrases, list) else []:
        try:
            items.append((float(p["start"]), float(p["end"]), str(p["text"]).split()))
        except (KeyError, TypeError, ValueError):
            continue
    items.sort(key=lambda x: x[0])
    said, run, kept = None, 0, []
    for item in items:          # a phrase may repeat once, as people do; more in a row is the AI looping
        line = " ".join(item[2]).lower().strip(" .,!?")
        run = run + 1 if line == said else 1
        said = line
        if run <= 2:
            kept.append(item)
    for a, b, tokens in kept:
        if not tokens or a >= length:
            continue
        a, b = max(a, 0.0), min(max(b, a + .25 * len(tokens)), length)
        lo, hi = max(a - SNAP, last), min(b + SNAP, length)
        parts = [(max(r0, lo), min(r1, hi)) for r0, r1 in regions or [] if r1 > lo and r0 < hi]
        if not parts or sum(y - x for x, y in parts) < .12 * len(tokens):
            parts = [(max(a, last), max(b, max(a, last) + .2 * len(tokens)))]
        for t, s, e in spread(tokens, parts):
            words.append({"w": t, "s": round(offset + s, 3), "e": round(offset + e, 3)})
        last = parts[-1][1]
    return words


BATCH = 10                  # clip windows per request: one request instead of ten
BATCH_SECONDS = 600         # and at most this much audio in it

MANY = """You will get {n} separate audio clips from a gaming live stream, labelled Audio 1 to Audio {n}.
Treat each clip on its own.

""" + PROMPT.split("Return JSON:")[0] + """Return JSON: a list with one entry per audio, in order:
{{"audio": number, "phrases": [{{"start": seconds, "end": seconds, "text": "..."}}]}}.
Times are seconds from the start of THAT audio, with one decimal. Keep each phrase to 1-5 words, so the times stay
close to when each word is said. A clip where the streamer says nothing gets an empty phrases list."""


def script_for(language, roman, task):
    if task == "translate" or (language or "").startswith("en"):
        return ENGLISH if task == "translate" else ROMAN       # an "English" stream is often Hinglish anyway
    return ROMAN if roman else NATIVE


SPEECH_MISSED = 3.0         # an empty answer for a clip with this much heard speech means the AI skipped it


def ask_many(key, audios, language, roman, task, game):
    """{audio number: phrases} from one request."""
    context = "The game is %s." % game if game else ""
    result = ask(key, audios, MANY.format(n=len(audios), script=script_for(language, roman, task), context=context))
    found = {}
    for entry in result if isinstance(result, list) else []:
        try:
            found[int(entry.get("audio"))] = entry.get("phrases") or []
        except (AttributeError, TypeError, ValueError):
            continue
    return found


def transcribe_many(key, source, windows, language=None, roman=True, track=0, task="transcribe", game=""):
    """Word lists in stream time for each (start, length) window, in order, from one request.

    In a big batch the AI now and then skips a clip. A clip that comes back empty although the voice detector heard
    SPEECH_MISSED seconds of speech in it is asked again, together with any others like it, in one more request.
    One still empty then is None: not read, so it gets its own request later instead of no captions."""
    audios = [audio_clip(source, start, length, track) for start, length in windows]
    found = ask_many(key, audios, language, roman, task, game)
    if not found and any(length > 3 for _, length in windows):
        raise RuntimeError("Gemini answered without any clips")
    regions = []
    for start, length in windows:
        try:
            regions.append(speech_regions(source, start, length, track))
        except Exception:
            regions.append(None)        # rough times are still better than no captions
    heard = [sum(b - a for a, b in r) if r else 0.0 for r in regions]
    skipped = [i for i in range(len(windows)) if not found.get(i + 1) and heard[i] >= SPEECH_MISSED]
    if skipped and len(windows) > 1:
        try:
            again = ask_many(key, [audios[i] for i in skipped], language, roman, task, game)
            for n, i in enumerate(skipped, 1):
                if again.get(n):
                    found[i + 1] = again[n]
        except RuntimeError:
            pass
    out = []
    for i, (start, length) in enumerate(windows):
        if not found.get(i + 1) and heard[i] >= SPEECH_MISSED and len(windows) > 1:
            out.append(None)
        else:
            out.append(to_words(found.get(i + 1, []), start, length, regions[i]))
    return out


def transcribe(key, source, start, length, language=None, roman=True, track=0, task="transcribe", game=""):
    """([{"w","s","e"}], language) for the window, like transcribe.transcribe_window."""
    return transcribe_many(key, source, [(start, length)], language, roman, track, task, game)[0] or [], language or ""
