"""Task 2.6, second part: the editor needs the category more than the exact game, so the same frames are scored
for category two ways: (a) the category of the game the model picked, (b) the model asked for the category directly.
usage: eval_gameid_categories.py <frames folder>
"""
import glob
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import eval_gameid_clip as ev  # noqa: E402
from clipstudio import games  # noqa: E402
from clipstudio.editor import gameid  # noqa: E402

TRUE = {"Phantom Blade Zero": "souls-like", "GTA VI": "open-world-crime", "GTA V": "open-world-crime",
        "Minecraft": "survival-crafting", "BGMI": "battle-royale", "Free Fire": "battle-royale",
        "Delta Force": "competitive-shooter", "Arma 3": "competitive-shooter", "Granny": "horror",
        "Roblox": "multiplayer-party"}
EXTRA_CATEGORY = {"Granny": "horror", "Delta Force": "competitive-shooter", "Arma 3": "competitive-shooter",
                  "Holdfast: Nations at War": "competitive-shooter", "Moon Sweepers": "simulator",
                  "Hytale": "survival-crafting", "Happy Wheels": "general", "Smashing Bottles": "simulator",
                  "Gas Station Simulator": "simulator", "Infinite Shift": "horror",
                  "Those Nights at Fredbear's": "horror"}
PROMPTS = {"battle-royale": "a battle royale shooter game like PUBG or Free Fire",
           "competitive-shooter": "a first-person military shooter game",
           "survival-crafting": "a blocky survival crafting game like Minecraft",
           "horror": "a dark horror game",
           "open-world-crime": "an open-world crime game like GTA with cars and city streets",
           "story": "a cinematic story-driven action adventure game",
           "souls-like": "a dark fantasy souls-like action game with sword fights and bosses",
           "multiplayer-party": "a colourful cartoon party game like Roblox",
           "racing": "a car racing game", "sports": "a football or cricket sports game",
           "simulator": "a simulator game", "moba": "a top-down MOBA game", "fighting": "a fighting game"}


def category_of_name(name):
    if name in EXTRA_CATEGORY:
        return EXTRA_CATEGORY[name]
    key = next((k for k, g in games.GAMES.items() if g["name"] == name), "")
    return gameid.category_of(key) if key else "general"


def main(frames):
    labels = json.load(open(ev.LABELS, encoding="utf-8"))
    clip = ev.Clip()
    names = ev.candidates()
    named = np.stack([clip.texts([t.format(n) for t in ev.TEMPLATES]).mean(axis=0) for n in names])
    named /= np.linalg.norm(named, axis=1, keepdims=True)
    cats = list(PROMPTS)
    direct = np.stack([clip.texts(["a screenshot of " + PROMPTS[c], "gameplay of " + PROMPTS[c]]).mean(axis=0)
                       for c in cats])
    direct /= np.linalg.norm(direct, axis=1, keepdims=True)
    via, straight, n = {}, {}, {}
    for game in ev.TEST:
        rejected = set(labels["rejected"].get(game, []))
        paths = sorted(glob.glob(os.path.join(frames, ev.safe(game), "*.jpg")))
        kept = [p for p in paths if int(os.path.basename(p)[:2]) not in rejected][:ev.PER_GAME]
        for p in kept:
            emb = clip.image(p)
            via[game] = via.get(game, 0) + (category_of_name(names[int(np.argmax(named @ emb))]) == TRUE[game])
            straight[game] = straight.get(game, 0) + (cats[int(np.argmax(direct @ emb))] == TRUE[game])
        n[game] = len(kept)
    total = sum(n.values())
    return {"category_of_picked_game": {g: [via[g], n[g]] for g in n},
            "category_of_picked_game_accuracy": round(sum(via.values()) / total, 3),
            "category_asked_directly": {g: [straight[g], n[g]] for g in n},
            "category_asked_directly_accuracy": round(sum(straight.values()) / total, 3), "frames": total}


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1]), indent=1))
