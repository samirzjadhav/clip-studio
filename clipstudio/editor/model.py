"""Edit decisions: every change the editor proposes, with why, how sure it is, and what the user made of it.

A plan is a list of decisions over the original recording's time. KEEP and CUT decisions tile the whole recording;
ZOOM, TRANSITION and the other effects sit on top. Each decision has a state:

    proposed  the editor suggested it and the user has not touched it
    accepted  the user said yes
    rejected  the user said no: a rejected CUT keeps its stretch, a rejected KEEP cuts it, a rejected effect is off,
              and a rejected SHORTEN, COMPRESS or MONTAGE keeps the whole stretch at normal speed
    changed   the user moved or reshaped it (it counts as accepted)

The original proposal is kept inside each decision, so "restore" can always put it back. Every change is written to
an append-only history beside the plan, so undo and redo still work after the app is closed and opened again. The
recording itself is only ever read.
"""
import json
import os

from ..paths import data_dir

VERSION = 2
ACTIONS = ("KEEP", "CUT", "SHORTEN", "COMPRESS", "MONTAGE", "ZOOM", "SLOW_MOTION", "FREEZE_FRAME", "CAPTION",
           "SOUND_EFFECT", "MUSIC", "TRANSITION")
TIMELINE = ("KEEP", "CUT", "SHORTEN", "COMPRESS", "MONTAGE")      # these tile the recording
STATES = ("proposed", "accepted", "rejected", "changed")
EDITABLE = ("start", "end", "action", "params", "state", "reason")
NAMES = {"KEEP": "Keep", "CUT": "Cut", "SHORTEN": "Shorten", "COMPRESS": "Compress", "MONTAGE": "Montage",
         "ZOOM": "Zoom", "SLOW_MOTION": "Slow motion", "FREEZE_FRAME": "Freeze frame", "CAPTION": "Caption",
         "SOUND_EFFECT": "Sound effect", "MUSIC": "Music", "TRANSITION": "Transition"}


def folder(sid):
    return os.path.join(data_dir(), "editor", str(sid))


def plan_path(sid):
    return os.path.join(folder(sid), "plan.json")


def history_path(sid):
    return os.path.join(folder(sid), "history.jsonl")


def decision(did, start, end, action, reason, confidence, game="", beat="", signals=(), params=None,
             state="proposed", origin="rule"):
    """A new decision. confidence is 0 to 1, or None where nothing measured how sure it is."""
    assert action in ACTIONS and state in STATES, (action, state)
    d = {"id": did, "start": float(start), "end": float(end), "action": action, "params": dict(params or {}),
         "reason": reason, "confidence": None if confidence is None else round(float(confidence), 3),
         "game": game, "beat": beat, "signals": list(signals), "state": state, "origin": origin}
    d["proposed"] = {k: d[k] for k in ("start", "end", "action", "params", "reason")}
    return d


def effective(d):
    """Whether the decision's own action happens in the finished video."""
    return d["state"] != "rejected"


def in_video(d):
    """For a timeline decision: whether its stretch (or part of it, for SHORTEN and MONTAGE) is in the video."""
    if d["action"] == "KEEP":
        return effective(d)
    if d["action"] == "CUT":
        return not effective(d)
    return True             # SHORTEN, COMPRESS, MONTAGE: rejected means the whole stretch at normal speed


def pieces(d):
    """The stretches of a timeline decision that play: [(start, end, speed)]."""
    if not in_video(d):
        return []
    if effective(d) and d["action"] == "COMPRESS":
        return [(d["start"], d["end"], float(d["params"].get("speed", 4)))]
    if effective(d) and d["action"] in ("MONTAGE", "SHORTEN") and d["params"].get("pieces"):
        return [(float(a), float(b), 1.0) for a, b in d["params"]["pieces"]]
    return [(d["start"], d["end"], 1.0)]


class Plan:
    """A plan document and its undo history. Every change goes through `apply`, which saves both."""

    def __init__(self, doc, sid=None, done=None, undone=None):
        self.doc = doc
        self.sid = sid
        self.done = done or []          # change groups that can be undone, oldest first
        self.undone = undone or []      # change groups that can be redone, most recently undone last

    # ---- reading
    @property
    def decisions(self):
        return self.doc["decisions"]

    def get(self, did):
        return next((d for d in self.decisions if d["id"] == did), None)

    def timeline(self):
        return sorted((d for d in self.decisions if d["action"] in TIMELINE), key=lambda d: d["start"])

    def effects(self, action=None):
        return sorted((d for d in self.decisions if d["action"] not in TIMELINE and (action is None or
                                                                                    d["action"] == action)),
                      key=lambda d: d["start"])

    def at(self, t):
        """The timeline decision covering stream time t."""
        line = self.timeline()
        for d in line:
            if d["start"] <= t < d["end"]:
                return d
        return line[-1] if line and t >= line[-1]["start"] else None

    def kept_at(self, t):
        d = self.at(t)
        return d is not None and in_video(d)

    # ---- changing
    def new_id(self):
        n = self.doc.get("next_id", 1)
        self.doc["next_id"] = n + 1
        return "d%d" % n

    def apply(self, ops, record=True):
        """ops: [{"op": "set", "id", "before": {...}, "after": {...}} | {"op": "add", "decision"} |
        {"op": "remove", "decision"}], applied in order as one undo step."""
        for op in ops:
            if op["op"] == "set":
                self.get(op["id"]).update(json.loads(json.dumps(op["after"])))
            elif op["op"] == "add":
                self.decisions.append(json.loads(json.dumps(op["decision"])))
            elif op["op"] == "remove":
                self.doc["decisions"] = [d for d in self.decisions if d["id"] != op["decision"]["id"]]
        if record:
            self.done.append(ops)
            self.undone = []
            self._log({"do": ops})
        self.save()
        return ops

    def set(self, did, **fields):
        d = self.get(did)
        bad = set(fields) - set(EDITABLE)
        assert not bad and d is not None, (did, bad)
        before = {k: json.loads(json.dumps(d[k])) for k in fields}
        if before == fields:
            return None
        return self.apply([{"op": "set", "id": did, "before": before, "after": fields}])

    def accept(self, did):
        return self.set(did, state="accepted")

    def reject(self, did):
        return self.set(did, state="rejected")

    def toggle(self, did):
        """Flips it: a stretch goes in or out of the video; an effect goes on or off."""
        d = self.get(did)
        if d["action"] in TIMELINE:
            return self.set_in_video(did, not in_video(d))
        return self.set(did, state="accepted" if d["state"] == "rejected" else "rejected")

    def set_in_video(self, did, on):
        """For timeline decisions: whether the stretch is in the video. For effects: whether the effect is on.
        Taking a SHORTEN, COMPRESS or MONTAGE out turns it into a cut (restore brings it back)."""
        d = self.get(did)
        if d["action"] in ("SHORTEN", "COMPRESS", "MONTAGE") or d["proposed"]["action"] in ("SHORTEN", "COMPRESS",
                                                                                           "MONTAGE"):
            if in_video(d) == on:
                return None
            return self.set(did, action="CUT", state="changed") if not on else self.restore(did)
        want = on if d["action"] != "CUT" else not on
        if effective(d) == want:
            return None
        return self.set(did, state="accepted" if want else "rejected")

    def restore(self, did):
        """Back to exactly what the editor proposed."""
        d = self.get(did)
        return self.set(did, **json.loads(json.dumps(d["proposed"])), state="proposed")

    def restore_all(self):
        """Every decision back to its proposal, and decisions the user added removed: one undo step."""
        ops = []
        for d in self.decisions:
            if d["origin"] == "user":
                ops.append({"op": "remove", "decision": json.loads(json.dumps(d))})
                continue
            after = dict(json.loads(json.dumps(d["proposed"])), state="proposed")
            before = {k: json.loads(json.dumps(d[k])) for k in after}
            if before != after:
                ops.append({"op": "set", "id": d["id"], "before": before, "after": after})
        return self.apply(ops) if ops else None

    def split(self, t, least=.3):
        """Splits the timeline decision at t in two, so one half can be kept and the other cut: one undo step.
        Returns the new second half's id, or None when t is too near an edge."""
        d = self.at(t)
        if d is None or t - d["start"] < least or d["end"] - t < least:
            return None
        second = json.loads(json.dumps(d))
        second["id"] = self.new_id()
        second["start"] = second["proposed"]["start"] = float(t)
        first_proposed = dict(d["proposed"], end=float(t))
        self.apply([{"op": "set", "id": d["id"], "before": {"end": d["end"], "proposed": d["proposed"]},
                     "after": {"end": float(t), "proposed": first_proposed}},
                    {"op": "add", "decision": second}])
        return second["id"]

    def add(self, action, start, end, reason, params=None, game="", beat=""):
        """A decision the user made: accepted, origin user, no confidence."""
        d = decision(self.new_id(), start, end, action, reason, None, game or self.doc.get("game", ""), beat,
                     params=params, state="accepted", origin="user")
        self.apply([{"op": "add", "decision": d}])
        return d["id"]

    # ---- undo
    def undo(self):
        if not self.done:
            return None
        ops = self.done.pop()
        self.apply([inverse(op) for op in reversed(ops)], record=False)
        self.undone.append(ops)
        self._log({"undo": True})
        return ops

    def redo(self):
        if not self.undone:
            return None
        ops = self.undone.pop()
        self.apply(ops, record=False)
        self.done.append(ops)
        self._log({"redo": True})
        return ops

    # ---- disk
    def save(self):
        if self.sid is None:
            return
        os.makedirs(folder(self.sid), exist_ok=True)
        path = plan_path(self.sid)
        with open(path + ".part", "w", encoding="utf-8") as f:
            json.dump(self.doc, f)
        os.replace(path + ".part", path)

    def _log(self, entry):
        if self.sid is None:
            return
        os.makedirs(folder(self.sid), exist_ok=True)
        with open(history_path(self.sid), "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")


def inverse(op):
    if op["op"] == "set":
        return {"op": "set", "id": op["id"], "before": op["after"], "after": op["before"]}
    return {"op": "remove" if op["op"] == "add" else "add", "decision": op["decision"]}


def replay(lines):
    """The undo and redo stacks from the history file's lines."""
    done, undone = [], []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue                    # a line cut short by a crash
        if "do" in entry:
            done.append(entry["do"])
            undone = []
        elif entry.get("undo") and done:
            undone.append(done.pop())
        elif entry.get("redo") and undone:
            done.append(undone.pop())
    return done, undone


def load(sid):
    """The saved plan with its history, or None."""
    try:
        with open(plan_path(sid), encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return None
    if doc.get("version") != VERSION or not isinstance(doc.get("decisions"), list):
        return None
    try:
        with open(history_path(sid), encoding="utf-8") as f:
            done, undone = replay(f.readlines())
    except OSError:
        done, undone = [], []
    return Plan(doc, sid, done, undone)


def create(sid, doc):
    """A fresh plan: any old history goes, since it described another plan."""
    os.makedirs(folder(sid), exist_ok=True)
    try:
        os.remove(history_path(sid))
    except OSError:
        pass
    plan = Plan(doc, sid)
    plan.save()
    return plan


def to_render(plan):
    """What the renderer needs: kept parts in order, the zooms and static that are on, and the chapters."""
    parts = []
    for d in plan.timeline():
        for a, b, k in pieces(d):
            if parts and k == 1 and len(parts[-1]) == 2 and a - parts[-1][1] < .05:
                parts[-1][1] = b
            else:
                parts.append([a, b] if k == 1 else [a, b, k])
    zooms = sorted((d["start"], "game") for d in plan.effects("ZOOM") if effective(d))
    glitches = sorted(d["start"] for d in plan.effects("TRANSITION")
                      if effective(d) and d["params"].get("style", "static") == "static")
    return {"parts": [tuple(p) for p in parts if p[1] - p[0] >= .2], "zooms": zooms, "glitches": glitches,
            "chapters": [tuple(c) for c in plan.doc.get("chapters", [])]}


def summary(plan):
    line = plan.timeline()
    kept = [d for d in line if in_video(d)]
    made = to_render(plan)
    count = lambda action: sum(1 for d in plan.effects(action) if effective(d) and plan.kept_at(d["start"]))  # noqa
    from ..longform import output_length
    return {"stream": plan.doc["duration"], "kept": output_length(made["parts"]),
            "cut": sum(d["end"] - d["start"] for d in line if not in_video(d)), "parts": len(made["parts"]),
            "cuts": sum(1 for d in line if not in_video(d)), "zooms": count("ZOOM"),
            "glitches": count("TRANSITION"),
            "changed": sum(1 for d in plan.decisions if d["state"] != "proposed"),
            "review": sum(1 for d in plan.decisions if d["state"] == "proposed" and (
                d.get("review") or (d["confidence"] is not None and d["confidence"] < plan.doc.get("review_below", .6))))}
