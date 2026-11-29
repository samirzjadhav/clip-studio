"""The context-aware long video plan: every stretch of the stream kept, removed, shortened, sped up or made a
montage, and why, from what is heard, what is seen on screen, the game's profile and the words said.

No talk does not mean boring. Every quiet stretch is judged by what the picture shows (editor/signals.py):

    meaningful  KEEP     action on screen (fast movement or combat, or movement with game sounds around it: picture
                         and sound together), new views (exploring, a new scene), a boss
                         fight, and in a horror profile the silence leading into a scare (long ones are SHORTENED,
                         keeping their start and the last seconds into the scare)
    dead        REMOVE   only a finished visual read that calls the stretch idle or a menu, or a black loading
                         screen. A picture that merely stops moving is not removed: a locked camera during a
                         conversation looks the same, so that stretch is kept for review until it is identified
    repetitive           calm play with nothing new, in profiles that compress it (battle royale looting,
                         open-world driving, racing: sped up) or montage it (Minecraft mining and building, chores)
    unsure      KEEP     anything else, including every quiet stretch when the picture was not read: kept, with low
                         confidence, marked for review (under 10 seconds between kept parts: kept for continuity,
                         not marked)

Silence alone never removes anything, and loudness never picks a highlight alone (scoring.py). Short pauses up to
the profile's longest pause stay; a cut never falls inside a word, and in dialogue profiles (story, souls-like,
horror) never inside a sentence. Each decision carries a moment score in nine parts (visual interest, gameplay,
story, entertainment, surprise, interactions, reactions, audio, progression), what was seen and what was heard. With
a target length, the unsure stretches go first, then sped-up and montage stretches, then the lowest-scoring kept
ones; highlights and suspense always stay.

Thresholds are starting rules, tuned against the golden plans (task 4.3). Confidence comes from the evidence where
there is a score, otherwise the fixed values named below.
"""
import numpy as np

from . import model, scoring, signals
from .vision import CUT_ROLES, KEEP_ROLES, SHORT_ROLES

ORIGIN = "rule:decide-v3"
PAD = .3
COMPRESS_AT, SPEED = 15.0, 4.0          # repetitive quiet play this long is sped up this much (compress profiles)
TRAVEL_AT = 60.0                        # new views for this long with no talk, in compress profiles: travelling
MONTAGE_AT, PIECE = 60.0, 2.5           # repetitive quiet play this long becomes a montage of moments this long
SUSPENSE_WINDOW = 20.0                  # a silence ending this soon before a scare is suspense
SUSPENSE_LONG, HEAD, TAIL = 12.0, 4.0, 6.0
SCARES = ("shout", "death", "death screen", "loud jump", "scary music", "thump or bang", "growl")
GAME_SOUNDS = ("gunfire", "explosion", "thump or bang", "whoosh", "door", "growl", "sound effect")
BUSY_MOTION = 15.0                      # moderate movement on screen ...
SOUND_NEAR = 2.0                        # ... with game sounds this close: action, even below the fast-motion mark
CONTINUITY = 10.0                       # an unsure quiet stretch shorter than this between kept parts: continuity
SUSPENSE_SOUNDS = ("footsteps", "creak", "breathing", "heartbeat", "growl", "scary music")   # inside a horror silence
SENTENCE_GAP = 2.5                      # a pause shorter than this, mid-sentence, stays in dialogue profiles
CONFIDENCE = {"talk": .8, "teammates": .7, "boss fight": .7, "suspense": .7, "pause": .6, "action": .7,
              "new views": .6, "idle": .7, "compress": .55, "montage": .5, "unsure": .35}
KEEP, QUIET, STILL, SUSPENSE, ACTIVE, IDLE, CALM = 1, 0, 2, 3, 4, 5, 6
PARTS = ("visual interest", "gameplay", "story", "entertainment", "surprise", "interactions", "reactions",
         "audio", "progression")
PART_WEIGHT = {"visual interest": .15, "gameplay": .2, "story": .1, "entertainment": .15, "surprise": .05,
               "interactions": .05, "reactions": .1, "audio": .05, "progression": .15}
SEEN = {"action": "fast movement or combat", "new views": "new places or a new scene",
        "idle": "almost nothing changing", "boss bar": "a boss health bar", "death screen": "a death screen",
        "webcam movement": "you moving on camera", "visual surprise": "a sudden change on screen",
        "still screen": "a menu, map or loading screen", "kill": "a kill", "death": "a death", "clutch": "a clutch"}
HEARD = {"speech": "talking", "teammate talk": "teammates talking", "laugh": "laughter", "shout": "shouting",
         "cheer": "cheering", "scary music": "scary music", "footsteps": "footsteps", "creak": "a creak",
         "thump or bang": "a thump or bang", "growl": "a growl", "breathing": "breathing", "heartbeat": "a heartbeat",
         "gunfire": "gunfire (YAMNet)", "explosion": "an explosion (YAMNet)", "loud jump": "a sudden loud moment",
         "chat burst": "chat going fast", "door": "a door (YAMNet)", "whoosh": "a whoosh"}


def word_edges(words):
    return [(float(w["s"]), float(w["e"]), str(w.get("w", ""))) for w in words or ()]


def inside_word(t, words):
    for s, e, _ in words:
        if s < t < e:
            return s, e
    return None


def same_sentence(a, b, words):
    """Whether talk before a and after b is one sentence: no full stop before a and the pause is short."""
    before = [w for w in words if w[1] <= a + .05]
    after = [w for w in words if w[0] >= b - .05]
    if not before or not after or b - a >= SENTENCE_GAP:
        return False
    return not before[-1][2].rstrip().endswith((".", "?", "!", "।"))


def spread(n, events, kinds, value, arr, pad=0.0):
    for e in events:
        if e["kind"] in kinds:
            lo, hi = max(int(e["start"] - pad), 0), min(int(np.ceil(e["end"] + pad)), n)
            arr[lo:hi] = np.maximum(arr[lo:hi], value * e.get("confidence", 1.0))


def moment_parts(events, n, lanes, profile):
    """Per second, each part of the moment score, 0 to 1. Loudness is a small share of the audio part only."""
    parts = {p: np.zeros(n) for p in PARTS}
    motion = np.asarray((lanes or {}).get("motion", []), dtype=np.float64)[:n]
    newness = np.asarray((lanes or {}).get("newness", []), dtype=np.float64)[:n]
    if motion.size:
        parts["visual interest"][:motion.size] = np.clip(motion / 40, 0, 1) * .6 + np.clip(newness / 35, 0, 1) * .4
        parts["progression"][:newness.size] = np.clip(newness / 35, 0, 1) * .5
    spread(n, events, ("kill", "death", "clutch"), 1.0, parts["gameplay"], 4)
    spread(n, events, ("assist", "boss bar"), .7, parts["gameplay"])
    spread(n, events, ("action",), .6, parts["gameplay"])
    spread(n, events, ("speech",), 1.0 if profile.get("whole_dialogue") else .4, parts["story"])
    spread(n, events, ("laugh", "shout", "cheer"), 1.0, parts["entertainment"], 2)
    spread(n, events, ("chat burst",), .7, parts["entertainment"])
    spread(n, events, ("visual surprise", "death screen", "scary music"), .8, parts["surprise"], 1)
    spread(n, events, ("teammate talk",), 1.0, parts["interactions"])
    spread(n, events, ("speech",), .4, parts["interactions"])
    spread(n, events, ("laugh", "shout", "cheer"), 1.0, parts["reactions"], 2)
    spread(n, events, ("webcam movement",), .4, parts["reactions"])
    spread(n, events, ("footsteps", "creak", "thump or bang", "growl", "breathing", "heartbeat", "gunfire",
                       "explosion", "door", "whoosh", "sound effect"), .5, parts["audio"])
    spread(n, events, ("scary music",), .8, parts["audio"])
    spread(n, events, ("loud jump",), .3, parts["audio"])         # loudness: one small share of one part
    spread(n, events, ("kill", "death", "clutch"), 1.0, parts["progression"])
    for e in events:
        data = e.get("data") or {}
        if e.get("kind") != "watch" or data.get("status") != "complete":
            continue
        lo, hi = max(int(e["start"]), 0), min(int(np.ceil(e["end"])), n)
        for name, key in (("visual interest", "visual_score"), ("gameplay", "gameplay_score"),
                          ("story", "story_score"), ("entertainment", "entertainment_score")):
            if data.get(key) is not None:
                parts[name][lo:hi] = np.maximum(parts[name][lo:hi], data[key])
    return parts


def describe(events, a, b, lanes, table, empty):
    """What fills at least a second (or 30%) of a..b, in words."""
    found = []
    least = min(1.0, .3 * (b - a))
    for e in signals.overlapping(events, a, b):
        if min(e["end"], b) - max(e["start"], a) < least and not (e["end"] - e["start"] < least and a <= e["start"] < b):
            continue
        text = table.get(e["kind"])
        if text and text not in found:
            found.append(text)
    if table is SEEN and not found:
        motion = np.asarray((lanes or {}).get("motion", []), dtype=np.float64)[int(a):int(np.ceil(b))]
        if motion.size:
            m = float(motion.mean())
            found.append("little movement" if m < 5 else "some movement" if m < 20 else "lots of movement")
    return ", ".join(found[:4]) or empty


def watch_at(events, t):
    """The visual read covering time t, preferring one the model actually finished."""
    covering = [e for e in events if e.get("kind") == "watch" and e["start"] <= t < e["end"]]
    done = [e for e in covering if (e.get("data") or {}).get("status") == "complete"]
    return (done or covering or [None])[-1]


def plan(events, duration, profile, game="", words=None, target_minutes=0, pause=None, lanes=None, story=None):
    """A version 2 plan document (editor/model.py) for the whole stream. lanes: the per-second picture lanes
    (signals.load_lanes); without them every quiet stretch is unsure and kept."""
    n = int(np.ceil(duration))
    pause = float(profile["max_pause_s"] if pause is None else pause)
    words = word_edges(words)
    seen_picture = bool(lanes and lanes.get("motion"))
    state = np.full(n, QUIET)
    why = [""] * n
    rank = np.zeros(n)                      # which reason wins a second: higher rank wins
    protect = np.zeros(n, bool)
    conf = np.zeros(n)

    def mark(a, b, reason, level, confidence, kind=KEEP, protected=False):
        lo, hi = max(int(np.floor(a)), 0), min(int(np.ceil(b)), n)
        for s in range(lo, hi):
            if level >= rank[s]:
                why[s], rank[s], conf[s] = reason, level, confidence
            if kind == SUSPENSE:
                state[s] = SUSPENSE if rank[s] < 4 else KEEP     # a highlight is kept whole, never shortened
            elif level >= 4 or state[s] != SUSPENSE:
                state[s] = KEEP                                  # talk inside a suspense silence stays suspense
            protect[s] |= protected
    for e in events:
        if e["kind"] == "speech":
            mark(e["start"] - PAD, e["end"] + PAD, "Talking", 1, e.get("confidence") or 0)
        elif e["kind"] == "teammate talk":
            mark(e["start"] - PAD, e["end"] + PAD, "Teammates talking", 1, e.get("confidence") or 0)
        elif e["kind"] == "boss bar":
            mark(e["start"], e["end"], "Boss fight", 2, e.get("confidence") or 0)
    found = scoring.highlights(events, profile)
    for h in found:
        mark(h["start"], h["end"], h["reason"], 4, h["confidence"], protected=True)
    if profile.get("suspense"):
        scares = [e["start"] for e in events if e["kind"] in SCARES]
        creepy = [e["start"] for e in events if e["kind"] in SUSPENSE_SOUNDS]
        for e in events:
            if e["kind"] != "silence":
                continue
            if any(0 <= t - e["end"] <= SUSPENSE_WINDOW for t in scares):
                mark(e["start"], e["end"], "Suspense: the silence before a scare", 3, CONFIDENCE["suspense"],
                     kind=SUSPENSE, protected=True)
            elif any(e["start"] <= t <= e["end"] for t in creepy):
                mark(e["start"], e["end"], "Suspense: a silence with creepy sounds in it", 3, CONFIDENCE["suspense"],
                     kind=SUSPENSE, protected=True)

    # the quiet seconds, judged by what is on screen
    look = np.array([""] * n, dtype=object)          # an object array: names longer than one letter
    for kind in ("new views", "action", "idle"):            # later kinds win where they overlap
        for e in events:
            if e["kind"] == kind:
                look[max(int(e["start"]), 0):min(int(np.ceil(e["end"])), n)] = kind
    for e in events:
        if e["kind"] != "still screen":
            continue
        looks = e["data"].get("looks", "")
        black = looks.startswith("black")          # a dark held frame is loading, not a cinematic
        lo, hi = max(int(e["start"]), 0), min(int(np.ceil(e["end"])), n)
        for s in range(lo, hi):
            if state[s] != QUIET:
                continue
            seen = watch_at(events, s)
            role = ((seen or {}).get("data") or {}).get("role") if (seen or {}).get("data", {}).get("status") == "complete" else ""
            if role in KEEP_ROLES:
                continue                        # a model saw a scene here; the quiet pass keeps it
            if role in CUT_ROLES or black:
                state[s] = STILL
                why[s] = (seen["data"].get("visual") if role in CUT_ROLES else "") or (
                    "Menu or map" if role == "menu" or looks.startswith("menu") else "Black or loading screen")
                conf[s] = seen["confidence"] if role in CUT_ROLES and seen["data"].get("measured") else (
                    e["confidence"] if black else 0)
    motion = np.asarray((lanes or {}).get("motion", []), dtype=np.float64)
    noisy = np.zeros(n, bool)                      # game sounds heard around this second
    for e in events:
        if e["kind"] in GAME_SOUNDS:
            noisy[max(int(e["start"] - SOUND_NEAR), 0):min(int(np.ceil(e["end"] + SOUND_NEAR)), n)] = True
    for s in range(n):
        if state[s] != QUIET:
            continue
        if not look[s] and s < motion.size and motion[s] >= BUSY_MOTION and noisy[s]:
            look[s] = "sounds"
        seen = watch_at(events, s)
        data = (seen or {}).get("data") or {}
        role = data.get("role") if data.get("status") == "complete" else ""
        if role in KEEP_ROLES:
            state[s] = ACTIVE
            why[s] = data.get("visual") or role
            conf[s] = seen["confidence"] if data.get("measured") else 0
        elif role in SHORT_ROLES:
            state[s] = CALM
        elif role in CUT_ROLES:
            state[s] = IDLE
            why[s] = data.get("visual") or "Read as idle"
            conf[s] = seen["confidence"] if data.get("measured") else 0
        elif look[s] == "sounds":
            state[s] = ACTIVE
            why[s] = "Silent gameplay: movement on screen with game sounds (a fight or action)"
            conf[s] = .55
        elif look[s] in ("action", "new views"):
            state[s] = ACTIVE
            why[s] = ("Silent gameplay: fast movement or combat on screen" if look[s] == "action" else
                      "Silent exploring: something new on screen")
            conf[s] = CONFIDENCE[look[s]]
        elif look[s] == "idle":
            # Pixel stillness is not a scene. A locked camera during a conversation looks the same as nobody
            # being there, so it is kept for review until a visual read says it is idle.
            state[s] = CALM
        else:
            state[s] = CALM

    # runs of the same kind; short quiet pauses between kept stretches stay, and in dialogue profiles a pause inside
    # a sentence too
    runs = []
    for s in range(n):
        if runs and runs[-1][2] == state[s]:
            runs[-1][1] = s + 1
        else:
            runs.append([s, s + 1, state[s]])
    runs[-1][1] = duration
    for i, (a, b, kind) in enumerate(runs):
        if kind in (IDLE, CALM) and 0 < i < len(runs) - 1 and runs[i - 1][2] in (KEEP, SUSPENSE, ACTIVE) and \
                runs[i + 1][2] in (KEEP, SUSPENSE, ACTIVE):
            if b - a <= pause:
                runs[i][2] = KEEP
                for s in range(int(a), min(int(np.ceil(b)), n)):
                    why[s], conf[s] = "Short pause", CONFIDENCE["pause"]
            elif profile.get("whole_dialogue") and words and same_sentence(a, b, words):
                runs[i][2] = KEEP
                for s in range(int(a), min(int(np.ceil(b)), n)):
                    why[s], conf[s] = "Pause inside a sentence", CONFIDENCE["pause"]
    merged = []
    for a, b, kind in runs:
        if merged and merged[-1][2] == kind:
            merged[-1][1] = b
        else:
            merged.append([a, b, kind])
    for i, (a, b, kind) in enumerate(merged):       # no cut inside a word
        if kind in (KEEP, SUSPENSE):
            w = inside_word(a, words)
            if w and i > 0:
                merged[i][0] = merged[i - 1][1] = max(w[0] - .1, merged[i - 1][0])
            w = inside_word(b, words)
            if w and i < len(merged) - 1:
                merged[i][1] = merged[i + 1][0] = min(w[1] + .1, merged[i + 1][1])

    doc = {"version": model.VERSION, "duration": float(duration), "kind": profile.get("category", ""), "game": game,
           "style": "context", "minutes": int(target_minutes or 0), "chapters": [], "decisions": [], "next_id": 1,
           "review_below": .6, "planner": "context", "profile": profile.get("file", ""),
           "picture_read": seen_picture}
    plan_ = model.Plan(doc)
    parts = moment_parts(events, n, lanes, profile)

    def add(a, b, action, reason, confidence, params=None, silence=None):
        ids = [e["id"] for e in signals.overlapping(events, a, b) if "id" in e and e["kind"] != "scene change"][:40]
        d = model.decision(plan_.new_id(), a, b, action, reason, confidence, game=game, signals=ids,
                           params=params, origin=ORIGIN)
        lo, hi = max(int(a), 0), max(min(int(np.ceil(b)), n), int(a) + 1)
        d["protected"] = bool(protect[lo:hi].any())
        d["scores"] = {p: round(float(parts[p][lo:hi].mean()), 2) for p in PARTS}
        d["moment"] = round(sum(PART_WEIGHT[p] * d["scores"][p] for p in PARTS), 3)
        d["seen"] = describe(events, a, b, lanes, SEEN, "not read" if not seen_picture else "nothing in particular")
        d["heard"] = describe(events, a, b, lanes, HEARD, "silence")
        if silence:
            d["silence"] = silence
        d["review"] = silence == "unsure"
        doc["decisions"].append(d)
        return d
    kept_kinds = (KEEP, SUSPENSE, ACTIVE)
    for i, (a, b, kind) in enumerate(merged):
        if b - a < .05:
            continue
        lo, hi = max(int(a), 0), max(min(int(np.ceil(b)), n), int(a) + 1)
        between = 0 < i < len(merged) - 1 and merged[i - 1][2] in kept_kinds and merged[i + 1][2] in kept_kinds
        if kind == CALM and between and b - a < CONTINUITY:
            pixel_idle = any(e["kind"] == "idle" for e in signals.overlapping(events, a, b))
            if pixel_idle:
                add(a, b, "KEEP", "Unsure: the picture barely changes between kept parts, and the scene was not "
                    "identified, so it is not cut", None, silence="unsure")
            else:
                add(a, b, "KEEP", "A short quiet moment between kept parts, kept so the video flows", None,
                    silence="continuity")
            continue
        if kind in (KEEP, SUSPENSE):
            span = [s for s in range(lo, min(hi, n)) if why[s]]
            best = max(span, key=lambda s: (rank[s], conf[s])) if span else lo
            reason = why[best] or "Kept"
            if kind == SUSPENSE and b - a > SUSPENSE_LONG:
                add(a, b, "SHORTEN", reason + "; long, so its start and the last seconds into the scare stay",
                    CONFIDENCE["suspense"], {"pieces": [[a, a + HEAD], [b - TAIL, b]]}, "meaningful")
            else:
                add(a, b, "KEEP", reason, float(conf[best]) or None,
                    silence="meaningful" if kind == SUSPENSE else None)
        elif kind == ACTIVE:
            travelling = profile.get("quiet_play") == "compress" and b - a >= TRAVEL_AT and \
                not any(e["kind"] == "action" for e in signals.overlapping(events, a, b))
            if travelling:
                add(a, b, "COMPRESS", "A long stretch moving through new places with no talk or action, sped up %gx "
                    "(travelling)" % SPEED, CONFIDENCE["compress"], {"speed": SPEED}, "meaningful")
            else:
                span = [s for s in range(lo, min(hi, n)) if why[s]]
                add(a, b, "KEEP", why[span[0]] if span else "Silent gameplay", float(conf[lo]) or .6,
                    silence="meaningful")
        elif kind == STILL:
            add(a, b, "CUT", why[lo] or "Menu, map or loading screen", float(conf[lo]) or .6, silence="dead")
        elif kind == IDLE:
            span = [s for s in range(lo, min(hi, n)) if why[s]]
            add(a, b, "CUT", why[span[0]] if span else "Read as idle", float(conf[lo]) or None, silence="dead")
        else:                                       # calm play, or the picture was not read
            quiet_play = profile.get("quiet_play", "cut") if seen_picture else "keep"
            if quiet_play == "compress" and b - a >= COMPRESS_AT:
                add(a, b, "COMPRESS", "Calm play with nothing new, no talk and no events, sped up %gx (in this kind "
                    "of game usually looting or driving)" % SPEED, CONFIDENCE["compress"], {"speed": SPEED},
                    "repetitive")
            elif quiet_play == "montage" and b - a >= MONTAGE_AT:
                count = int(np.clip(round((b - a) / 40), 3, 8))
                centres = [a + (b - a) * (.1 + .8 * (i + .5) / count) for i in range(count)]
                add(a, b, "MONTAGE", "Long calm play with nothing new and no talk (in this kind of game usually "
                    "mining, building or chores) as a montage of %d moments" % count, CONFIDENCE["montage"],
                    {"pieces": [[c - PIECE / 2, c + PIECE / 2] for c in centres]}, "repetitive")
            else:
                pixel_idle = any(e["kind"] == "idle" for e in signals.overlapping(events, a, b))
                add(a, b, "KEEP", (
                    "Unsure: the picture barely changes, but the scene was not identified, so it is not cut"
                    if pixel_idle else
                    "Unsure: no talk, and the game moves without anything clear happening; kept for you to check"
                    if seen_picture else
                    "Unsure: no talk, and the picture has not been read yet; kept for you to check"),
                    None, silence="unsure")

    if target_minutes:
        trim(plan_, target_minutes * 60)
    note_what_was_seen(doc, events)
    apply_story(doc, story)
    add_effects(plan_, found, profile, events, game)
    doc["chapters"] = chapters(events, plan_)
    doc["highlights"] = len(found)
    return doc


def trim(plan_, target_s):
    """Down to the target: unsure stretches first, then sped-up and montage ones, then the lowest-scoring kept
    stretches. Highlights and suspense stay."""
    def length():
        from ..longform import output_length
        return output_length(model.to_render(plan_)["parts"])
    line = plan_.timeline()
    drop = sorted((d for d in line if d.get("silence") in ("unsure", "continuity")),
                  key=lambda d: d.get("moment", 0))
    drop += [d for d in line if d["action"] in ("COMPRESS", "MONTAGE")]
    drop += sorted((d for d in line if d["action"] == "KEEP" and not d.get("protected") and
                    d.get("silence") not in ("unsure", "continuity")),
                   key=lambda d: (d.get("moment", 0), -(d["end"] - d["start"])))
    for d in drop:
        if length() <= target_s:
            break
        reason = "Trimmed for length (%s)" % d["reason"]
        d.update(action="CUT", reason=reason, confidence=.5)
        d["proposed"].update(action="CUT", reason=reason, params={})
        d["params"] = {}
        d["review"] = False


def add_effects(plan_, found, profile, events, game):
    """Snap zooms on the highlights that stay (every kill, death and clutch, then the rest by score within the
    profile's budget and spacing), and TV static after a death where the profile marks deaths that way."""
    from ..longform import ZOOM_GAME, output_length
    budget = profile["effects"].get("zoom", {"per_minute": .4, "min_gap_s": 15})
    minutes = output_length(model.to_render(plan_)["parts"]) / 60
    room = max(int(round(budget["per_minute"] * minutes)), 1 if found else 0)
    chosen = []
    for h in sorted(found, key=lambda h: (h["anchor"] not in scoring.ON_ITS_OWN, -h["score"])):
        if not plan_.kept_at(h["t"]):
            continue
        must = h["anchor"] in scoring.ON_ITS_OWN
        if not must and (len(chosen) >= room or any(abs(h["t"] - c) < budget["min_gap_s"] for c in chosen)):
            continue
        chosen.append(h["t"])
        d = model.decision(plan_.new_id(), h["t"], h["t"] + 1.5, "ZOOM", h["reason"], h["confidence"], game=game,
                           signals=h["signals"][:40], params={"on": "game", "zoom": ZOOM_GAME}, origin=ORIGIN)
        plan_.doc["decisions"].append(d)
    if "transition" in profile["effects"]:
        for e in events:
            if e["kind"] in ("death", "death screen") and plan_.kept_at(e["start"] + 1.5):
                if any(abs(d["start"] - e["start"] - 1.5) < 5 for d in plan_.effects("TRANSITION")):
                    continue
                d = model.decision(plan_.new_id(), e["start"] + 1.5, e["start"] + 1.85, "TRANSITION",
                                   "TV static after a death", .8, game=game, signals=[e.get("id", "")],
                                   params={"style": "static"}, origin=ORIGIN)
                plan_.doc["decisions"].append(d)


def note_what_was_seen(doc, events):
    """Puts the model's own sentences on each stretch. Motion labels are not presented as a finished look at the scene."""
    for d in doc["decisions"]:
        if d["action"] not in model.TIMELINE:
            continue
        done = [e for e in signals.overlapping(events, d["start"], d["end"])
                if e.get("kind") == "watch" and (e.get("data") or {}).get("status") == "complete"]
        d.setdefault("visual", "")
        d.setdefault("gameplay", "")
        d.setdefault("story_note", "")
        if not done:
            d["analysis"] = "incomplete"
            if d.get("seen") in ("almost nothing changing", "nothing in particular", "not read", "little movement"):
                d["seen"] = "incomplete: the scene was not identified"
            continue
        data = max(done, key=lambda e: min(e["end"], d["end"]) - max(e["start"], d["start"]))["data"]
        d["analysis"] = "complete" if data.get("measured") else "uncertain"
        d["visual"] = data.get("visual") or ""
        d["gameplay"] = data.get("gameplay") or ""
        d["story_note"] = data.get("story") or ""
        if d["visual"]:
            d["seen"] = d["visual"]
        if not data.get("measured"):
            d["confidence"] = None
        if data.get("role") in KEEP_ROLES and d["action"] == "CUT":
            d.update(action="KEEP", reason=d["visual"] or d["reason"], silence="meaningful", protected=True,
                     review=False)
            d["proposed"].update(action="KEEP", reason=d["reason"])


def apply_story(doc, story):
    """A finished story pass can hold a stretch that later events depend on. An unfinished pass changes nothing."""
    story = story or {}
    doc["story_status"] = story.get("status") or "incomplete"
    doc["story_summary"] = story.get("summary") or ""
    if story.get("status") != "complete":
        return
    for beat in story.get("beats") or []:
        for d in doc["decisions"]:
            if d["action"] not in model.TIMELINE or d["end"] <= beat["start"] or d["start"] >= beat["end"]:
                continue
            d["beat"] = beat.get("label") or d.get("beat") or ""
            if beat.get("keep") and d["action"] == "CUT":
                d.update(action="KEEP", reason=beat.get("why") or d["reason"], protected=True,
                         silence="meaningful", review=beat.get("confidence") is None)
                d["proposed"].update(action="KEEP", reason=d["reason"])
                if beat.get("confidence") is not None:
                    d["confidence"] = beat["confidence"]
                    d["origin"] = "vision:story"
                    d["analysis"] = "complete"


def chapters(events, plan_):
    """YouTube chapters for kills, deaths and clutches that stay, at least a minute apart."""
    first = next((d["start"] for d in plan_.timeline() if model.in_video(d)), 0.0)
    out = [[first, "Start"]]
    for e in sorted(events, key=lambda e: e["start"]):
        title = {"kill": e.get("data", {}).get("label") or "Kill", "death": "Death",
                 "clutch": "Clutch"}.get(e["kind"])
        if title and plan_.kept_at(e["start"]) and e["start"] - out[-1][0] > 60:
            out.append([float(e["start"]) - 10, title])
    return out
