"""Golden plans: excerpts of your own streams with the seconds you would keep, to score the planners against.

A golden file (docs/ai-editor/golden/<name>.json) is
    {"sid": 1, "start": 600, "end": 900, "keep": [[612, 655], [700, 742.5]], "note": "the first boss fight"}
where keep lists what you would keep between start and end. A planner's agreement is measured on kept time inside
start..end: precision (of what it kept, the share you kept too), recall (of what you kept, the share it kept) and
F1. The context-aware planner becomes the default only if its F1 is at least the classic planner's on every golden
excerpt (task 4.3).
"""
import glob
import json
import os
import re

import numpy as np

from ..paths import data_dir

STEP = .1
REPO = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "docs", "ai-editor",
                    "golden")


def user_folder():
    """Where excerpts marked in the app are saved."""
    return os.path.join(data_dir(), "editor", "golden")


def folders():
    return [REPO, user_folder()]


def save(excerpt):
    """Writes an excerpt {"name", "sid", "start", "end", "keep"} and returns its path."""
    name = re.sub(r"[^A-Za-z0-9_-]+", "-", excerpt["name"]).strip("-") or "excerpt"
    os.makedirs(user_folder(), exist_ok=True)
    path = os.path.join(user_folder(), name + ".json")
    keep = sorted([round(a, 2), round(b, 2)] for a, b in excerpt["keep"] if b > a)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"sid": excerpt["sid"], "start": round(excerpt["start"], 2), "end": round(excerpt["end"], 2),
                   "keep": keep, "note": excerpt.get("note", "")}, f, indent=1)
    return path


def mask(ranges, start, end):
    n = int(round((end - start) / STEP))
    m = np.zeros(n, bool)
    for r in ranges:
        a, b = max(r[0], start), min(r[1], end)
        if b > a:
            m[int((a - start) / STEP):int(np.ceil((b - start) / STEP))] = True
    return m


def agreement(parts, keep, start, end):
    """{"precision", "recall", "f1", "planned_s", "golden_s"} of the plan's kept parts against the golden keep."""
    plan, gold = mask(parts, start, end), mask(keep, start, end)
    both = float((plan & gold).sum())
    precision = both / plan.sum() if plan.sum() else (1.0 if not gold.sum() else 0.0)
    recall = both / gold.sum() if gold.sum() else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"precision": round(precision, 3), "recall": round(recall, 3), "f1": round(f1, 3),
            "planned_s": round(plan.sum() * STEP, 1), "golden_s": round(gold.sum() * STEP, 1)}


def load(folder=None):
    """Every golden excerpt in the folder, or in the repository and the app's own folder."""
    out = []
    for where in ([folder] if folder else folders()):
        for path in sorted(glob.glob(os.path.join(where, "*.json"))):
            try:
                with open(path, encoding="utf-8") as f:
                    g = json.load(f)
            except (OSError, ValueError):
                continue
            g["name"] = os.path.splitext(os.path.basename(path))[0]
            out.append(g)
    return out


def verdict(scores):
    """{name: {"classic": {...}, "context": {...}}} -> whether the context planner may become the default."""
    if not scores:
        return False, "no golden excerpts yet"
    worse = [n for n, s in scores.items() if s["context"]["f1"] < s["classic"]["f1"]]
    if worse:
        return False, "the context-aware planner agrees less with you on: " + ", ".join(worse)
    return True, "the context-aware planner agrees with you at least as well on every golden excerpt"
