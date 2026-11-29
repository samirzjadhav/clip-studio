"""The v3 editing measurements find known edits in made-up video, and leave alone what the game itself does."""
import os
import subprocess
import sys

import cv2
import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "research"))
import stylemeter as sm  # noqa: E402
from clipstudio.paths import tool  # noqa: E402


def texture(seed=1):
    rng = np.random.default_rng(seed)
    big = cv2.resize(rng.integers(0, 255, (45, 80), dtype=np.uint8), (sm.W * 2, sm.H * 2),
                     interpolation=cv2.INTER_CUBIC)
    return cv2.GaussianBlur(big, (3, 3), 0)


def view(img, zoom):
    """The centre of img enlarged by zoom, at W x H."""
    h, w = img.shape
    cw, ch = w / zoom / 2, h / zoom / 2
    return cv2.resize(img[int(h / 2 - ch / 2):int(h / 2 + ch / 2), int(w / 2 - cw / 2):int(w / 2 + cw / 2)],
                      (sm.W, sm.H), interpolation=cv2.INTER_AREA)


def test_an_even_zoom_fits_one_scale_and_a_still_hud_does_not():
    img = texture()
    a, b = view(img, 1.0), view(img, 1.04)
    s, fit, border = sm.scale_fit(sm.flow_between(a, b))
    assert s == pytest.approx(.04, abs=.012) and fit > .7 and border > .6
    # a game camera moving in: the picture grows, but a HUD bar along the bottom stays put
    a2, b2 = a.copy(), b.copy()
    hud = texture(7)[:20, :sm.W]
    a2[-20:], b2[-20:] = hud, hud
    s2, fit2, border2 = sm.scale_fit(sm.flow_between(a2, b2))
    assert border2 < border


def test_a_snap_zoom_is_found_and_a_cut_to_something_else_is_not():
    img = texture()
    assert sm.snap_zoom(view(img, 1.0), view(img, 1.25))[0] == pytest.approx(1.25)
    assert sm.snap_zoom(view(img, 1.0), view(texture(9), 1.0)) is None
    flat = np.full((sm.H, sm.W), 128, np.uint8)
    assert sm.snap_zoom(view(img, 1.0), flat) is None


def test_ramps_need_several_even_steps_with_the_webcam_still():
    step = 1 / sm.FLOW_HZ
    good = [(1 + i * step, .02, .9, .8, True) for i in range(5)]
    assert sm.find_ramps(good)[0][2] == pytest.approx(1.02 ** 5, abs=.01)
    assert sm.find_ramps(good[:2]) == []                                      # too short
    assert sm.find_ramps([(t, s, f, b, False) for t, s, f, b, _ in good]) == []     # webcam moved: the game
    assert sm.find_ramps([(t, s, .4, b, w) for t, s, _, b, w in good]) == []        # uneven: parallax


def test_jump_cuts_are_told_from_game_cuts_by_the_webcam():
    fps = 30
    diff = np.full(600, 2.0, np.float32)
    cam = np.full(600, .5, np.float32)
    diff[100], diff[300] = 40, 40
    cam[300] = 30                                   # the webcam jumps too: time was skipped
    kinds = dict(sm.find_cuts(diff, cam, fps, True))
    assert kinds == {100: "game cut", 300: "jump cut"}
    assert dict(sm.find_cuts(diff, cam, fps, False)) == {100: "cut", 300: "cut"}


def test_a_freeze_holds_every_part_with_the_webcam_showing():
    fps = 30
    tile = np.full(400, 3.0, np.float32)
    present = np.ones(400, bool)
    tile[100:140] = .1                              # everything held, webcam showing: the editor's freeze frame
    tile[200:260] = .1
    present[200:260] = False                        # held with no webcam showing: maybe a game menu
    tile[300:360] = 1.5                             # a still menu, but the live webcam moves: not held
    loud = lambda a, b: -20.0                       # noqa: E731
    found = sm.find_freezes(tile, present, fps, loud)
    assert [(round(a, 1), kind) for a, _, kind, _ in found] == [(3.3, "freeze"), (6.7, "still screen")]
    assert sm.find_freezes(tile, present, fps, lambda a, b: -80.0) == []     # silent too: likely a pause screen
    assert sm.find_freezes(tile, None, fps, loud)[0][2] == "still screen"    # no webcam in the video


def test_pauses_kept_between_phrases():
    speech = [(0, 2), (2.4, 5), (6, 8), (11, 12), (40, 41)]
    p = sm.pause_stats(speech, minutes=1.0)
    assert p["pauses"] == 3 and p["median_s"] == pytest.approx(1.0) and p["over_2s_per_min"] == 1
    assert p["no_talk_over_15s_per_min"] == 1


def test_a_flash_forward_opening_is_found():
    rng = np.random.default_rng(3)
    prints = [sm.fingerprint(rng.integers(0, 255, (sm.H, sm.W), dtype=np.uint8)) for _ in range(400)]
    prints[300] = prints[10]                        # the opening's 10th second shown again at 5:00
    assert sm.find_hook(prints) == [(10, 300)]


def make_video(path):
    """6 s: 2 s of picture, a hard cut to another, a 1 s freeze, then more picture, with a tone throughout."""
    src = ("testsrc2=s=320x180:r=30:d=2[a];mandelbrot=s=320x180:r=30,trim=duration=2[b0];"
           "[b0]tpad=stop_mode=clone:stop_duration=1[b];testsrc2=s=320x180:r=30:d=1[c];"
           "[a][b][c]concat=n=3:v=1:a=0,format=yuv420p[v];sine=f=300:d=6[s]")
    subprocess.run([tool("ffmpeg"), "-v", "error", "-y", "-filter_complex", src, "-map", "[v]", "-map", "[s]",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", path], check=True)


def test_end_to_end_on_a_made_up_video(tmp_path, monkeypatch):
    path = str(tmp_path / "v.mp4")
    make_video(path)
    monkeypatch.setattr(sm, "speech_of", lambda audio: [])
    monkeypatch.setattr(sm, "music_of", lambda audio: np.zeros(int(audio.size / sm.RATE) + 2, np.float32))
    result = sm.measure(path, {"id": "test"}, say=lambda stage: None)
    kinds = [(e["kind"], e["t"]) for e in result["events"]]
    cuts = [t for k, t in kinds if k in ("cut", "jump cut", "game cut")]
    assert any(abs(t - 2.0) <= .1 for t in cuts), kinds
    freezes = [e for e in result["events"] if e["kind"] in ("freeze", "still screen")]
    assert any(abs(e["t"] - 4.0) <= .15 and e["end"] - e["t"] >= .8 for e in freezes), freezes
    assert result["tool"] == sm.VERSION and result["video"]["id"] == "test"


def test_spot_check_precision_counts_only_decided_events():
    import spotcheck
    rows = [{"kind": "zoom in", "verdict": v} for v in ("confirmed", "confirmed", "rejected", "undecided")]
    assert spotcheck.precision(rows) == {"zoom in": (2, 1, 1, .67)}
    assert spotcheck.precision([{"kind": "freeze", "verdict": "undecided"}]) == {"freeze": (0, 0, 1, None)}


def test_tables_come_from_files_and_unmeasured_creators_are_listed(tmp_path, monkeypatch):
    import json
    import build_tables
    import spotcheck
    research = tmp_path / "research"
    (research / "measurements" / "v3").mkdir(parents=True)
    summary = {"minutes": 10.0, "webcam": True, "shot_median_s": 7.1, "music_share": .2, "hook_seconds_reused": 0,
               "per_minute": {k: 0.0 for k in ("jump cut", "game cut", "cut", "snap zoom", "zoom ramp", "freeze",
                                               "still screen", "loud jump")},
               "pauses": {"median_s": .8, "p75_s": 2.9, "p95_s": 8.3, "over_2s_per_min": 4.07, "speech_share": .48}}
    summary["per_minute"]["jump cut"] = 2.21
    json.dump({"tool": "v3.0", "video": {"id": "abc", "creator": "Techno Gamerz", "title": "Gas station",
                                         "url": "u"}, "summary": summary, "events": []},
              open(research / "measurements" / "v3" / "Techno_Gamerz__abc.json", "w"))
    monkeypatch.setattr(build_tables, "RESEARCH", str(research))
    monkeypatch.setattr(build_tables, "OUT", str(research / "v3-results.md"))
    monkeypatch.setattr(spotcheck, "RECORDS", str(research / "spotchecks.json"))
    spotcheck.record("abc", 12.0, "jump cut", "confirmed", tool="v3.0")
    text = open(build_tables.build(), encoding="utf-8").read()
    row = next(line for line in text.splitlines() if line.startswith("| Techno Gamerz | [Gas station]"))
    assert "| 2.21 |" in row and "| 1/1 |" in row and "0.80 / 2.90 / 8.30" in row
    assert "Markiplier" in text.split("## Not studied yet")[1]


def test_contact_sheet_shows_three_frames_per_event(tmp_path):
    path = str(tmp_path / "v.mp4")
    make_video(path)
    out = sm.contact_sheet(path, [1.0, 3.0], str(tmp_path / "sheet.png"))
    img = cv2.imread(out)
    assert img.shape[:2] == (2 * 135, 3 * 240)
