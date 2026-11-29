"""Context-aware scoring and the keep / remove / shorten / compress / montage decisions, judged by what is heard
and what is seen. Silence alone never removes anything; loudness alone never makes a highlight."""
import numpy as np
import pytest

from clipstudio import longform
from clipstudio.editor import decide, model, profiles, scoring, signals

PROFILES = profiles.load_all([profiles.BUILT_IN])[0]


def ev(kind, start, end=None, confidence=.9, n=[0], **data):
    n[0] += 1
    return dict(signals.event(kind, start, end if end is not None else start + 1, confidence, "test", **data),
                id="e%d" % n[0])


def picture(duration, motion=12.0, newness=10.0, **spans):
    """Per-second picture lanes and the picture events for them: calm play by default, with idle, action and
    new views wherever spans say ({"idle": [(a, b)], "action": [...], "new_views": [...]})."""
    m, v = np.full(int(duration), motion), np.full(int(duration), newness)
    events = []
    for name, kind, (mo, ne) in (("idle", "idle", (1.0, 2.0)), ("action", "action", (40.0, 20.0)),
                                 ("new_views", "new views", (15.0, 30.0))):
        for a, b in spans.get(name, ()):
            m[a:b], v[a:b] = mo, ne
            events.append(ev(kind, a, b, .7 if kind != "new views" else .6))
    return events, {"motion": list(m), "newness": list(v)}


def at(doc, t):
    return next(d for d in doc["decisions"] if d["action"] in model.TIMELINE and d["start"] <= t < d["end"])


# ---- scoring
def test_a_loud_noise_alone_is_never_a_highlight_but_with_a_laugh_it_is():
    general = PROFILES["general"]
    assert scoring.highlights([ev("loud jump", 100, confidence=.3)], general) == []
    both = scoring.highlights([ev("loud jump", 100, confidence=.3), ev("laugh", 100.5, 102, .8),
                               ev("speech", 99, 104)], general)
    assert len(both) == 1 and "Laugh" in both[0]["reason"]


def test_a_kill_is_enough_on_its_own_and_keeps_its_build_up():
    shooter = PROFILES["competitive-shooter"]
    found = scoring.highlights([ev("kill", 300, label="Ace")], shooter)
    assert found[0]["start"] == 300 - shooter["lead_up_s"] and found[0]["reason"].startswith("Ace")
    doc = decide.plan([ev("kill", 300, label="Ace")], 600, shooter)
    kept = at(doc, 300 - shooter["lead_up_s"] + 1)
    assert kept["action"] == "KEEP" and kept["start"] <= 300 - shooter["lead_up_s"] and kept["end"] >= 305
    assert any(d["action"] == "ZOOM" and d["start"] == 300 for d in doc["decisions"])


# ---- the scenarios: silence judged by what is seen
def test_silent_building_in_minecraft_becomes_a_montage_never_a_cut():
    pics, lanes = picture(450)                                   # calm, repetitive play the whole way
    doc = decide.plan([ev("speech", 0, 30), ev("speech", 400, 420)] + pics, 450, PROFILES["survival-crafting"],
                      lanes=lanes)
    mont = at(doc, 200)
    assert mont["action"] == "MONTAGE" and mont["silence"] == "repetitive" and 3 <= len(mont["params"]["pieces"]) <= 8
    assert not any(d["action"] == "CUT" for d in doc["decisions"] if d["action"] in model.TIMELINE)


def test_horror_suspense_is_kept_with_or_without_a_scream():
    horror = PROFILES["horror"]
    pics, lanes = picture(300)
    events = [ev("speech", 0, 20), ev("silence", 20, 70), ev("shout", 70, 72, .8), ev("speech", 72, 80),
              ev("silence", 110, 140), ev("footsteps", 125, 127, .4), ev("speech", 140, 145),
              ev("silence", 200, 208), ev("thump or bang", 208.5, 209.5, .5), ev("speech", 209, 215)] + pics
    doc = decide.plan(events, 300, horror, lanes=lanes)
    assert at(doc, 30)["action"] == "SHORTEN" and "Suspense" in at(doc, 30)["reason"]       # long: shortened
    assert at(doc, 120)["action"] in ("KEEP", "SHORTEN") and "creepy" in at(doc, 120)["reason"]   # no scream
    assert at(doc, 204)["action"] == "KEEP" and "Suspense" in at(doc, 204)["reason"]
    # the same silence with an idle picture, and nobody has looked at the scene: kept for review, not cut
    idle_pics, idle_lanes = picture(300, idle=[(20, 70)])
    shooter = decide.plan(events[:4] + idle_pics, 300, PROFILES["competitive-shooter"], lanes=idle_lanes)
    held = at(shooter, 40)
    assert held["action"] == "KEEP" and held["review"] and held["silence"] == "unsure"
    confirmed = decide.plan(events[:4] + idle_pics + [ev("watch", 20, 70, .8, status="complete", role="idle",
                                                        visual="The player is standing in an empty room",
                                                        measured=True)], 300, PROFILES["competitive-shooter"],
                            lanes=idle_lanes)
    assert at(confirmed, 40)["action"] == "CUT" and at(confirmed, 40)["silence"] == "dead"


def test_a_silent_pubg_encounter_keeps_the_approach_and_the_fight():
    pics, lanes = picture(300, new_views=[(100, 130)], action=[(130, 160)])
    doc = decide.plan([ev("speech", 0, 20), ev("kill", 158, label="Kill")] + pics, 300,
                      PROFILES["battle-royale"], lanes=lanes)
    assert at(doc, 115)["action"] == "KEEP" and at(doc, 115)["silence"] == "meaningful"      # sneaking up, silent
    assert at(doc, 140)["action"] == "KEEP"
    assert "new places" in at(doc, 115)["seen"]


def test_a_funny_or_surprising_silent_moment_is_kept():
    pics, lanes = picture(200, action=[(90, 96)])
    doc = decide.plan([ev("speech", 0, 20), ev("visual surprise", 92, 93, .4)] + pics, 200, PROFILES["general"],
                      lanes=lanes)
    kept = at(doc, 92)
    assert kept["action"] == "KEEP" and kept["silence"] == "meaningful" and "sudden change" in kept["seen"]


def test_a_silent_cutscene_with_new_shots_is_kept():
    pics, lanes = picture(200, new_views=[(50, 110)])
    doc = decide.plan([ev("speech", 0, 20)] + pics, 200, PROFILES["story"], lanes=lanes)
    assert at(doc, 80)["action"] == "KEEP" and at(doc, 80)["reason"].startswith("Silent exploring")


def test_a_loud_meaningless_moment_does_not_beat_a_quiet_important_one():
    pics, lanes = picture(400, idle=[(100, 140)], action=[(250, 270)])
    events = [ev("speech", 0, 20), ev("loud jump", 120, 121, .3), ev("explosion", 120, 121, .5)] + pics
    doc = decide.plan(events, 400, PROFILES["general"], lanes=lanes)
    assert scoring.highlights(events, PROFILES["general"]) == []         # loud, but nothing seen or said
    loud, quiet = at(doc, 120), at(doc, 260)
    assert loud["action"] == "KEEP" and loud["review"]                   # not removed until the scene is identified
    assert quiet["action"] == "KEEP" and quiet["moment"] > loud["moment"]


def test_genuinely_idle_footage_is_removed_and_says_why():
    pics, lanes = picture(200, idle=[(50, 120)])
    doc = decide.plan([ev("speech", 0, 20)] + pics, 200, PROFILES["general"], lanes=lanes)
    idle = at(doc, 80)
    assert idle["action"] == "KEEP" and idle["review"]
    assert "not identified" in idle["reason"] and idle["seen"].startswith("incomplete")
    assert idle["analysis"] == "incomplete" and idle["confidence"] is None
    named = decide.plan([ev("speech", 0, 20), ev("watch", 50, 120, .86, status="complete", role="idle",
                                                visual="Nothing is happening on screen", measured=True,
                                                gameplay_score=.05, visual_score=.05, story_score=0,
                                                entertainment_score=.05)] + pics,
                        200, PROFILES["general"], lanes=lanes)
    cut = at(named, 80)
    assert cut["action"] == "CUT" and cut["visual"] == "Nothing is happening on screen"
    assert cut["analysis"] == "complete" and cut["confidence"] == .86


def test_without_the_picture_silence_is_never_removed_only_marked_for_review():
    doc = decide.plan([ev("speech", 0, 20), ev("speech", 300, 320)], 400, PROFILES["competitive-shooter"])
    quiet = at(doc, 150)
    assert quiet["action"] == "KEEP" and quiet["review"] and quiet["silence"] == "unsure"
    assert "not been read" in quiet["reason"] and quiet["confidence"] is None
    assert model.summary(model.Plan(doc))["review"] >= 1


# ---- the profile rules and the cutting mechanics
def test_battle_royale_calm_looting_is_sped_up_and_long_travel_too():
    pics, lanes = picture(400, new_views=[(250, 340)])
    doc = decide.plan([ev("speech", 0, 30), ev("speech", 360, 380)] + pics, 400, PROFILES["battle-royale"],
                      lanes=lanes)
    assert at(doc, 100)["action"] == "COMPRESS" and at(doc, 100)["silence"] == "repetitive"
    assert at(doc, 300)["action"] == "COMPRESS" and "travelling" in at(doc, 300)["reason"]
    parts = model.to_render(model.Plan(doc))["parts"]
    assert any(len(p) == 3 and p[2] == 4 for p in parts)


def test_story_keeps_a_pause_inside_a_sentence_a_shooter_does_not():
    words = [{"w": "main", "s": 10, "e": 10.4}, {"w": "soch", "s": 10.5, "e": 11.9},
             {"w": "raha", "s": 16.0, "e": 16.4}, {"w": "tha.", "s": 16.5, "e": 17.0}]
    pics, lanes = picture(60, idle=[(12, 16)])
    events = [ev("speech", 10, 12), ev("speech", 16.0, 17.0)] + pics
    assert at(decide.plan(events, 60, PROFILES["story"], words=words, lanes=lanes), 13)["action"] == "KEEP"
    quiet = at(decide.plan(events, 60, PROFILES["competitive-shooter"], words=words, lanes=lanes), 13)
    assert quiet["action"] == "KEEP" and quiet["review"]          # a still picture is not enough to cut
    ended = [dict(w, w="soch.") if w["w"] == "soch" else w for w in words]
    after = at(decide.plan(events, 60, PROFILES["story"], words=ended, lanes=lanes), 13)
    assert after["action"] == "KEEP" and after["review"]


def test_a_cut_never_falls_inside_a_word():
    words = [{"w": "bhaaaai", "s": 19.9, "e": 21.2}]
    pics, lanes = picture(60, idle=[(21, 60)])
    doc = decide.plan([ev("speech", 10, 20)] + pics, 60, PROFILES["competitive-shooter"], words=words, lanes=lanes)
    assert at(doc, 15)["end"] >= 21.2


def test_menus_are_cut_unless_you_talk_over_them():
    events = [ev("still screen", 100, 130, .6, looks="menu, map or a held picture"), ev("speech", 120, 125)]
    doc = decide.plan(events, 200, PROFILES["general"])
    assert at(doc, 110)["action"] == "KEEP" and at(doc, 110)["review"]    # a held frame might be a cinematic
    assert at(doc, 122)["action"] == "KEEP"
    named = decide.plan(events + [ev("watch", 100, 130, .9, status="complete", role="menu",
                                     visual="The map is open", measured=True)], 200, PROFILES["general"])
    assert at(named, 110)["action"] == "CUT"
    assert at(named, 122)["action"] == "KEEP"


def test_a_target_length_drops_unsure_parts_first_and_never_a_highlight():
    events = [ev("speech", i * 100, i * 100 + 50) for i in range(12)] + [ev("kill", 1105, label="Kill")]
    doc = decide.plan(events, 1200, PROFILES["battle-royale"], target_minutes=5)
    kept = longform.output_length(model.to_render(model.Plan(doc))["parts"])
    assert kept <= 5 * 60 + 60 and model.in_video(at(doc, 1104))
    assert not any(d["silence"] == "unsure" and model.in_video(d) for d in doc["decisions"] if d.get("silence"))


def test_every_decision_explains_itself():
    pics, lanes = picture(120)
    events = [ev("speech", 0, 30), ev("laugh", 25, 27, .8), ev("death screen", 40, 42)] + pics
    doc = decide.plan(events, 120, PROFILES["souls-like"], lanes=lanes)
    for d in doc["decisions"]:
        assert d["reason"] and d["origin"] == decide.ORIGIN
        assert d["confidence"] is None or 0 <= d["confidence"] <= 1
        if d["action"] in model.TIMELINE:
            assert set(d["scores"]) == set(decide.PARTS) and 0 <= d["moment"] <= 1 and d["seen"] and d["heard"]
    assert "laughter" in at(doc, 26)["heard"] and "talking" in at(doc, 26)["heard"]
    assert any(d["action"] == "TRANSITION" for d in doc["decisions"])


def test_cutting_a_sped_up_stretch_and_restoring_it():
    pics, lanes = picture(240)
    p = model.Plan(decide.plan([ev("speech", 0, 30), ev("speech", 200, 230)] + pics, 240,
                               PROFILES["battle-royale"], lanes=lanes))
    fast = at(p.doc, 100)
    p.set_in_video(fast["id"], False)
    assert p.get(fast["id"])["action"] == "CUT" and not model.in_video(p.get(fast["id"]))
    p.set_in_video(fast["id"], True)
    assert p.get(fast["id"])["action"] == "COMPRESS" and p.get(fast["id"])["state"] == "proposed"
    p.reject(fast["id"])                      # no to the speed-up: the stretch plays at normal speed
    assert all(len(part) == 2 for part in model.to_render(p)["parts"])


def test_the_render_graph_speeds_up_picture_and_sound(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(longform.subprocess, "run", lambda cmd, **k: calls.append(cmd) or
                        type("R", (), {"returncode": 0, "stderr": ""})())
    longform.render_group("v.mp4", [(100, 130), (130, 190, 4.0)], [], str(tmp_path / "o.mp4"), (1920, 1080), 30,
                          (.9, .1), False, ("libx264", []))
    graph = calls[0][calls[0].index("-filter_complex") + 1]
    assert "setpts=(PTS-STARTPTS)/4" in graph and "atempo=2.0,atempo=2" in graph and "volume=0.5" in graph
    assert longform.tempo(1.5) == "atempo=1.5" and longform.output_length([(0, 30), (30, 90, 4.0)]) == 45


def test_golden_agreement_and_the_default_rule():
    from clipstudio.editor import golden
    a = golden.agreement([(10, 20), (30, 40)], [[10, 20]], 0, 60)
    assert a["precision"] == .5 and a["recall"] == 1.0 and a["f1"] == pytest.approx(.667, abs=.001)
    assert golden.agreement([(10, 20, 4.0)], [[10, 20]], 0, 60)["f1"] == 1.0
    better = {"boss": {"classic": {"f1": .6}, "context": {"f1": .7}}}
    worse = {"boss": {"classic": {"f1": .6}, "context": {"f1": .7}}, "gta": {"classic": {"f1": .8},
                                                                          "context": {"f1": .5}}}
    assert golden.verdict(better)[0] and not golden.verdict(worse)[0] and "gta" in golden.verdict(worse)[1]
    assert golden.verdict({}) == (False, "no golden excerpts yet")


def test_picture_events_find_idle_action_and_new_views():
    secs = 120
    motion = np.full(secs, 12.0)
    newness = np.full(secs, 10.0)
    motion[10:30], newness[10:30] = 1.0, 2.0          # idle
    motion[50:60] = 45.0                              # fast movement
    motion[80:100], newness[80:100] = 15.0, 30.0      # somewhere new
    found = {e["kind"]: e for e in signals.activity_events(1000.0, motion, newness)}
    assert 1009 <= found["idle"]["start"] <= 1012 and found["idle"]["end"] >= 1027
    assert 1048 <= found["action"]["start"] <= 1052 and 1078 <= found["new views"]["start"] <= 1082
    assert found["activity"]["data"]["motion"][55] == 45.0


def test_moderate_movement_with_game_sounds_is_a_silent_fight():
    pics, lanes = picture(200, motion=18.0)                       # below the fast-movement mark
    events = [ev("speech", 0, 20), ev("thump or bang", 100, 101, .5), ev("whoosh", 104, 105, .4)] + pics
    doc = decide.plan(events, 200, PROFILES["general"], lanes=lanes)
    assert at(doc, 102)["silence"] == "meaningful" and "game sounds" in at(doc, 102)["reason"]
    assert at(doc, 160)["silence"] == "unsure"                    # the same movement with no sounds: unsure
