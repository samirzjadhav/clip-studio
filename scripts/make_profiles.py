"""Writes the built-in profile files. Numbers come from longform.GENRE_STYLE (pause kept, zooms a minute) and
tighten/longform lead-ups; each file says so in "evidence"."""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from clipstudio import longform  # noqa: E402

OUT = os.path.join(ROOT, "clipstudio", "editor", "profiles")
os.makedirs(OUT, exist_ok=True)
ZOOM_NOTE = ("Zooms a minute are a starting value: the v2 counts they came from were upper bounds, and the v3 zoom "
             "detector failed its check by eye (docs/research/v3-results.md). Lead-up and reaction windows and the "
             "lists of highlights, protected and compressed moments are starting rules, not measurements; stage 4 "
             "tunes them against golden plans from the user's own streams.")
# What each category does with quiet play (game sound, no talk, no events): cut it, speed it up, or make a montage;
# whether silences before a scare are protected; whether talk is never cut inside a line. Starting rules.
BEHAVIOUR = {"battle-royale": {"quiet_play": "compress"}, "open-world-crime": {"quiet_play": "compress"},
             "racing": {"quiet_play": "compress"}, "survival-crafting": {"quiet_play": "montage"},
             "simulator": {"quiet_play": "montage"}, "horror": {"suspense": True, "whole_dialogue": True},
             "story": {"whole_dialogue": True}, "souls-like": {"whole_dialogue": True}}
PHRASES = ["aaj hum", "aaj", "is video mein", "today we", "today i", "goal hai", "let's try", "chalo"]


def profile(category, name, kind, highlights, protect, compress, montage, lead_up, reaction, extra_effects=None,
            evidence="", games=None, phrases=None):
    pause, zooms = longform.GENRE_STYLE.get(kind, longform.GENRE_STYLE[""])
    effects = {"zoom": {"per_minute": zooms, "min_gap_s": longform.ZOOM_SPACING}}
    effects.update(extra_effects or {})
    p = {"category": category, "name": name,
         "evidence": ("Longest pause kept and zooms a minute from longform.GENRE_STYLE['%s'] (the measured pace of "
                      "the first ten reference videos). " % kind) + ZOOM_NOTE + (" " + evidence if evidence else ""),
         "max_pause_s": pause, "lead_up_s": lead_up, "reaction_s": reaction, "highlights": highlights,
         "protect": protect, "compress": compress, "montage": montage, "effects": effects,
         "objective_phrases": phrases or PHRASES}
    p.update(BEHAVIOUR.get(category, {}))
    p.setdefault("quiet_play", "cut")
    p.setdefault("suspense", False)
    p.setdefault("whole_dialogue", False)
    if games:
        p["games"] = games
    with open(os.path.join(OUT, category + ".json"), "w", encoding="utf-8") as f:
        json.dump(p, f, indent=1, ensure_ascii=False)
        f.write("\n")


profile("battle-royale", "Battle royale", "royale",
        ["kill", "knock", "clutch", "squad call-out", "win", "death"],
        ["approach before an encounter", "squad call-outs", "final circle"],
        ["looting", "travelling", "waiting in the lobby", "parachuting"], [], 20, 6)
profile("competitive-shooter", "Competitive shooter", "shooter",
        ["kill", "multi-kill", "clutch", "ace", "assist", "round win"],
        ["the fight before a kill", "round-deciding moments"], ["buy phase", "waiting between rounds"], [], 10, 5)
profile("survival-crafting", "Survival and crafting", "sandbox",
        ["discovery", "death", "funny failure", "challenge result", "boss"],
        ["the first look at a discovery", "a build's reveal"], ["walking", "inventory sorting"],
        ["mining", "building", "farming", "crafting"], 8, 6)
profile("horror", "Horror", "horror",
        ["jumpscare", "scream", "chase", "death", "funny reaction"],
        ["suspense silence", "footsteps", "build-up before a scare", "the scream and the reaction after it"],
        ["menus", "loading", "backtracking"], [], 15, 8,
        evidence="Suspense silence is protected from dead-air cuts whatever the pause rule says (game-profiles spec).")
profile("open-world-crime", "Open-world crime", "story",
        ["funny incident", "crash", "police chase", "mission moment", "death", "explosion"],
        ["mission dialogue", "the set-up of a funny incident"], ["driving with nothing happening", "menus", "loading"],
        [], 10, 6, games=["gta", "gta 5", "gta v", "gta 6", "gta vi", "grand theft auto"])
profile("story", "Story", "story",
        ["boss win", "death", "emotional moment", "plot reveal", "funny moment"],
        ["dialogue", "cutscenes", "plot continuity"], ["menus", "loading", "backtracking"], [], 10, 6)
profile("souls-like", "Souls-like", "souls",
        ["boss win", "death", "boss attempt", "funny moment"],
        ["the fight before a death or a win", "boss intro cutscenes"], ["menus", "loading", "running back to the boss"],
        ["repeated boss attempts"], 10, 6,
        extra_effects={"transition": {"per_minute": 1.0, "min_gap_s": 30}},
        evidence="Death transitions: an inserted colour-bars transition after a death was confirmed by eye in Xyaa's "
                 "Elden Ring video (LTWFo3zJtkA, 174.5 s).")
profile("multiplayer-party", "Multiplayer party", "sandbox",
        ["funny conversation", "teammate reaction", "argument", "round result", "unexpected interaction"],
        ["a joke's set-up with its punchline", "teammate reactions"], ["lobby waiting", "menus", "loading"], [], 8, 8,
        evidence="Switching the webcam between players was confirmed by eye in Live Insaan's Mimic party video "
                 "(IGa1yav2LJc).", games=["roblox", "among us", "fall guys", "mimic", "peak"])
profile("racing", "Racing", "racing",
        ["crash", "overtake", "win", "photo finish"], ["the last lap"], ["menus", "loading", "cruising"], [], 8, 5)
profile("sports", "Sports", "sports",
        ["goal", "save", "win", "big play"], ["the build-up to a goal"], ["menus", "replays", "half-time"], [], 10, 6)
profile("simulator", "Simulator", "sim",
        ["upgrade", "milestone", "funny failure", "big purchase"], ["the reveal of an upgrade"],
        ["repeated chores", "menus"], ["repeated work"], 6, 5)
profile("moba", "MOBA", "moba",
        ["kill", "team fight", "objective", "win"], ["the team fight before a kill"], ["laning with nothing happening"],
        [], 15, 6)
profile("fighting", "Fighting", "fighting",
        ["K.O.", "comeback", "combo", "win"], ["the final round"], ["menus", "character select"], [], 8, 5)
profile("non-game", "Non-game stream", "stream",
        ["laugh", "story told", "strong reaction", "chat moment"], ["a story's set-up with its ending"],
        ["silence", "waiting"], [], 5, 5)
profile("general", "General", "",
        ["kill", "death", "laugh", "strong reaction", "win"], ["dialogue", "the build-up before a highlight"],
        ["menus", "loading"], [], 10, 6)
print(sorted(os.listdir(OUT)))
