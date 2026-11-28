"""Today's long video plan (longform.editable, "version 1") as edit decisions.

Version 1 never measured how sure it was. Converted decisions get a starting confidence set by rule from the kind
of evidence behind them (a death or a kill is firmer evidence than a loud noise). These are rule values, not
measurements, and say so in their origin; stage 4's scoring replaces them.
"""
import re

from . import model

ORIGIN = "rule:longform-v1"
EVENT_WORDS = re.compile(r"\b(kill|death|boss|clutch|assist|team kill|goal|k\.o\.|down)\b", re.I)
REACTION_WORDS = re.compile(r"\b(laughing|yelling|cheering|your laugh|your yell)\b", re.I)
SOUND_ONLY = re.compile(r"^(loud moment|gunfire|explosions|sudden loud moment|sound)( \+ (loud moment|gunfire|"
                        r"explosions|sound))?$", re.I)


def keep_confidence(why):
    if EVENT_WORDS.search(why):
        return .9
    if REACTION_WORDS.search(why):
        return .8
    if SOUND_ONLY.match(why):
        return .5           # loudness alone is weak evidence (multimodal-analysis spec)
    return .7               # talking


def cut_confidence(why):
    if why.startswith("Trimmed for length"):
        return .5
    if "only a short sound" in why:
        return .6
    return .85              # no talking and no action at all


def zoom_confidence(why):
    if why == "Added by you":
        return None
    if EVENT_WORDS.search(why):
        return .85
    if REACTION_WORDS.search(why):
        return .7
    return .4


def from_v1(edit, game=""):
    """A version 2 plan document from a version 1 plan. A part the user flipped becomes the editor's proposal,
    rejected, so restoring it is one click."""
    doc = {"version": model.VERSION, "duration": float(edit["duration"]), "kind": edit.get("kind", ""),
           "game": game, "style": edit.get("style", "genre"), "minutes": int(edit.get("minutes") or 0),
           "chapters": [list(c) for c in edit.get("chapters", [])], "decisions": [], "next_id": 1,
           "review_below": .6, "converted_from": 1}
    plan = model.Plan(doc)
    for s in sorted(edit["segments"], key=lambda s: s["a"]):
        keep = s.get("auto", s["keep"])
        action = "KEEP" if keep else "CUT"
        state = "proposed" if s["keep"] == keep else "rejected"
        conf = keep_confidence(s["why"]) if keep else cut_confidence(s["why"])
        doc["decisions"].append(model.decision(plan.new_id(), s["a"], s["b"], action, s["why"], conf,
                                               game=game, state=state, origin=ORIGIN))
    for z in edit.get("zooms", []):
        mine = z.get("why") == "Added by you"
        doc["decisions"].append(model.decision(
            plan.new_id(), z["t"], z["t"] + 1.5, "ZOOM", z.get("why") or "", zoom_confidence(z.get("why") or ""),
            game=game, params={"on": "game", "zoom": 1.2}, origin="user" if mine else ORIGIN,
            state=("accepted" if z["on"] else "rejected") if mine else ("proposed" if z["on"] else "rejected")))
    for g in edit.get("glitches", []):
        doc["decisions"].append(model.decision(
            plan.new_id(), g["t"], g["t"] + .35, "TRANSITION", "TV static after a " + (g.get("why") or "death").lower(),
            .8, game=game, params={"style": "static"}, origin=ORIGIN, state="proposed" if g["on"] else "rejected"))
    return doc


def view(plan):
    """The plan in the shape the long video section draws (segments, zooms, static), each carrying its decision id.
    Timeline decisions show as kept or cut; their "auto" is what the editor proposed."""
    segments = []
    for d in plan.timeline():
        auto = d["proposed"]["action"] != "CUT"
        played = model.pieces(d)
        if not played:
            segments.append({"a": d["start"], "b": d["end"], "keep": False, "auto": auto, "why": d["reason"],
                             "id": d["id"]})
            continue
        at = d["start"]
        for a, b, k in played:
            if a - at > .05:                    # the gap between montage or shortened pieces is cut
                segments.append({"a": at, "b": a, "keep": False, "auto": False, "why": d["reason"], "id": d["id"],
                                 "piece": True})
            seg = {"a": a, "b": b, "keep": True, "auto": auto, "why": d["reason"], "id": d["id"]}
            if k != 1:
                seg["speed"] = k
            segments.append(seg)
            at = b
        if d["end"] - at > .05:
            segments.append({"a": at, "b": d["end"], "keep": False, "auto": False, "why": d["reason"],
                             "id": d["id"], "piece": True})
    zooms = [{"t": d["start"], "why": d["reason"], "on": model.effective(d), "id": d["id"]}
             for d in plan.effects("ZOOM")]
    glitches = [{"t": d["start"], "why": d["reason"], "on": model.effective(d), "id": d["id"]}
                for d in plan.effects("TRANSITION")]
    return {"version": 1, "duration": plan.doc["duration"], "kind": plan.doc.get("kind", ""),
            "style": plan.doc.get("style", "genre"), "minutes": plan.doc.get("minutes", 0), "segments": segments,
            "zooms": zooms, "glitches": glitches, "chapters": plan.doc.get("chapters", [])}
