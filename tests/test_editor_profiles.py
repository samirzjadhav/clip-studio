"""Game identification by evidence order, category profiles as data files, and the original recording untouched."""
import hashlib
import json
import os
import subprocess

import numpy as np

from clipstudio.editor import gameid, profiles


def test_every_built_in_profile_loads_and_covers_each_category():
    found, errors = profiles.load_all([profiles.BUILT_IN])
    assert errors == []
    assert set(found) == {"battle-royale", "competitive-shooter", "survival-crafting", "horror", "open-world-crime",
                          "story", "souls-like", "multiplayer-party", "racing", "sports", "simulator", "moba",
                          "fighting", "non-game", "general"}
    assert "suspense silence" in found["horror"]["protect"]
    assert "looting" in found["battle-royale"]["compress"] and "mining" in found["survival-crafting"]["montage"]
    assert all("starting" in p["evidence"] for p in found.values())        # each says what is not measured


def test_a_broken_profile_is_named_and_the_rest_still_load(tmp_path):
    good = json.load(open(os.path.join(profiles.BUILT_IN, "horror.json"), encoding="utf-8"))
    mine = dict(good, category="hollow", name="Hollow Knight", games=["hollow knight"])
    json.dump(mine, open(tmp_path / "hollow.json", "w"))
    json.dump(dict(good, category="broken", max_pause_s="long"), open(tmp_path / "broken.json", "w"))
    (tmp_path / "junk.json").write_text("{not json")
    found, errors = profiles.load_all([profiles.BUILT_IN, str(tmp_path)])
    assert "hollow" in found and "broken" not in found and "horror" in found
    assert ("broken.json", "max_pause_s", "should be a number") in errors
    assert any(name == "junk.json" and field == "(file)" for name, field, _ in errors)


def test_evidence_order_set_game_then_title_then_user_profile_then_screen(tmp_path):
    found, _ = profiles.load_all([profiles.BUILT_IN])
    set_game = gameid.identify({"game": "Minecraft", "name": "GTA 6 is here"}, found)
    assert set_game["category"] == "survival-crafting" and set_game["confidence"] > .9
    by_title = gameid.identify({"game": "", "name": "I waited For this WHOLE YEAR | PHANTOM BLADE (Pt-1)"}, found)
    assert (by_title["game"], by_title["category"], by_title["ask"]) == ("phantomblade", "souls-like", False)
    assert gameid.identify({"game": "", "name": "BGMI rush gameplay"}, found)["category"] == "battle-royale"
    assert gameid.identify({"game": "", "name": "VALORANT ranked"}, found)["category"] == "competitive-shooter"
    assert gameid.identify({"game": "", "name": "GTA 6 chaos"}, found)["category"] == "open-world-crime"
    assert gameid.identify({"game": "", "name": "Mimic party with friends"}, found)["category"] == "multiplayer-party"
    mine = dict(found["horror"], category="metroidvania", name="Metroidvania", games=["hollow knight"],
                file="mine.json")
    user = gameid.identify({"game": "", "name": "Hollow Knight first time"}, {**found, "metroidvania": mine})
    assert user["category"] == "metroidvania" and "mine.json" in user["evidence"]
    nothing = gameid.identify({"game": "", "name": "chill stream"}, found)
    assert nothing["category"] == "general" and nothing["ask"]


def test_the_screen_hints_a_souls_like_but_asks_to_be_sure():
    times = np.arange(0, 120, .5)
    top = np.zeros(times.size)
    top[20:80] = .4                                           # a boss bar for 30 s
    dark = np.full(times.size, 100.0)
    red = np.zeros(times.size)
    dark[90:96], red[90:96] = 5, .2                           # a death screen
    screens = {"times": times, "top": top, "dark": dark, "red": red}
    found = gameid.identify({"game": "", "name": "first time playing"}, {}, screens)
    assert found["category"] == "souls-like" and found["ask"] and "boss health bars" in found["evidence"]


def digest(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest(), os.path.getsize(path), os.path.getmtime(path)


def test_planning_editing_and_making_never_touch_the_recording(tmp_path, monkeypatch):
    from clipstudio import longform, worker
    from clipstudio.db import Library
    from clipstudio.paths import tool
    source = str(tmp_path / "stream.mp4")
    subprocess.run([tool("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=8",
                    "-f", "lavfi", "-i", "sine=f=300:d=8", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
                    "-shortest", source], check=True)
    before = digest(source)
    library = Library(str(tmp_path / "lib.db"))
    sid = library.add_session("Phantom Blade test", source)
    made = longform.plan(8, "souls", [(1, 3), (5, 7)])
    longform.save_edit(worker.longform_plan_file(sid), longform.editable(made, 8, "souls"))
    plan = worker.long_decisions(sid)                         # converted, then edited and undone
    plan.toggle(plan.timeline()[0]["id"])
    plan.split(2.0)
    plan.add("ZOOM", 5.5, 7.0, "Added by you", params={"on": "game", "zoom": 1.2})
    plan.undo()
    monkeypatch.setattr(worker, "say", lambda **m: None)
    with open(worker.longform_request(sid), "w") as f:
        json.dump({"from_plan": True}, f)
    from clipstudio.settings import Settings
    Settings().set("exports_folder", str(tmp_path / "out"))
    assert worker.do_longform(library, sid) == 0
    assert os.listdir(tmp_path / "out")                       # the video was made
    assert digest(source) == before                           # the recording is exactly as it was
    library.close()
