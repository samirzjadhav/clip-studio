"""Dead air comes out, and what matters in the game stays, by genre."""
import numpy as np

from clipstudio import edit, tighten


def clip(events=()):
    return {"start": 100.0, "end": 140.0, "peak": 120.0, "edit": {}, "events": list(events)}


def said(*spans):
    return [{"w": "word", "s": a, "e": b} for a, b in spans]


WORDS = said((101, 104), (112, 115), (126, 130), (136, 139))    # silent 104-112, 115-126, 130-136


def test_silence_goes_with_a_little_breath_kept_on_each_side():
    cuts = tighten.cuts_for(clip(), WORDS, "sim")
    assert cuts == [[104.45, 111.6], [115.45, 125.6], [130.45, 135.6]]
    assert edit.length(dict(clip(), edit={"cuts": cuts})) >= tighten.MIN_KEEP


def test_gunfire_in_a_shooter_is_never_dead_air():
    lanes = {"gun": np.zeros(200)}
    lanes["gun"][118:122] = .8                                   # a firefight in the middle of the long pause
    cuts = tighten.cuts_for(clip(), WORDS, "shooter", lanes)
    assert not any(a < 121 and b > 118 for a, b in cuts)
    assert any(a < 117 for a, b in cuts)                         # the quiet before it still goes
    assert any(abs(a - 104.45) < .01 for a, b in cuts)


def test_a_boss_fight_on_screen_stays_in_a_souls_like_and_a_kill_stays_anywhere():
    t = np.arange(0, 200, .5)
    screens = {"times": t, "dark": np.full(t.size, 60.0), "red": np.zeros(t.size), "top": np.full(t.size, .1),
               "bottom": np.full(t.size, .1)}
    screens["top"][(t >= 114) & (t <= 128)] = .3                 # the boss bar is up
    cuts = tighten.cuts_for(clip(), WORDS, "souls", screens=screens)
    assert not any(a < 128 and b > 114 for a, b in cuts)
    kill = tighten.cuts_for(clip([{"t": 108.0, "kind": "kill"}]), WORDS, "sim")
    assert not any(a < 110 and b > 105 for a, b in kill)


def test_horror_keeps_its_build_up_and_the_clip_never_gets_too_short():
    short_pauses = said((101, 104), (106.5, 115), (117, 126), (128.5, 139))     # 2.5 s pauses
    assert tighten.cuts_for(clip(), short_pauses, "horror") == []
    assert tighten.cuts_for(clip(), short_pauses, "sim") != []
    nearly_silent = said((101, 102))
    cuts = tighten.cuts_for(clip(), nearly_silent, "sim")
    assert edit.length(dict(clip(), edit={"cuts": cuts})) >= tighten.MIN_KEEP


def test_genres_for_the_cutting():
    assert tighten.genre("valorant") == "shooter" and tighten.genre("phantomblade") == "souls"
    assert tighten.genre("ets2") == "sim" and tighten.genre("phasmo") == "horror"


def test_the_fight_before_a_death_stays_even_when_it_sounds_like_nothing():
    death = clip([{"t": 128.0, "kind": "death"}])
    cuts = tighten.cuts_for(death, WORDS, "souls")
    assert not any(a < 131 and b > 118 for a, b in cuts)        # 118-131: the fight and the death screen


def test_silent_action_on_screen_is_never_dead_air():
    clip = {"start": 100.0, "end": 160.0, "events": [], "edit": {}}
    words = [{"w": w, "s": a, "e": a + 2} for w, a in (("chalo", 101), ("ruko", 112), ("dekho", 140),
                                                         ("bhai", 155))]       # a silence from 114 to 140
    blind = tighten.cuts_for(clip, words, "souls")
    assert blind and any(a < 130 < b for a, b in blind)                 # by speech alone the middle goes
    motion = np.full(300, 12.0)
    newness = np.full(300, 10.0)
    motion[118:138] = 45.0                                              # a silent fight on screen
    seeing = tighten.cuts_for(clip, words, "souls", picture={"motion": motion, "newness": newness})
    assert not any(a < 130 < b for a, b in seeing)
