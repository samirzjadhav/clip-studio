"""Highlights from the event track, judged in context.

A highlight starts from an anchor: a kill, death, clutch or assist, a death screen, a laugh, shout or cheer, a chat
burst, or a burst of scary music. A sudden loud moment never starts one: loudness is supporting evidence only. Around it the profile's windows give the build-up before it
(lead_up_s: the fight before a kill, the walk before a scare) and the reaction after it (reaction_s). The anchor is
a highlight only when the evidence around it is enough:

    a game event (kill, death, clutch, assist) or a death screen is enough on its own;
    otherwise at least two independent families of evidence are needed (your voice, your reaction, the picture,
    game audio, chat). Loudness and the game sounds YAMNet names come from the same sound, so together they are one
    family ("game audio"): a loud noise alone, or a loud clash that YAMNet calls gunfire, is never a highlight. Your
    voice counts only as a reaction: talk that starts within REPLY seconds after the moment, not talk that was
    already going on;
    and the weighted evidence must reach MIN_SCORE.

Weights and MIN_SCORE are starting rules, tuned against the golden plans (task 4.3).
"""
FAMILY = {"speech": "voice", "teammate talk": "voice",
          "laugh": "reaction", "shout": "reaction", "cheer": "reaction", "webcam movement": "face",
          "death screen": "picture", "boss bar": "picture",
          "kill": "game", "death": "game", "clutch": "game", "assist": "game",
          "gunfire": "game sound", "explosion": "game sound", "footsteps": "game sound", "creak": "game sound",
          "thump or bang": "game sound", "door": "game sound", "growl": "game sound", "breathing": "game sound",
          "heartbeat": "game sound", "scary music": "game sound", "whoosh": "game sound", "sound effect": "game sound",
          "loud jump": "game sound", "chat burst": "chat",
          "action": "picture", "new views": "picture", "visual surprise": "picture", "watch": "picture"}
REPLY = 2.0             # talk starting this soon after the moment is a reaction to it
WEIGHT = {"kill": 4, "death": 4, "clutch": 5, "assist": 2, "death screen": 3, "laugh": 4, "shout": 4, "cheer": 3,
          "chat burst": 1.5, "scary music": 1.5, "boss bar": 1, "loud jump": 1, "webcam movement": .5,
          "speech": .3, "teammate talk": .5, "footsteps": .4, "creak": .5, "thump or bang": .6, "door": .4,
          "growl": .8, "breathing": .3, "heartbeat": .8, "gunfire": .5, "explosion": .7, "whoosh": .3,
          "sound effect": .5, "action": .8, "new views": .4, "visual surprise": .5, "watch": 4}
ANCHORS = ("kill", "death", "clutch", "assist", "death screen", "laugh", "shout", "cheer", "chat burst",
           "scary music", "watch")
ON_ITS_OWN = ("kill", "death", "clutch", "assist", "death screen", "watch")
MIN_SCORE = 2.0
NAMES = {"kill": "Kill", "death": "Death", "clutch": "Clutch", "assist": "Assist", "death screen": "Death screen",
         "laugh": "Laugh", "shout": "Shout", "cheer": "Cheering", "chat burst": "Chat burst",
         "scary music": "Scary music", "loud jump": "Loud moment", "boss bar": "Boss fight", "speech": "Talking",
         "teammate talk": "Teammates talking", "webcam movement": "Webcam movement"}


def name_of(e):
    if e["kind"] == "kill" and e.get("data", {}).get("label"):
        return e["data"]["label"]
    if e["kind"] == "watch":
        role = (e.get("data") or {}).get("role") or "scene"
        return role[:1].upper() + role[1:]
    return NAMES.get(e["kind"], e["kind"].capitalize())


def candidate(anchor, events, profile):
    """The anchor with its build-up and reaction windows, the evidence in them, and whether it is a highlight."""
    t = anchor["start"]
    start, end = t - float(profile["lead_up_s"]), max(anchor["end"], t) + float(profile["reaction_s"])
    near = [e for e in events if e["end"] >= start and e["start"] <= end and e["kind"] in WEIGHT]
    # the families count only close to the anchor: a reaction belongs to its moment, not to anything in the build-up
    close = [e for e in near if e["end"] >= t - 2 and e["start"] <= max(anchor["end"], t) + float(profile["reaction_s"])]
    families = sorted({FAMILY[e["kind"]] for e in close if e["kind"] in FAMILY and
                       (FAMILY[e["kind"]] != "voice" or t <= e["start"] <= t + REPLY)})
    score = sum(WEIGHT[e["kind"]] * e["confidence"] for e in near)
    alone = anchor["kind"] in ON_ITS_OWN
    enough = alone or len(families) >= 2
    if anchor["kind"] == "watch" and (anchor.get("data") or {}).get("measured"):
        confidence = anchor["confidence"]          # the model's own number, not a rescaled total
    else:
        confidence = round(min(score / 6.0, 1.0), 3)
    top = sorted(near, key=lambda e: -WEIGHT[e["kind"]] * e["confidence"])
    words = []
    for e in [anchor] + top:
        n = name_of(e)
        if n not in words:
            words.append(n)
    return {"t": t, "start": max(start, 0.0), "end": end, "score": round(score, 2), "families": families,
            "anchor": anchor["kind"], "signals": [e["id"] for e in near if "id" in e],
            "highlight": enough and score >= MIN_SCORE,
            "confidence": confidence,
            "reason": " + ".join(words[:3]) + (" (with the build-up before it)" if alone else "")}


def worth_watching(e):
    """A visual note is a highlight only when the model finished it and the scene is one we keep."""
    if e["kind"] != "watch":
        return True
    data = e.get("data") or {}
    return data.get("status") == "complete" and data.get("measured") and data.get("role") in (
        "conversation", "cinematic", "dialogue", "combat", "boss", "exploration", "discovery",
        "suspense", "decision", "funny")


def highlights(events, profile):
    """Highlights in time order, overlapping ones merged (the stronger one's reason kept)."""
    found = [candidate(e, events, profile) for e in events if e["kind"] in ANCHORS and worth_watching(e)]
    found = sorted((c for c in found if c["highlight"]), key=lambda c: c["start"])
    out = []
    for c in found:
        if out and c["start"] <= out[-1]["end"]:
            last = out[-1]
            keep = last if last["score"] >= c["score"] else c
            merged = dict(keep, start=min(last["start"], c["start"]), end=max(last["end"], c["end"]),
                          signals=sorted(set(last["signals"]) | set(c["signals"])),
                          anchors=last.get("anchors", [last["t"]]) + [c["t"]])
            out[-1] = merged
        else:
            out.append(dict(c, anchors=[c["t"]]))
    return out
