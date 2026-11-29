"""One pass over the whole recording, after every stretch has been watched.

The per-stretch notes are already in order. This asks what the player is doing across them, and which stretches
have to stay because a later moment does not make sense without them. It does not write a plot the notes do not
support. With no notes, or no key, the result says the story was not read.
"""
import json
import re

from .vision import ask_gemini


def incomplete(why):
    return {"status": "incomplete", "beats": [], "summary": "", "why": why}


def _json(text):
    text = (text or "").strip()
    try:
        return json.loads(text)
    except ValueError:
        found = re.search(r"\{.*\}", text, re.DOTALL)
        if not found:
            raise
        return json.loads(found.group(0))


def _num(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return round(min(max(number, 0.0), 1.0), 3)


def notes_of(events):
    """Complete visual notes, in time order. Incomplete stretches are not turned into story."""
    out = []
    for e in events or []:
        data = e.get("data") or {}
        if e.get("kind") == "watch" and data.get("status") == "complete" and data.get("summary"):
            out.append(e)
    return sorted(out, key=lambda e: e["start"])


def assemble(events, key="", game="", ask=None):
    notes = notes_of(events)
    if not notes:
        return incomplete("the video has no completed visual read, so no story was written")
    if not key:
        return incomplete("a visual read exists, but there is no Gemini key to read the story across it")
    lines = ["%.0f-%.0fs [%s] %s" % (e["start"], e["end"], e["data"].get("role") or "?", e["data"]["summary"])
             for e in notes]
    text = (
        "These are notes from watching a gameplay recording in order. Game: %s.\n"
        "Build the story only from these notes. Do not add scenes that are not listed.\n"
        "Return JSON: {\"summary\": one paragraph, \"beats\": [{\"start\", \"end\", \"label\", \"why\", "
        "\"keep\", \"confidence\"}]}.\n"
        "label is setup, progress, climax, payoff or aside. keep is true when cutting this stretch would make "
        "a later note hard to understand. confidence is 0 to 1. Times are seconds, taken from the notes.\n\n%s"
        % (game or "unknown", "\n".join(lines))
    )
    ask = ask or ask_gemini
    try:
        parsed = _json(ask(key, [], text))
    except (OSError, RuntimeError, ValueError, TypeError) as e:
        return incomplete("the story pass did not answer: " + str(e)[:180])
    if not isinstance(parsed, dict):
        return incomplete("the story pass did not return notes")
    beats = []
    for raw in parsed.get("beats") or []:
        if not isinstance(raw, dict):
            continue
        try:
            start, end = float(raw["start"]), float(raw["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if end <= start:
            continue
        why = str(raw.get("why") or "").strip()
        label = str(raw.get("label") or "").strip().lower()
        if label not in ("setup", "progress", "climax", "payoff", "aside") or not why:
            continue
        beats.append({"start": round(start, 2), "end": round(end, 2), "label": label, "why": why,
                      "keep": bool(raw.get("keep")), "confidence": _num(raw.get("confidence"))})
    if not beats and not str(parsed.get("summary") or "").strip():
        return incomplete("the story pass returned nothing usable")
    return {"status": "complete", "beats": beats, "summary": str(parsed.get("summary") or "").strip(), "why": ""}
