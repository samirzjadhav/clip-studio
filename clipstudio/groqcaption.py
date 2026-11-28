"""Backup captions from Groq's free Whisper (free key from console.groq.com/keys).

Used when Gemini cannot answer: every model busy, or the free allowance used up. Groq runs the same Whisper
large-v3 model as Studio, in the cloud, in a second or two per clip and with nothing for this PC to do. Its free
tier allows about eight hours of audio a day. Whisper gives real word timings, so no timing guesswork is needed.
"""
import json
import uuid
import urllib.error
import urllib.request

from .aicaption import audio_clip
from .roman import to_roman

URL = "https://api.groq.com/openai/v1/audio/transcriptions"
MODEL = "whisper-large-v3"
last_error = ""


def form(fields, filename, data):
    """multipart/form-data, as the OpenAI-style audio endpoint wants it. Returns (body, content type)."""
    boundary = "clipstudio" + uuid.uuid4().hex
    out = []
    for name, value in fields:
        out.append(('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n'
                    % (boundary, name, value)).encode("utf-8"))
    out.append(('--%s\r\nContent-Disposition: form-data; name="file"; filename="%s"\r\n'
                'Content-Type: audio/ogg\r\n\r\n' % (boundary, filename)).encode("utf-8") + data + b"\r\n")
    out.append(("--%s--\r\n" % boundary).encode("utf-8"))
    return b"".join(out), "multipart/form-data; boundary=" + boundary


def _post(key, body, content_type, timeout=60):
    req = urllib.request.Request(URL, data=body, method="POST", headers={
        "Authorization": "Bearer " + key, "Content-Type": content_type, "User-Agent": "ClipStudio"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def doubtful(segment):
    """The same rule as transcribe.trusted, for Groq's segments: invented words over game noise are dropped."""
    from .transcribe import HALLUCINATIONS, LOW_CONFIDENCE, REPEATING, SILENT, SUBSCRIBE, UNSURE
    logprob = float(segment.get("avg_logprob", 0))
    text = segment.get("text") or ""
    if HALLUCINATIONS.search(text):
        return True
    if SUBSCRIBE.search(text) and (len(text.split()) <= 6 or float(segment.get("no_speech_prob", 0)) > .3):
        return True
    if float(segment.get("no_speech_prob", 0)) > SILENT and logprob < UNSURE:
        return True
    return logprob < LOW_CONFIDENCE or float(segment.get("compression_ratio", 0)) > REPEATING


def words_from(result, offset, roman=True):
    """Groq's word timings, shifted to stream time, in Roman letters when asked, without doubtful stretches."""
    bad = [(float(s["start"]), float(s["end"])) for s in result.get("segments") or [] if doubtful(s)]
    out = []
    for w in result.get("words") or []:
        try:
            text, a, b = str(w["word"]).strip(), float(w["start"]), float(w["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if text and not any(x <= (a + b) / 2 <= y for x, y in bad):
            out.append({"w": to_roman(text) if roman else text, "s": round(offset + a, 3), "e": round(offset + b, 3)})
    return out


def transcribe(key, source, start, length, language=None, roman=True, track=0):
    """([{"w","s","e"}], language) for the window, like transcribe.transcribe_window."""
    fields = [("model", MODEL), ("response_format", "verbose_json"), ("timestamp_granularities[]", "word"),
              ("temperature", "0")]
    if language:
        fields.append(("language", language.split("-")[0]))
    body, content_type = form(fields, "clip.ogg", audio_clip(source, start, length, track))
    try:
        result = _post(key, body, content_type)
    except urllib.error.HTTPError as e:
        detail = e.read()[:200].decode("utf-8", "replace")
        if e.code in (401, 403):
            raise RuntimeError("the Groq key was not accepted. Check it in Settings.") from None
        raise RuntimeError("Groq did not answer (HTTP %d %s)" % (e.code, detail)) from None
    from .gamelines import drop
    return drop(words_from(result, start, roman)), result.get("language") or language or ""
