"""Every word said across a whole stream, with times, read only where there is talking.

Whole-stream speech recognition is slow on a CPU, so only the stretches the event track marks as speech are read,
and the 10-minute chunks with the most going on (kills, deaths, laughs, shouts, boss bars) go first, so the parts a
long video most needs have words soonest. Words go into the same transcript the clips use (transcribe.Transcript),
so speech already read for a clip is never read again, and a stopped run carries on where it left off.
"""
import numpy as np

from . import signals

WEIGHTS = {"kill": 4, "death": 4, "death screen": 3, "clutch": 4, "boss bar": 1, "laugh": 3, "shout": 3,
           "cheer": 2, "chat burst": 1}
JOIN = 1.0              # speech stretches this close are read as one
PAD = .3


def order(events, duration):
    """Chunk starts, busiest first."""
    starts = [a for a, _ in signals.chunks(duration)]
    busy = {a: 0.0 for a in starts}
    for e in events:
        a = max(s for s in starts if s <= e["start"]) if e["start"] >= 0 else 0.0
        busy[a] += WEIGHTS.get(e["kind"], 0)
    return sorted(starts, key=lambda a: (-busy[a], a))


def stretches(events, a, b):
    """The speech in chunk a..b, near stretches joined and padded."""
    out = []
    for e in sorted((e for e in events if e["kind"] == "speech" and e["end"] > a and e["start"] < b),
                    key=lambda e: e["start"]):
        s, t = max(e["start"] - PAD, a), min(e["end"] + PAD, b)
        if out and s - out[-1][1] <= JOIN:
            out[-1][1] = t
        else:
            out.append([s, t])
    return [(s, t) for s, t in out if t - s >= .5]


def read_all(transcript, model, source, events, duration, language=None, roman=True, task="transcribe",
             hotwords=None, on_progress=None):
    """Reads every speech stretch not read yet, busiest chunks first. Returns how many seconds were read now."""
    starts = order(events, duration)
    todo = [(a, s, t) for a in starts for s, t in stretches(events, a, min(a + signals.CHUNK, duration))]
    total = sum(t - s for _, s, t in todo) or 1.0
    done = read_now = 0.0
    for a, s, t in todo:
        missing = sum(d - c for c, d in transcript.missing(s, t))
        if missing:
            transcript.get(model, source, s, t - s, language, roman, task=task, hotwords=hotwords)
            read_now += missing
        done += t - s
        if on_progress:
            on_progress(done / total, a)
    return read_now


def coverage(transcript, events):
    """Share of the speech the transcript has read."""
    talk = [(e["start"], e["end"]) for e in events if e["kind"] == "speech"]
    total = sum(b - a for a, b in talk)
    if not total:
        return 1.0
    missing = sum(sum(d - c for c, d in transcript.missing(a, b)) for a, b in talk)
    return float(np.clip(1 - missing / total, 0, 1))
