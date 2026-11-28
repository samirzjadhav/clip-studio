"""The long video: what stays, what is jump-cut away, where it zooms, and its chapters."""
import numpy as np

from clipstudio import longform


def test_talking_stays_silence_is_jump_cut_and_a_kill_keeps_its_fight():
    spoken = [(10, 20), (21, 30), (200, 215)]            # a pause of 1 s stays; 30-200 is dead air
    events = [{"t": 120.0, "kind": "kill", "label": "Boss down"}]
    made = longform.plan(400, "souls", spoken, events=events)
    parts = made["parts"]
    assert any(a <= 10 and b >= 30 for a, b in parts)                 # one stretch, the short pause kept
    assert any(a <= 110 and b >= 124 for a, b in parts)               # the fight before the kill, and after it
    assert not any(a < 100 and b > 40 for a, b in parts)              # the walk between is gone
    assert (120.0, "game") in made["zooms"] and made["glitches"] == []
    assert [title for _, title in made["chapters"]] == ["Start", "Boss down"]


def test_a_target_length_drops_the_weakest_talk_first_but_never_a_kill():
    spoken = [(i * 100, i * 100 + 60) for i in range(20)]           # 20 minutes of talk in 20 stretches
    events = [{"t": 1930.0, "kind": "death"}]
    made = longform.plan(2100, "story", spoken, events=events, target=10)
    kept = sum(b - a for a, b in made["parts"])
    assert kept <= 10 * 60 + 60
    assert any(a <= 1930 <= b for a, b in made["parts"])


def test_zooms_follow_the_genres_pace_and_gunfire_counts_only_in_a_shooter():
    lanes = {"laugh": np.zeros(1300), "gun": np.zeros(1300)}
    lanes["laugh"][50] = .6
    lanes["gun"][1200:1205] = .8
    loud = np.full(1300, -30.0)
    for s in range(100, 1100, 40):
        loud[s] = -10.0                                         # 25 sudden loud moments
    talk = [(0, 1100)]
    horror = longform.plan(1300, "horror", talk, lanes, loud)
    racing = longform.plan(1300, "racing", talk, lanes, loud)
    assert len(horror["zooms"]) > len(racing["zooms"]) >= 1
    assert all(kind == "game" for _, kind in horror["zooms"])            # never the webcam
    assert (50.0, "game") in racing["zooms"]                              # your laugh comes first
    shooter = longform.plan(1300, "shooter", [], lanes)
    story = longform.plan(1300, "story", [], lanes)
    assert any(a <= 1202 <= b for a, b in shooter["parts"]) and not any(a <= 1202 <= b for a, b in story["parts"])
    assert longform.pace("story", "fast")[0] < longform.pace("story")[0] < longform.pace("story", "light")[0]


def test_the_game_zooms_but_the_webcam_stays_and_a_death_gets_static(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(longform.subprocess, "run", lambda cmd, **k: calls.append(cmd) or
                        type("R", (), {"returncode": 0, "stderr": ""})())
    longform.render_group("v.mp4", [(100, 130)], [(110.0, "game")], str(tmp_path / "o.mp4"), (1920, 1080), 60,
                          (.9, .1), False, ("libx264", []), cam=(.8, 0.0, .2, .25), glitches=[120.0])
    graph = calls[0][calls[0].index("-filter_complex") + 1]
    assert "crop=384:270:1536:0[camclean]" in graph                       # a clean copy of the webcam
    assert "[camclean]overlay=1536:0:enable='between(t,9.700,11.200)'" in graph
    assert "noise=alls=100" in graph and "between(t,20.000,20.350)" in graph


def test_chapters_start_at_zero_and_need_three():
    parts = [(100, 200), (300, 500), (900, 1000)]
    text = longform.chapters_text([(100, "Start"), (320, "Death"), (950, "Boss down")], parts)
    assert text.splitlines() == ["0:00 Start", "2:00 Death", "5:50 Boss down"]
    assert longform.chapters_text([(100, "Start")], parts) == ""


def test_the_zoom_graph_snaps_in_around_the_webcam():
    text, pad = longform.punch_graph("[vs]", 1920, 1080, [(5.0, 6.4)], 1.35, (.9, .1), "zc")
    assert "crop=1422:800:498:0" in text and "between(t,5.000,6.400)" in text and pad == "[zc3]"


def test_every_second_is_kept_or_cut_and_says_why():
    spoken = [(10, 20), (200, 215)]
    events = [{"t": 120.0, "kind": "kill", "label": "Boss down"}]
    lanes = {"laugh": np.zeros(400)}
    lanes["laugh"][205] = .6
    made = longform.plan(400, "souls", spoken, lanes, events=events)
    segs = made["segments"]
    assert segs[0]["a"] == 0 and segs[-1]["b"] == 400
    assert all(abs(a["b"] - b["a"]) < 1e-6 for a, b in zip(segs, segs[1:]))           # no holes, no overlaps
    assert [(s["a"], s["b"]) for s in segs if s["keep"]] == [tuple(p) for p in made["parts"]]
    boss = next(s for s in segs if s["keep"] and s["a"] <= 120 <= s["b"])
    assert boss["why"].startswith("Boss down")
    assert next(s for s in segs if s["keep"] and s["a"] <= 205 <= s["b"])["why"] == "Talking + Laughing"
    assert all(s["why"].startswith("Dead air") for s in segs if not s["keep"])
    assert made["zoom_why"][made["zooms"].index((120.0, "game"))] == "Boss down"


def test_a_target_length_marks_what_it_trimmed():
    spoken = [(i * 100, i * 100 + 60) for i in range(20)]
    made = longform.plan(2100, "story", spoken, target=10)
    trimmed = [s for s in made["segments"] if s["why"].startswith("Trimmed for length")]
    assert trimmed and not any(s["keep"] for s in trimmed)


def test_the_section_changes_what_is_made():
    spoken = [(10, 20), (100, 130), (300, 320)]
    made = longform.plan(400, "story", spoken, events=[{"t": 115.0, "kind": "death"}])
    edit = longform.editable(made, 400, "story", "genre", 0)
    assert longform.from_edit(edit)["parts"] == made["parts"]
    dead = next(i for i, s in enumerate(edit["segments"]) if not s["keep"] and s["a"] > 20)
    edit["segments"][dead]["keep"] = True                       # keep a cut part: its neighbours join it
    joined = longform.from_edit(edit)["parts"]
    assert len(joined) == len(made["parts"]) - 1
    edit["segments"][dead]["keep"] = False
    second = longform.split(edit, 110.0)
    edit["segments"][second]["keep"] = False                    # keep only the first half of a part
    assert any(abs(b - 110.0) < 1e-6 for a, b in longform.from_edit(edit)["parts"])
    assert longform.split(edit, 110.1) == -1                    # too close to the edge
    edit["zooms"][0]["on"] = False
    longform.add_zoom(edit, 12.0)
    rendered = longform.from_edit(edit)
    assert rendered["zooms"] == [(12.0, "game")]
    summary = longform.edit_summary(edit)
    assert summary["changed"] == 1 and summary["zooms"] == 1


def test_the_plan_is_saved_and_a_broken_file_is_ignored(tmp_path):
    made = longform.plan(100, "story", [(10, 30)])
    path = str(tmp_path / "plan.json")
    longform.save_edit(path, longform.editable(made, 100))
    assert longform.load_edit(path)["segments"][1]["keep"]
    open(path, "w").write("{broken")
    assert longform.load_edit(path) is None


def test_the_long_video_job_uses_the_edited_plan(tmp_path, monkeypatch):
    import json
    from clipstudio import worker
    from clipstudio.db import Library
    library = Library(str(tmp_path / "lib.db"))
    sid = library.add_session("Boss stream", str(tmp_path / "v.mp4"))
    made = longform.plan(300, "souls", [(10, 40), (200, 230)])
    edit = longform.editable(made, 300, "souls")
    edit["segments"][1]["keep"] = False                         # the first talk cut by hand
    longform.save_edit(worker.longform_plan_file(sid), edit)
    with open(worker.longform_request(sid), "w") as f:
        json.dump({"from_plan": True}, f)
    monkeypatch.setattr("clipstudio.media.probe", lambda path: {"duration": 300, "width": 1920, "height": 1080,
                                                                 "fps": 60})
    seen = {}
    monkeypatch.setattr(longform, "render", lambda source, plan, out, *a, **k: seen.update(plan=plan))
    monkeypatch.setattr(longform, "speech", lambda *a, **k: (_ for _ in ()).throw(AssertionError("re-planned")))
    lines = []
    monkeypatch.setattr(worker, "say", lambda **m: lines.append(m))
    assert worker.do_longform(library, sid) == 0, lines
    assert seen["plan"]["parts"] == [made["parts"][1]]
    library.close()
