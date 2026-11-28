"""Game category profiles: the editing rules for each kind of game, as data files.

Built-in profiles are in editor/profiles/*.json. A user can add or replace one by putting a file in
<app data>/editor/profiles/. A profile names the games it covers in "games" (names or aliases, matched in the stream
title), so a new game needs no code. A file with a wrong field is skipped with its file and field named; the others
still load.
"""
import glob
import json
import os

from ..paths import data_dir

BUILT_IN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "profiles")
NUMBER = (int, float)
FIELDS = {"category": str, "name": str, "evidence": str, "max_pause_s": NUMBER, "lead_up_s": NUMBER,
          "reaction_s": NUMBER, "highlights": list, "protect": list, "compress": list, "montage": list,
          "effects": dict, "objective_phrases": list}
OPTIONAL = {"games": list, "quiet_play": str, "suspense": bool, "whole_dialogue": bool}
QUIET_PLAY = ("cut", "compress", "montage")
DEFAULTS = {"quiet_play": "cut", "suspense": False, "whole_dialogue": False}


def user_folder():
    return os.path.join(data_dir(), "editor", "profiles")


def check(profile):
    """[(field, message)] for every problem in one profile; empty when it is fine."""
    problems = []
    if not isinstance(profile, dict):
        return [("(file)", "is not a JSON object")]
    for field, kind in FIELDS.items():
        if field not in profile:
            problems.append((field, "is missing"))
        elif isinstance(profile[field], bool) or not isinstance(profile[field], kind):
            problems.append((field, "should be %s" % ("a number" if kind is NUMBER else kind.__name__)))
    for field, kind in OPTIONAL.items():
        if field in profile and not isinstance(profile[field], kind):
            problems.append((field, "should be %s" % kind.__name__))
    if isinstance(profile.get("quiet_play"), str) and profile["quiet_play"] not in QUIET_PLAY:
        problems.append(("quiet_play", "should be one of " + ", ".join(QUIET_PLAY)))
    for field in ("highlights", "protect", "compress", "montage", "objective_phrases", "games"):
        if isinstance(profile.get(field), list) and not all(isinstance(x, str) for x in profile[field]):
            problems.append((field, "should be a list of words"))
    if isinstance(profile.get("effects"), dict):
        for name, budget in profile["effects"].items():
            if not isinstance(budget, dict) or not all(isinstance(budget.get(k), NUMBER) and
                                                       not isinstance(budget.get(k), bool)
                                                       for k in ("per_minute", "min_gap_s")):
                problems.append(("effects." + str(name), "needs per_minute and min_gap_s as numbers"))
    for field in ("max_pause_s", "lead_up_s", "reaction_s"):
        if isinstance(profile.get(field), NUMBER) and not isinstance(profile.get(field), bool) and profile[field] < 0:
            problems.append((field, "cannot be negative"))
    return problems


def load_all(folders=None):
    """({category: profile}, [(file name, field, message)]). Later folders replace earlier ones' categories."""
    folders = folders if folders is not None else [BUILT_IN, user_folder()]
    found, errors = {}, []
    for folder in folders:
        for path in sorted(glob.glob(os.path.join(folder, "*.json"))):
            name = os.path.basename(path)
            try:
                with open(path, encoding="utf-8") as f:
                    profile = json.load(f)
            except (OSError, ValueError) as e:
                errors.append((name, "(file)", "could not be read: %s" % str(e)[:120]))
                continue
            problems = check(profile)
            if problems:
                errors += [(name, field, message) for field, message in problems]
                continue
            profile["file"] = name
            for field, value in DEFAULTS.items():
                profile.setdefault(field, value)
            found[profile["category"]] = profile
    return found, errors


def get(category, profiles=None):
    profiles = profiles if profiles is not None else load_all()[0]
    return profiles.get(category) or profiles.get("general")
