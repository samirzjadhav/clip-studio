"""The editor, the loudness chain, and the game moments. Numbers come from a real 2h39m Valorant stream."""
import json
import os
import re
import shutil
import subprocess

import numpy as np
import pytest

from clipstudio import captions, detect, edit, effects, hud, popups, render, sound, transcribe
from clipstudio.db import Library
from clipstudio.paths import tool
from clipstudio.ui.audio import CEILING, limit, stretch


def clip(start=100.0, end=140.0, **e):
    return {"start": start, "end": end, "edit": e, "words": [], "layout": "blur"}


# ---- cuts
def test_a_cut_removes_time_and_keeps_both_sides():
    c = clip(cuts=[[110, 120]])
    assert edit.keep_ranges(c) == [(100.0, 110), (120, 140.0)]
    assert edit.length(c) == 30


def test_overlapping_cuts_merge_and_edges_are_clamped():
    c = clip(cuts=[[90, 105], [130, 135], [133, 150]])
    assert edit.keep_ranges(c) == [(105, 130)]


def test_cutting_everything_is_refused():
    assert edit.add_cut(clip(), 100, 140) is None
    assert edit.add_cut(clip(), 110, 120)["cuts"] == [[110, 120]]


def test_playback_jumps_over_a_cut_and_ends_after_the_last_part():
    keep = edit.keep_ranges(clip(cuts=[[110, 120]]))
    assert edit.skip_cut(105, keep) == 105
    assert edit.skip_cut(115, keep) == 120
    assert edit.skip_cut(141, keep) is None


def test_caption_words_follow_the_cut():
    c = clip(cuts=[[110, 120]])
    c["words"] = [{"w": "before", "s": 105, "e": 106}, {"w": "gone", "s": 112, "e": 113}, {"w": "after", "s": 125, "e": 126}]
    out = edit.retime_words(c)
    assert [w["w"] for w in out] == ["before", "after"]
    assert out[0]["s"] == 5 and out[1]["s"] == 15      # 10 kept seconds, then 5 more


# ---- loudness
def test_quiet_clip_estimate_matches_the_measured_gap():
    assert edit.estimate_gain(np.full(200, -26.0), clip()) == pytest.approx(9.0)


def test_estimate_ignores_silence_and_respects_the_user():
    levels = np.full(200, -26.0)
    levels[105:135] = -90
    assert edit.estimate_gain(levels, clip()) == pytest.approx(9.0)
    assert edit.estimate_gain(levels, clip(gain_db=3)) == pytest.approx(12.0)
    assert edit.estimate_gain(levels, clip(auto_loud=False, gain_db=3)) == 3


def test_preview_limiter_never_clips_and_recovers():
    loud = np.array([.5, -.5], dtype=np.float32)
    out, held = limit(loud, 4.0, 1.0)
    assert np.abs(out).max() <= CEILING + 1e-6 and held < 1
    _, later = limit(np.array([.01], dtype=np.float32), 4.0, held)
    assert later > held


@pytest.mark.parametrize("rate,frames", [(1.0, 1000), (2.0, 500), (.5, 2000)])
def test_preview_sound_fits_the_playback_speed(rate, frames):
    assert stretch(np.zeros(2000, dtype=np.float32), rate).size == frames * 2


def filters_in(graph):
    return set(re.findall(r"(?:^|[,;\]])([a-z]+)(?==|,|\[)", graph))


@pytest.mark.parametrize("e", [{}, {"cuts": [[110, 120]]}, {"fade_in": 1, "fade_out": 2, "mute": [[105, 106]]},
                               {"auto_loud": False, "gain_db": 6}])
def test_every_filter_is_on_the_released_ffmpeg_list(e):
    cmd = render.build_command("v.mp4", clip(**e), (1920, 1080), "o.mp4", encoder=("libx264", []))
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert filters_in(graph) <= set(render.FILTERS), filters_in(graph) - set(render.FILTERS)


def make_video(path, seconds=12):
    subprocess.run([tool("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=%d" % seconds,
                    "-f", "lavfi", "-i", "sine=f=330:d=%d" % seconds, "-af", "volume=-34dB",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(path)], check=True)


def loudness_of(path):
    out = subprocess.run([tool("ffmpeg"), "-hide_banner", "-nostats", "-i", str(path), "-af",
                          "loudnorm=print_format=json", "-f", "null", "-"], capture_output=True, text=True, errors="replace")
    return float(json.loads(re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", out.stderr).group(0))["input_i"])


# The release build fetches FFmpeg after the tests run. Its smoke step then exports through the same chain.
@pytest.mark.skipif(not shutil.which(tool("ffmpeg")), reason="needs FFmpeg")
def test_real_export_of_a_quiet_clip_with_a_cut_reaches_phone_loudness(tmp_path):
    video = tmp_path / "v.mp4"
    make_video(video)
    c = clip(1.0, 11.0, cuts=[[4.0, 6.0]], fade_out=.5)
    c["words"] = [{"w": "hello", "s": 2.0, "e": 2.5}, {"w": "gone", "s": 5.0, "e": 5.5}]
    path = render.export_clip(str(video), c, (640, 360), str(tmp_path))
    info = json.loads(subprocess.run([tool("ffprobe"), "-v", "error", "-print_format", "json", "-show_format", path],
                                     capture_output=True).stdout)
    assert float(info["format"]["duration"]) == pytest.approx(8.0, abs=.25)      # 10 seconds minus the 2 cut
    assert loudness_of(path) == pytest.approx(-14, abs=1.5)
    assert loudness_of(video) < -30


def test_captions_use_the_chosen_colour():
    assert captions.highlight("FF0000") == "{\\c&H000000FF&}"    # ASS writes alpha, then blue first
    words = [{"w": "a", "s": 0, "e": 1}]
    assert "&H000000FF&" in captions.build_ass(words, 0, 2, captions.style_of({"caption_style": {"preset": "classic"}}), color="FF0000")


# ---- split and undo in the library
def test_split_then_join_gives_back_the_same_clip(tmp_path):
    lib = Library(str(tmp_path / "l.db"))
    sid = lib.add_session("s", "v.mp4")
    lib.replace_clips(sid, [{"start": 0, "end": 40, "peak": 5, "score": 3, "reasons": ["r"], "tags": ["funny"]},
                            {"start": 100, "end": 120, "peak": 110, "score": 2, "reasons": ["r"]}])
    first, last = lib.clips(sid)
    other = lib.split_clip(first["id"], 15.0)
    assert [(c["start"], c["end"]) for c in lib.clips(sid)] == [(0, 15), (15, 40), (100, 120)]
    assert lib.clip(other)["tags"] == ["funny"]
    lib.join_clips(first["id"], other)
    assert [(c["start"], c["end"], c["rank"]) for c in lib.clips(sid)] == [(0, 40, 1), (100, 120, 2)]
    lib.close()


def test_edits_survive_a_round_trip(tmp_path):
    lib = Library(str(tmp_path / "l.db"))
    sid = lib.add_session("s", "v.mp4")
    lib.replace_clips(sid, [{"start": 0, "end": 40, "peak": 5, "score": 3, "reasons": ["r"]}])
    c = lib.clips(sid)[0]
    lib.update_clip(c["id"], edit={"cuts": [[1, 2]], "gain_db": 3})
    assert lib.clip(c["id"])["edit"] == {"cuts": [[1, 2]], "gain_db": 3}
    lib.close()


# ---- the HUD
def fake_keyframes(states):
    """states: (allies, enemies) per keyframe. Allies fill from the centre, as the game does."""
    slots = np.zeros((len(states), 10), dtype=bool)
    for i, (a, e) in enumerate(states):
        slots[i, 5 - a:5] = True
        slots[i, 5:5 + e] = True
    return np.arange(len(states)) * 5.0, slots


def strips_for(states, dead=()):
    rng = np.random.default_rng(1)
    alive, spectate = rng.integers(0, 255, (70, 640)), rng.integers(0, 255, (70, 640))
    return np.array([spectate if i in dead else alive for i in range(len(states))], dtype=np.uint8)


ROUND = [(5, 5)] * 6 + [(5, 4)] * 4 + [(4, 4)] * 4 + [(3, 2)] * 4 + [(3, 0)] * 3


def test_portraits_leaving_become_kills_and_team_deaths():
    states = (ROUND + [(0, 0)] * 2) * 3
    times, slots = fake_keyframes(states)
    game = hud.read_game(times, slots, strips_for(states))
    kinds = [e["kind"] for e in game["events"]]
    assert game["rounds"] == 3
    assert kinds.count("enemy_down") == 15 and kinds.count("ally_down") == 6 and "you_down" not in kinds


def test_a_smoke_over_the_bar_is_not_a_death():
    states = (([(5, 5)] * 6 + [(5, 2)] + [(5, 5)] * 10 + [(5, 4)] * 4 + [(0, 0)] * 2)) * 3
    times, slots = fake_keyframes(states)
    game = hud.read_game(times, slots, strips_for(states))
    assert sum(e["kind"] == "enemy_down" for e in game["events"]) == 3


def test_a_webcam_over_a_slot_is_not_an_immortal_player():
    states = (ROUND + [(0, 0)] * 8) * 3
    times, slots = fake_keyframes(states)
    slots[:, 9] = True
    game = hud.read_game(times, slots, strips_for(states))
    assert not hud.is_live(game, times[len(ROUND) + 4])


def test_ability_bar_changing_means_the_streamer_died():
    states = ROUND * 4
    dead = set(range(14, len(ROUND)))
    times, slots = fake_keyframes(states)
    game = hud.read_game(times, slots, strips_for(states, dead))
    assert [e for e in game["events"] if e["kind"] == "you_down"][0]["t"] == times[14]


def test_a_won_one_v_two_is_a_clutch():
    one = [(5, 5)] * 6 + [(1, 3)] * 5 + [(1, 2)] * 5 + [(1, 0)] * 5
    states = one * 4
    times, slots = fake_keyframes(states)
    game = hud.read_game(times, slots, strips_for(states))
    clutches = [e for e in game["events"] if e["kind"] == "clutch"]
    assert len(clutches) == 4 and clutches[0]["against"] == 3


def test_other_games_are_left_to_sound_and_speech():
    times, slots = fake_keyframes([(0, 0)] * 100)
    assert hud.read_game(times, slots, np.zeros((100, 70, 640), dtype=np.uint8)) is None


def test_a_few_chance_rounds_in_another_games_picture_are_not_valorant():
    states = (ROUND + [(0, 0)] * 300) * 3       # three round-like stretches in an hour of something else
    times, slots = fake_keyframes(states)
    assert hud.read_game(times, slots, strips_for(states)) is None
    from clipstudio import games
    assert games.guess("BOSS really Reads US | PHANTOM BLADE (Pt-4)") == "phantomblade"


def test_skull_needs_to_hold_for_a_moment():
    frames = np.zeros((12, hud.SKULL, hud.BANNER_W, 3), dtype=np.uint8)
    frames[2, 75:105, 85:115] = 255              # one bright frame is noise
    frames[6:10, 75:105, 85:115] = 255           # four in a row is a banner
    assert hud.skull_runs(frames) == [1.5]


def test_a_skinned_kill_banner_counts_and_a_lopsided_scene_does_not():
    """Weapon skins swap the white skull for their own emblem. Any mirror-symmetric emblem is a banner."""
    yy, xx = np.mgrid[:hud.SKULL, :hud.BANNER_W]
    ring = np.abs(np.hypot(xx - 100, yy - 90) - 45) < 6
    emblem = np.full((hud.SKULL, hud.BANNER_W, 3), 90, dtype=np.uint8)
    emblem[ring] = (40, 140, 255)                 # a blue ring, nothing white
    emblem[80:100, 92:108] = (220, 60, 60)
    rng = np.random.default_rng(1)
    scene = (rng.random((hud.SKULL, hud.BANNER_W, 1)) * 40 + 60).repeat(3, axis=2).astype(np.uint8)
    scene[:, :70] = 200                           # a wall on one side
    frames = np.stack([scene] * 4 + [emblem] * 5 + [scene] * 3)
    assert hud.skull_runs(frames) == [1.0]


def test_the_assist_notice_is_read_apart_from_the_kill_banner():
    rng = np.random.default_rng(2)
    scene = (rng.random((hud.SKULL, hud.BANNER_W)) * 30 + 70).astype(np.uint8)
    notice = scene.copy()
    lit = np.kron(np.array([[c == "#" for c in row] for row in hud.ASSIST]), np.ones((2, 2))).astype(bool)
    y, x = hud.ASSIST_AT[0] * 2 + 4, hud.ASSIST_AT[1] * 2 - 2          # a few pixels off its usual spot
    notice[y:y + lit.shape[0], x:x + lit.shape[1]][lit] = 235
    frames = np.stack([scene] * 4 + [notice] * 8 + [scene] * 4)
    assert hud.assist_runs(frames) == [1.0]
    assert hud.skull_runs(frames) == []                 # an assist is never read as a kill
    assert hud.assist_runs(np.stack([scene] * 4 + [notice] * 2 + [scene] * 4)) == []     # a flicker is not one


# ---- picking moments
def lanes(n=2000):
    return {k: np.zeros(n, dtype=np.float32) for k in sound.GROUPS}


def test_a_laugh_becomes_a_funny_clip_with_its_setup():
    s = lanes()
    s["laugh"][500:505] = .6
    m = detect.laugh_moments(s, 2000)
    assert len(m) == 1 and m[0]["tags"] == ["funny"]
    assert m[0]["start"] <= 480 and m[0]["end"] >= 505


def test_a_yell_outranks_a_louder_spray():
    """Gunfire is the game being loud; a shout is the streamer. Same loudness, the shout wins."""
    loud = np.full(2000, -30.0)
    loud[500:504] = loud[1500:1504] = -8.0
    s = lanes()
    s["gun"][498:506] = .9          # a spray at 500
    s["shout"][1499:1505] = .2      # a yell at 1500
    parts = detect.score_moments(loud, [], [], 2000, lanes=s)
    assert parts["curve"][1501] > parts["curve"][501] * 1.5
    pick = detect.pick_moments(parts, 2000, limit=1)[0]
    assert abs(pick["peak"] - 1501) <= 3 and "You shouted" in pick["reasons"]


def test_without_sound_lanes_the_curve_is_unchanged():
    loud = np.full(2000, -30.0)
    loud[700:704] = -8.0
    assert np.allclose(detect.score_moments(loud, [], [], 2000)["curve"],
                       detect.score_moments(loud, [], [], 2000, lanes=None)["curve"])


def test_a_moment_far_from_any_gunfire_is_not_in_the_game():
    """Lobby, agent select, loading screens and the buy phase have no shooting nearby."""
    s = lanes()
    s["gun"][1000:1004] = .05       # faint shots still count: stream audio is compressed
    assert detect.in_action(s, 990) and detect.in_action(s, 1050)
    assert not detect.in_action(s, 1200) and not detect.in_action(s, 300)
    assert detect.in_action(None, 300)      # nothing known: keep everything


def test_a_triple_kill_beats_a_loud_nothing():
    """With no closer look possible, every enemy that went down counts."""
    s = lanes()
    s["gun"][300] = s["gun"][306] = s["gun"][311] = .9
    game = {"events": [{"t": t + 2, "from": t - 2, "kind": "enemy_down", "round": 1} for t in (300, 306, 311)]}
    m = detect.game_moments(game, s, 2000)
    assert len(m) == 1 and m[0]["title"] == "Triple kill"
    assert m[0]["first"] == 300 and m[0]["last"] == 311      # placed on the gunshots, not the keyframes
    loud = {"peak": 900.0, "score": 5.0, "start": 880.0, "end": 910.0, "tags": ["hype"], "reasons": ["r"]}
    assert detect.select(m + [loud], 1)[0]["title"] == "Triple kill"


def test_every_death_is_a_clip_and_a_laughed_at_one_ranks_higher():
    game = {"events": [{"t": 100.0, "from": 95.0, "kind": "you_down", "round": 1}]}
    quiet = detect.game_moments(game, lanes(), 2000)
    assert len(quiet) == 1 and quiet[0]["title"] == "Death" and quiet[0]["tags"] == ["deaths"]
    s = lanes()
    s["laugh"][102] = .5
    m = detect.game_moments(game, s, 2000)
    assert set(m[0]["tags"]) == {"deaths", "funny"} and m[0]["score"] > quiet[0]["score"]


def test_skull_seen_after_dying_belongs_to_a_teammate():
    assert detect.mine([90.0, 98.0], dead=95.0) == [90.0]
    assert detect.mine([90.0, 98.0]) == [90.0, 98.0]


def test_kills_in_one_round_are_one_clip_named_for_the_count():
    game = {"events": [{"t": t + 2, "from": t - 2, "kind": "enemy_down", "round": 3} for t in (300, 306, 311, 318)]}
    own = [(300.0, 3), (306.0, 3), (311.0, 3), (318.0, 3)]
    m = detect.game_moments(game, None, 2000, own=own)
    assert len(m) == 1 and m[0]["title"] == "Quadra kill" and m[0]["reasons"][0] == "You got 4 kills in round 3"
    assert [e["t"] for e in m[0]["events"]] == [300.0, 306.0, 311.0, 318.0]


def test_a_slow_ace_keeps_every_kill_and_cuts_the_walking_between():
    kills = [100.0, 131.0, 160.0, 171.0, 210.0]
    m = detect.multi_kill(kills, None, 2000, "valorant", round_no=7)
    c = {"start": m["start"], "end": m["end"], "edit": m["edit"]}
    keep = edit.keep_ranges(c)
    assert m["title"] == "Ace" and edit.length(c) <= detect.LONGEST
    assert all(any(a <= k <= b for a, b in keep) for k in kills)        # no kill is cut away
    assert any("quiet parts" in r for r in m["reasons"])


def test_a_quick_double_kill_needs_no_cuts():
    m = detect.multi_kill([100.0, 104.0], None, 2000)
    assert "edit" not in m and m["title"] == "Double kill"


def test_a_clutch_joins_the_kills_of_its_round():
    game = {"events": [{"t": 302.0, "from": 298.0, "kind": "enemy_down", "round": 5},
                       {"t": 309.0, "from": 305.0, "kind": "enemy_down", "round": 5},
                       {"t": 320.0, "from": 320.0, "kind": "clutch", "round": 5, "against": 2}]}
    m = detect.game_moments(game, None, 2000, own=[(300.0, 5), (307.0, 5)])
    assert len(m) == 1 and m[0]["title"] == "1v2 clutch, double kill"
    assert {e["kind"] for e in m[0]["events"]} == {"kill", "clutch"}


def test_a_teammates_kill_is_a_clip_only_when_you_reacted_and_never_counts_as_yours():
    burst = [{"t": 302.0, "from": 298.0, "at": 300.0, "kind": "enemy_down", "round": 1}]
    assert detect.game_moments({"events": burst}, lanes(), 2000, own=[], team=[burst]) == []    # alive, no banner
    died = [{"t": 290.0, "from": 286.0, "kind": "you_down", "round": 1}]
    game = {"events": died + burst}
    assert [m["title"] for m in detect.game_moments(game, lanes(), 2000, own=[], team=[burst])] == ["Death"]
    s = lanes()
    s["laugh"][303] = .6
    team = [m for m in detect.game_moments(game, s, 2000, own=[], team=[burst]) if m["title"] == "Teammate's kill"]
    assert len(team) == 1 and "kills" not in team[0]["tags"]
    assert {e["kind"] for e in team[0]["events"]} == {"team_kill"}     # no KILL label, pop-up or zoom
    clip = dict(team[0], edit={})
    assert effects.tally(clip) == [] and popups.events(clip) == []


def test_kills_only_the_banner_saw_are_yours_except_while_spectating():
    # Round 1 runs 100-200 and the streamer dies at 150; 400-500 is Team Deathmatch, where the top bar has no rounds.
    game = {"events": [{"t": 120.0, "from": 116.0, "kind": "enemy_down", "round": 1},
                       {"t": 150.0, "from": 144.0, "kind": "you_down", "round": 1}],
            "spans": [(100.0, 200.0)]}
    own = [(118.0, 1)]
    found = [118.5, 147.0, 170.0, 410.0, 425.0]     # the credited kill again, one just before dying, spectating, TDM
    extra = detect.banner_only(found, game, own)
    assert extra == [(147.0, 1), (410.0, None), (425.0, None)]
    clips = detect.game_moments(game, lanes(), 2000, own + extra, [])
    kills = sorted(e["t"] for m in clips for e in m["events"] if e["kind"] == "kill")
    assert kills == [118.0, 147.0, 410.0, 425.0]
    assert "Double kill" in [m["title"] for m in clips]     # the round's two, and the Deathmatch fight's two


def test_your_assist_gets_its_own_marker_label_and_popup_but_never_counts_as_a_kill():
    burst = [{"t": 302.0, "from": 298.0, "at": 300.0, "kind": "enemy_down", "round": 1}]
    game = {"events": burst}
    clips = detect.game_moments(game, lanes(), 2000, own=[], team=[burst], assists=[(301.0, 1), (900.0, None)])
    assert sorted(m["title"] for m in clips) == ["Assist", "Assist"]     # in a round, and one the top bar missed
    clip = dict(next(m for m in clips if m["start"] < 301 < m["end"]), edit={})
    assert [e["kind"] for e in clip["events"]] == ["assist"] and "kills" not in clip["tags"]
    assert "You got the assist" in clip["reasons"]
    assert [label for _, label in effects.tally(clip)] == ["ASSIST"]
    assert [kind for _, kind in popups.events(clip)] == ["assist"]
    both = dict(clip, events=[{"t": clip["start"] + 2, "kind": "kill"}] + clip["events"])
    assert [label for _, label in effects.tally(both)] == ["KILL", "ASSIST"]         # an assist adds no kill
    assert [kind for _, kind in popups.events(both)] == ["kill1", "assist"]
    assert effects.zoom_windows(clip, "crop") == {}                                  # no punch-in on an assist


def test_games_without_rounds_group_kills_into_fights():
    m = detect.fight_moments([100.0, 110.0, 118.0, 400.0], None, 2000, "bgmi")
    assert [x["title"] for x in m] == ["Triple kill", "Kill"]
    assert detect.fight_moments([1.0, 2.0, 3.0, 4.0], None, 100, "bgmi")[0]["title"] == "Squad wipe"


def test_a_cut_multi_kill_keeps_its_shape_when_a_hotkey_lands_on_it():
    ace = detect.multi_kill([100.0, 131.0, 160.0, 171.0, 210.0], None, 2000)
    hotkey = {"peak": 205.0, "score": 100.0, "start": 180.0, "end": 215.0, "tags": ["marked"], "reasons": ["F9"]}
    out = detect.select([ace, hotkey], 5)
    assert len(out) == 1 and out[0]["edit"] == ace["edit"] and out[0]["start"] == ace["start"]
    assert "F9" in out[0]["reasons"]


def test_a_kind_set_to_zero_never_appears():
    m = [{"peak": 10.0, "score": 9.0, "start": 0.0, "end": 20.0, "tags": ["deaths"], "reasons": []},
         {"peak": 100.0, "score": 3.0, "start": 90.0, "end": 110.0, "tags": ["funny"], "reasons": []}]
    assert [c["tags"] for c in detect.select(m, 5, {"deaths": 0})] == [["funny"]]


def test_one_moment_found_twice_is_one_clip_with_both_reasons():
    a = {"peak": 10.0, "score": 9.0, "start": 0.0, "end": 20.0, "tags": ["kills"], "reasons": ["kill"]}
    b = {"peak": 12.0, "score": 6.0, "start": 2.0, "end": 22.0, "tags": ["funny"], "reasons": ["laugh"]}
    out = detect.select([a, b], 5)
    assert len(out) == 1 and set(out[0]["tags"]) == {"kills", "funny"} and out[0]["reasons"] == ["kill", "laugh"]


def test_the_shortlist_keeps_room_for_funny_moments():
    kills = [{"peak": i * 100.0, "score": 20.0 - i, "start": i * 100.0, "end": i * 100.0 + 20, "tags": ["kills"],
              "reasons": []} for i in range(10)]
    funny = [{"peak": 5000.0 + i * 100, "score": 4.0, "start": 5000.0 + i * 100, "end": 5020.0 + i * 100,
              "tags": ["funny"], "reasons": []} for i in range(3)]
    out = detect.select(kills + funny, 8)
    assert len(out) == 8 and sum("funny" in c["tags"] for c in out) == 2


def test_transcript_edges_never_lose_the_action():
    pick = {"peak": 100.0, "start": 88.0, "end": 105.0, "first": 95.0, "last": 100.0, "score": 5, "reasons": []}
    words = [{"w": "a", "s": 96.0, "e": 96.2}, {"w": "b", "s": 97.0, "e": 97.2}]
    out = detect.refine_with_words(pick, words)
    assert out["start"] <= 92 and out["end"] >= 102


# ---- language
class Segment:
    def __init__(self, text="ok", logprob=-.5, ratio=1.5, no_speech=.1):
        self.text, self.avg_logprob, self.compression_ratio, self.no_speech_prob = text, logprob, ratio, no_speech


def test_noise_shaped_segments_are_dropped():
    assert transcribe.trusted(Segment())
    assert not transcribe.trusted(Segment(logprob=-1.6))
    assert not transcribe.trusted(Segment(ratio=3.0))
    assert not transcribe.trusted(Segment(no_speech=.9, logprob=-1.1))     # likely silence and unsure: nobody spoke
    assert transcribe.trusted(Segment(no_speech=.9))        # confident words: the translator's no-speech score lies


def test_words_in_a_script_nobody_spoke_are_dropped():
    assert transcribe.readable("भाई", "hi") and transcribe.readable("clutch", "hi")
    assert not transcribe.readable("మ్యంభి", "hi") and not transcribe.readable("行", "hi")
    assert not transcribe.readable("भाई", "en")
    assert transcribe.readable("anything", "xx")


def test_the_language_is_voted_across_the_stream(monkeypatch):
    class Model:
        said = iter(["en", "hi", "hi", "hi"])

        def detect_language(self, audio, vad_filter=True):
            return None, None, [(next(self.said), .8)]

    monkeypatch.setattr(transcribe, "audio_window", lambda *a, **k: np.zeros(32000, dtype=np.float32))
    picks = [{"start": i * 100.0, "end": i * 100.0 + 30} for i in range(4)]
    assert transcribe.stream_language("v.mp4", picks, model=Model()) == "hi"    # the first window no longer decides


def test_translation_needs_a_model_trained_for_it():
    assert transcribe.model_for("large-v3-turbo", "english") == "medium"
    assert transcribe.model_for("large-v3-turbo", "spoken") == "large-v3-turbo"


@pytest.mark.skipif(os.environ.get("CI") == "true", reason="needs the model file")
def test_sound_lanes_pool_to_the_right_second():
    s = lanes(20)
    rows = np.zeros((6, 521), dtype=np.float32)
    rows[4, 13] = .7            # row 4 covers 1.92 s to 2.88 s
    sound.pool(rows, 0.0, s)
    assert s["laugh"].argmax() == 2 and s["laugh"].max() == pytest.approx(.7)


@pytest.mark.parametrize("layout,cam", [("stack", (0, 0, 300, 200)), ("blur", None), ("crop", None)])
@pytest.mark.parametrize("out", list(render.SIZES.values()))
def test_every_export_size_fills_the_frame_with_released_filters(layout, cam, out):
    graph = render.layout_filter(layout, (640, 360), cam, out=out, enhance="auto")
    assert filters_in(graph) <= set(render.FILTERS), filters_in(graph) - set(render.FILTERS)
    assert "atadenoise" in graph                              # 360p counts as low quality
    assert ("cas=" in graph) == (render.enlargement(layout, (640, 360), out, cam) >= render.SHARPEN_FROM)
    assert "%d:%d" % out in graph or "crop=%d:" % out[0] in graph


def test_enhance_leaves_a_good_source_alone_unless_it_is_enlarged():
    assert "atadenoise" not in render.layout_filter("blur", (1920, 1080), enhance="auto")
    assert "cas=" not in render.layout_filter("blur", (1920, 1080), enhance="auto")      # 1920 wide fits 1080
    assert "cas=" in render.layout_filter("crop", (1920, 1080), enhance="auto")          # cropping enlarges 1.8x
    assert "cas=" not in render.layout_filter("crop", (1920, 1080), enhance="off")


def test_frame_rate_never_invents_frames():
    assert render.frame_rate("source", 60) == 60
    assert render.frame_rate("source", 144) == 60
    assert render.frame_rate("60", 30) == 30
    assert render.frame_rate("30", 59.94) == 30
    assert render.frame_rate("source", 0) == 30


@pytest.mark.skipif(not shutil.which(tool("ffmpeg")), reason="needs FFmpeg")
def test_real_export_uses_the_chosen_size_and_rate(tmp_path):
    video = tmp_path / "v.mp4"
    make_video(video, 4)
    path = render.export_clip(str(video), clip(0.5, 3.5), (640, 360), str(tmp_path), out=(720, 1280), fps=24,
                              enhance="auto")
    out = subprocess.run([tool("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height,r_frame_rate", "-of", "csv=p=0", path], capture_output=True, text=True)
    assert out.stdout.strip() == "720,1280,24/1"


def test_the_webcam_can_be_made_smaller_and_zoomed_in_and_the_game_slid_sideways():
    from clipstudio import captions, render
    cam = (1448, 0, 472, 360)
    assert captions.cam_band(cam) == 824                         # automatic: the whole box at its own shape
    assert captions.cam_band(cam, size=.25) == 480               # the streamer's size
    assert captions.cam_band(cam, size=.9) == 1152               # held at 60% of the screen
    assert captions.zoom_box(cam, 2.0) == (1566, 90, 236, 180)   # the middle half, same shape
    assert captions.zoom_box(cam, 1.0) == cam
    graph = render.layout_filter("stack", (1920, 1080), cam, pan=-1.0, cam_size=.25, cam_zoom=2.0)
    assert "crop=236:180:1566:90" in graph and "crop=1080:480" in graph
    assert "scale=2560:1440:flags=lanczos,crop=1080:1440:(iw-1080)*0.000:(ih-1440)*0.500" in graph   # fills, as before
    assert render.seam("stack", cam, (1920, 1080), .25) == 480
    assert captions.caption_y({"size": 80, "place": "middle"}, 480) == int(1920 - 480 - 48)



def test_the_webcam_zooms_out_inside_the_picture_and_the_game_can_show_its_whole_width():
    from clipstudio import captions, render
    cam = (1448, 0, 472, 360)
    assert captions.zoom_box(cam, .5, (1920, 1080)) == (976, 0, 944, 720)     # twice the box, kept inside the frame
    assert captions.zoom_box((0, 0, 1600, 900), .5, (1920, 1080)) == (0, 0, 1920, 1080)   # never past the picture
    assert captions.zoom_box(cam, .5) == cam                                  # no frame known: no zooming out
    assert captions.game_scaled((1920, 1080), (1080, 1440)) == (2560, 1440)   # automatic: fills the space
    assert captions.game_scaled((1920, 1080), (1080, 1440), 1.0) == (1080, 608)   # the whole width
    graph = render.layout_filter("stack", (1920, 1080), cam, cam_size=.25, game_zoom=1.0)
    assert "gblur" in graph and "scale=1080:608" in graph and "overlay=0:(H-h)*0.500[game]" in graph
    assert abs(render.enlargement("stack", (1920, 1080), (1080, 1920), cam, .25, 1.0) - 1080 / 1920) < 1e-9


def test_webcam_templates_put_it_under_the_game_or_floating_anywhere_over_it():
    from clipstudio import captions, popups, render
    cam, size = (1448, 0, 472, 360), (1920, 1080)
    bottom = render.layout_filter("stack", size, cam, place="bottom")
    assert "[game][cam]vstack" in bottom
    seam = render.seam("stack", cam, size, 0.0, "bottom")
    assert seam == -(1920 - 824)                                         # the webcam starts 824 px above the bottom
    assert captions.caption_y({"size": 80, "place": "middle"}, seam) == int(1920 - 1096 - 48)   # on the line
    assert popups.position(seam)[1] == 1096 - 260                       # pop-ups stay up in the game
    assert captions.tally_y({"size": 80, "place": "bottom", "y": 300}, seam, False) == 720
    box = captions.float_rect(cam, (1080, 1920), .5, .27, .16)
    assert box == (24, 102, 540, 410)                                   # kept off the screen's edge
    right = captions.float_rect(cam, (1080, 1920), .4, .9, .1)
    assert right[0] + right[2] == 1080 - captions.EDGE                  # kept off the right edge
    float_graph = render.layout_filter("float", size, cam, float_size=.4, cam_x=.9, cam_y=.1)
    assert "overlay=%d:%d" % right[:2] in float_graph
    assert "fade=t=out:st=0:d=0.001:color=white" in float_graph         # the white frame, from shipped filters
    assert render.resolve("float", None) == "blur"                      # no webcam marked: the whole frame


def test_dragging_the_floating_webcam_on_the_phone_moves_it(monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QImage, QMouseEvent
    from PySide6.QtWidgets import QApplication
    from clipstudio.ui.phone import Phone
    app = QApplication.instance() or QApplication([])
    phone = Phone()
    phone.resize(400, 720)
    phone.source_size = (1920, 1080)
    phone.set_clip([], "float", (1448, 0, 472, 360))
    phone.cam_image = QImage(100, 76, QImage.Format.Format_RGB32)
    dropped = []
    phone.cam_dragged.connect(lambda x, y: dropped.append((x, y)))
    start = phone.float_on_screen().center()
    s = phone.screen_rect()
    end = QPointF(s.x() + s.width() * .6, s.y() + s.height() * .7)

    def send(kind, pos):
        button = Qt.MouseButton.LeftButton
        return QMouseEvent(kind, pos, pos, button, button if kind != QMouseEvent.Type.MouseButtonRelease
                           else Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    phone.mousePressEvent(send(QMouseEvent.Type.MouseButtonPress, start))
    phone.mouseMoveEvent(send(QMouseEvent.Type.MouseMove, end))
    phone.mouseReleaseEvent(send(QMouseEvent.Type.MouseButtonRelease, end))
    assert dropped and abs(dropped[0][0] - .6) < .02 and abs(dropped[0][1] - .7) < .02
    taps = []
    phone.tapped.connect(lambda: taps.append(1))
    corner = QPointF(s.x() + 5, s.bottom() - 5)
    phone.mousePressEvent(send(QMouseEvent.Type.MouseButtonPress, corner))
    phone.mouseReleaseEvent(send(QMouseEvent.Type.MouseButtonRelease, corner))
    assert taps == [1]                                                  # a click that does not drag still plays



def test_the_webcam_picture_and_the_game_move_up_down_and_across():
    from clipstudio import captions, render
    cam, size = (1448, 0, 472, 360), (1920, 1080)
    assert captions.zoom_box(cam, 2.0, size, 1.0, 1.0) == (1684, 180, 236, 180)    # zoomed in: the bottom right
    assert captions.zoom_box(cam, 1.0, size, -1.0, 0.0) == (1212, 0, 472, 360)     # slid left, onto the game
    assert captions.zoom_box(cam, 1.0, size, 1.0, 0.0) == (1448, 0, 472, 360)      # the frame ends at the right
    graph = render.layout_filter("stack", size, cam, cam_size=.25, cam_py=1.0, game_py=-1.0)
    assert "crop=1080:480:(iw-ow)*0.500:(ih-oh)*1.000[cam]" in graph               # the webcam's lower part
    assert "crop=1080:1440:(iw-1080)*0.500:(ih-1440)*0.000[game]" in graph         # the game's top
    whole = render.layout_filter("float", size, cam, game_zoom=1.0, game_py=1.0)
    assert "overlay=0:(H-h)*1.000[game]" in whole                                  # the full-width game at the bottom


def test_dragging_the_webcam_strip_or_the_game_on_the_phone_moves_their_pictures():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QImage, QMouseEvent
    from PySide6.QtWidgets import QApplication
    from clipstudio.ui.phone import Phone
    app = QApplication.instance() or QApplication([])
    phone = Phone()
    phone.resize(400, 720)
    phone.source_size = (1920, 1080)
    phone.set_clip([], "stack", (1448, 0, 472, 360))
    phone.cam_image = QImage(100, 76, QImage.Format.Format_RGB32)
    got = {}
    phone.cam_panned.connect(lambda x, y: got.update(cam=(x, y)))
    phone.game_panned.connect(lambda x, y: got.update(game=(x, y)))
    parts = phone.parts()

    def drag(start, by):
        for kind, pos in ((QMouseEvent.Type.MouseButtonPress, start), (QMouseEvent.Type.MouseMove, start + by),
                          (QMouseEvent.Type.MouseButtonRelease, start + by)):
            buttons = Qt.MouseButton.NoButton if kind == QMouseEvent.Type.MouseButtonRelease else Qt.MouseButton.LeftButton
            event = QMouseEvent(kind, pos, pos, Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier)
            {QMouseEvent.Type.MouseButtonPress: phone.mousePressEvent, QMouseEvent.Type.MouseMove: phone.mouseMoveEvent,
             QMouseEvent.Type.MouseButtonRelease: phone.mouseReleaseEvent}[kind](event)
    drag(parts["cam"].center(), QPointF(0, parts["cam"].height() / 4))         # pull the webcam picture down
    assert got["cam"] == (0.0, -0.5)                                            # shows more of its top
    drag(parts["game"].center(), QPointF(-parts["game"].width() / 4, 0))        # push the game left
    assert got["game"] == (0.5, 0.0)                                            # shows more of its right side


def test_the_caption_can_sit_anywhere_across_and_up_and_down():
    from clipstudio import captions
    words = [{"w": "bhai", "s": 1.0, "e": 1.4}, {"w": "kya", "s": 1.5, "e": 1.9}]
    style = dict(captions.style_of({}), place="custom", y=900, x=25)
    ass = captions.build_ass(words, 0.0, 5.0, style)
    cap = next(line for line in ass.splitlines() if line.startswith("Style: Cap,"))
    left, right, height = (int(v) for v in cap.split(",")[-4:-1])
    assert (left + 1080 - right) / 2 == 270 and height == 900          # its middle a quarter across, 900 up
    assert captions.caption_margins({"x": 50}) == (70, 70)              # the middle, as before


def test_dragging_the_caption_on_the_phone_moves_it():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QImage, QMouseEvent
    from PySide6.QtWidgets import QApplication
    from clipstudio import captions
    from clipstudio.ui.phone import Phone
    app = QApplication.instance() or QApplication([])
    phone = Phone()
    phone.resize(400, 720)
    phone.set_style(0.0, captions.style_of({}))
    phone.set_clip([{"w": "bhai", "s": 0.0, "e": 2.0}], "blur", None)
    phone.frame = QImage(160, 90, QImage.Format.Format_RGB32)
    phone.grab()                                                        # draws once, so the caption has a place
    assert phone.caption_box is not None
    moved = []
    phone.caption_moved.connect(lambda x, y: moved.append((x, y)))
    s = phone.screen_rect()
    start = phone.caption_box.center()
    by = QPointF(-s.width() * .25, -s.height() * .25)
    for kind, pos in ((QMouseEvent.Type.MouseButtonPress, start), (QMouseEvent.Type.MouseMove, start + by),
                      (QMouseEvent.Type.MouseButtonRelease, start + by)):
        buttons = Qt.MouseButton.NoButton if kind == QMouseEvent.Type.MouseButtonRelease else Qt.MouseButton.LeftButton
        event = QMouseEvent(kind, pos, pos, Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier)
        {QMouseEvent.Type.MouseButtonPress: phone.mousePressEvent, QMouseEvent.Type.MouseMove: phone.mouseMoveEvent,
         QMouseEvent.Type.MouseButtonRelease: phone.mouseReleaseEvent}[kind](event)
    middle = captions.caption_y(captions.style_of({}))
    assert moved == [(25, middle + 480)]                               # a quarter left, a quarter of 1920 higher


def test_a_look_saved_from_one_clip_goes_onto_another_and_keeps_its_own_words_and_style():
    from clipstudio import edit
    styled = {"layout": "float", "edit": {"cam_shape": "box", "float_size": .81, "cam_x": .5, "game_zoom": 1.75,
                                          "game_py": .86, "gain_db": 3.0, "cuts": [[1, 2]],
                                          "caption_style": {"preset": "neon", "place": "custom", "x": 50, "y": 1096}}}
    template = edit.look_of(styled)
    assert template["layout"] == "float" and template["look"]["float_size"] == .81
    assert template["caption"] == {"place": "custom", "x": 50, "y": 1096}
    assert "gain_db" not in template["look"] and "cuts" not in template["look"]      # those belong to the clip
    other = {"layout": "auto", "edit": {"gain_db": -2.0, "caption_style": {"preset": "fire", "size": 100}}}
    layout, new = edit.with_look(other, template)
    assert layout == "float" and new["game_zoom"] == 1.75 and new["gain_db"] == -2.0
    assert new["caption_style"] == {"preset": "fire", "size": 100, "place": "custom", "x": 50, "y": 1096}


def with_positions(screens, fights):
    """Adds where the top line sits: a centred boss bar whose left end stays at 70 and right end shrinks in each fight."""
    import numpy as np
    t = screens["times"]
    n = t.size
    screens.update(top_row=np.full(n, 8.0), top_x0=np.full(n, 30.0), top_x1=np.full(n, 48.0),
                   bottom_row=np.zeros(n), bottom_x0=np.zeros(n), bottom_x1=np.zeros(n))
    for a, b in fights:
        k = (t >= a) & (t <= b)
        screens["top_x0"][k] = 70.0
        screens["top_x1"][k] = 122.0 - 40 * (t[k] - a) / max(b - a, 1)
    return screens


def test_a_souls_like_stream_gets_its_deaths_and_the_boss_it_beat_from_the_screen():
    import numpy as np
    from clipstudio import detect, games, screen
    t = np.arange(0, 600, .5)
    dark, red = np.full(t.size, 60.0), np.zeros(t.size)
    top, bottom = np.full(t.size, .12), np.full(t.size, .15)
    for a, b in ((100, 160), (190, 250), (300, 420)):          # three tries at one boss
        top[(t >= a) & (t <= b)] = .26
    for d in (162, 252, 500):                                   # died twice to it, then once on the way, later
        k = (t >= d) & (t <= d + 3)
        dark[k], red[k] = 2.0, .13
    k = (t >= 520) & (t <= 523)                                 # a cutscene fade: dark, no red text
    dark[k] = 2.0
    screens = with_positions({"times": t, "dark": dark, "red": red, "top": top, "bottom": bottom},
                             ((100, 160), (190, 250), (300, 420)))
    assert screen.deaths(screens) == [162.0, 252.0, 500.0]
    fights = screen.fights(screen.attempts(screens))
    assert len(fights) == 1 and len(fights[0]) == 3 and fights[0][-1]["won"]
    found, counts = detect.screen_moments(screens, None, 600, "phantomblade")
    assert counts == {"deaths": 3, "bosses": 1, "beaten": 1, "montages": 1}
    import json
    json.dumps(counts)                                          # saved in the stream's report
    titles = sorted(m["title"] for m in found)
    assert titles == ["Boss down after 3 tries", "Boss got me (try 1)", "Boss got me (try 2)", "Death",
                      "Died 2 times, then beat the boss"]
    win = next(m for m in found if m["title"].startswith("Boss down"))
    assert "kills" in win["tags"] and win["events"] == [{"t": 420.0, "kind": "kill"}]
    assert games.genre_of("phantomblade") == "souls" and games.reads_screen("phantomblade")
    assert games.genre_weights("phantomblade", {"deaths": 1.0, "funny": 1.0})["deaths"] == 1.5
    assert not games.reads_screen("valorant") and games.genre_of("forza") == "racing"


def test_a_horror_streams_scares_are_clips():
    import numpy as np
    from clipstudio import detect
    loud = np.full(300, -40.0)
    loud[120] = -20.0                                           # the room goes quiet, then a sudden loud moment
    lanes = {"shout": np.zeros(300), "laugh": np.zeros(300)}
    lanes["shout"][121] = .4                                    # and you scream
    found = detect.genre_moments("horror", loud, lanes, 300)
    assert [m["title"] for m in found] == ["Jump scare"] and found[0]["peak"] == 120
    assert detect.genre_moments("story", loud, lanes, 300) == []


def test_what_you_say_marks_a_death_or_a_win_but_a_game_characters_line_does_not():
    from clipstudio import detect

    def said(text):
        return [{"w": w, "s": i, "e": i + .5} for i, w in enumerate(text.split())]
    clip = {"tags": ["hype"], "events": []}
    assert detect.speech_tags(clip, said("arre bhai main mar gaya yaar")) == [("deaths", "You said you died")]
    assert detect.speech_tags({"tags": ["funny"], "events": []}, said("Finally! Let's go bhai")) == \
        [("hype", "You celebrated")]
    assert detect.speech_tags(clip, said("Rush in and you surely die")) == []          # an NPC, not you
    assert detect.speech_tags({"tags": [], "events": [{"t": 1, "kind": "death"}]}, said("mar gaya")) == []


def test_captioning_a_saved_clip_never_cuts_off_its_death_or_kill():
    from clipstudio import detect
    clip = {"start": 596.0, "end": 618.0, "peak": 612.0, "score": 3.0, "reasons": [], "tags": ["deaths"],
            "events": [{"t": 611.6, "kind": "death"}]}
    words = [{"w": "bhai", "s": 614.1, "e": 614.6}, {"w": "phir", "s": 615.0, "e": 615.4},
             {"w": "se", "s": 617.0, "e": 617.3}]
    out = detect.refine_with_words(clip, words)
    assert out["start"] <= 611.6 - 3 and out["end"] >= 611.6 + 2


def test_a_boss_that_took_many_tries_gets_a_montage_of_every_death_then_the_win():
    import numpy as np
    from clipstudio import detect, edit, effects, popups, screen
    t = np.arange(0, 1300, .5)
    dark, red = np.full(t.size, 60.0), np.zeros(t.size)
    top, bottom = np.full(t.size, .12), np.full(t.size, .15)
    tries = [(100, 190), (210, 330), (350, 500), (520, 640), (660, 900)]   # four deaths, then the win
    for a, b in tries:
        top[(t >= a) & (t <= b)] = .26
    for a, b in tries[:-1]:
        k = (t >= b + 2) & (t <= b + 5)
        dark[k], red[k] = 2.0, .13
    screens = with_positions({"times": t, "dark": dark, "red": red, "top": top, "bottom": bottom}, tries)
    found, counts = detect.screen_moments(screens, None, 1300, "phantomblade")
    assert counts["montages"] == 1
    montage = next(m for m in found if m.get("montage"))
    assert montage["title"] == "Died 4 times, then beat the boss" and "kills" in montage["tags"]
    clip = dict(montage, layout="auto")
    assert edit.length(clip) <= detect.MONTAGE_MAX and len(edit.keep_ranges(clip)) == 5     # 4 deaths + the win
    assert [label for _, label in effects.tally(clip, "phantomblade")] == ["TRY 1", "TRY 2", "TRY 3", "TRY 4",
                                                                          "BOSS DOWN"]
    assert [kind for _, kind in popups.events(clip)] == ["death"] * 4 + ["kill1"]
    picked = detect.select(found, 20)                   # the montage and the single deaths are all kept
    assert any(m.get("montage") for m in picked) and sum("deaths" in m["tags"] for m in picked) >= 5



def test_subtitles_cinema_bars_and_menus_are_not_boss_fights():
    import numpy as np
    from clipstudio import screen
    t = np.arange(0, 400, .5)
    n = t.size
    screens = {"times": t, "dark": np.full(n, 60.0), "red": np.zeros(n), "top": np.full(n, .3),
               "top_row": np.full(n, 6.0), "top_x0": np.full(n, 64.0), "top_x1": np.full(n, 128.0),   # a still logo
               "bottom": np.full(n, .4), "bottom_row": np.full(n, 95.0)}
    rng = np.random.default_rng(3)
    half = rng.integers(10, 40, n).astype(float)                    # centred subtitles of changing length
    screens["bottom_x0"], screens["bottom_x1"] = 96 - half, 96 + half
    assert screen.attempts(screens) == []
    screens["bottom_x0"], screens["bottom_x1"] = np.full(n, 20.0), np.full(n, 60.0) + half   # a cinema bar
    assert screen.attempts(screens) == []
