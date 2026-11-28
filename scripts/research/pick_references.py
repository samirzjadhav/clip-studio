"""Chooses reference videos for the creator editing research, from metadata only (nothing is downloaded).

Reads channels.json (written by list_channels.py) and writes reference-queue.json: per creator, up to three long
gameplay uploads, most viewed first. A title naming a game is kept; a title that reads like a vlog (cars, room tours,
reaction shows, crate openings) is left out. The choice is by title, so it is checked again when the video is watched.
usage: pick_references.py <channels.json> <reference-queue.json>
"""
import json
import re
import sys

MIN_S, MAX_S = 600, 5400        # 10-90 minutes: longer uploads are usually unedited stream VODs
GAME = re.compile(r"gta|minecraft|bgmi|pubg|roblox|granny|free fire|gameplay|horror|valorant|arma|elden|hitman|"
                  r"mimic|matilda|happy wheels|skyblock|hytale|holdfast|tomodachi|call of duty|fredbear|delta force|"
                  r"bhangarh|moon sweepers|smashing|rv there yet|manhunt|death swap|speedrun", re.I)
VLOG = re.compile(r"\b(tour|reacts?|bigg boss|motorbike|bmw|crate opening|unboxing|vlog|roast(ed)?|memes|theories|"
                  r"secrets|guessing|visits|trophy|team soul|gaming room|ps5|dream car|supercar|luxury|car|"
                  r"purchased|room)\b", re.I)
# Measured before this list existed (style.py runs of 2026-11-23); counted toward each creator's three.
MEASURED = {"4KiJJLR2Cto": "BeastBoyShub", "JRdaPbXxwCw": "BeastBoyShub", "6y23cQpanKA": "Techno Gamerz",
            "RHxyCfnHYPg": "Techno Gamerz", "MvbjA4vmcLk": "Live Insaan", "LTWFo3zJtkA": "Xyaa",
            "l-olx6G_b0s": "GamerFleet", "0CcSwtGqajY": "PyarSM"}


# Never gameplay, even with a game's name in the title ("I FINALLY BOUGHT A PS5 FOR GTA 6").
NOT_PLAY = re.compile(r"\b(ps5|gym|documentary|travel(l?ed)?|cosplay|captured|questions|movie|opening|iqoo|"
                      r"theories|secrets|caught cheating)\b", re.I)


def gameplay(title):
    if NOT_PLAY.search(title):
        return False
    return bool(GAME.search(title)) or not VLOG.search(title)


def pick(videos, have, want=3):
    long = [v for v in videos if MIN_S <= (v.get("duration") or 0) <= MAX_S and v["id"] not in MEASURED]
    keep = [v for v in long if gameplay(v.get("title") or "")]
    keep.sort(key=lambda v: -(v.get("view_count") or 0))
    return keep[:max(want - have, 0)], len(long) - len(keep)


def main(src, out):
    channels = json.load(open(src, encoding="utf-8"))
    queue = {}
    for name, entry in channels.items():
        have = sum(1 for who in MEASURED.values() if who == name)
        chosen, skipped = pick(entry.get("videos") or [], have)
        queue[name] = {"handle": entry.get("handle"), "region": entry.get("region"), "measured_before": have,
                       "vlogs_skipped": skipped, "videos": chosen, "error": entry.get("error", "")}
    json.dump(queue, open(out, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    return queue


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
