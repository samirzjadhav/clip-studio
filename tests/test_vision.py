"""Visual reads and the story pass: only what a model actually returned, and silence is not cut on pixels alone."""
import numpy as np

from clipstudio.editor import decide, profiles, scoring, story, vision

PROFILES = profiles.load_all([profiles.BUILT_IN])[0]


def ev(kind, start, end, confidence=.9, **data):
    from clipstudio.editor import signals
    return dict(signals.event(kind, start, end, confidence, "test", **data), id=kind + str(start))


def test_no_key_reads_nothing_and_invents_nothing():
    called = []
    found = vision.read_chunk("missing.mp4", 0, 90, key="", ask=lambda *a: called.append(a))
    assert called == []
    assert found[0]["data"]["status"] == "incomplete"
    assert found[0]["data"]["visual"] == "" and found[0]["data"]["measured"] is False


def test_a_picture_jump_is_sampled_as_well_as_the_regular_grid():
    motion = np.zeros(90)
    motion[40] = 50
    times = vision.pick_times(0, 90, motion, step=30)
    assert 0 in times and any(abs(t - 40) < 1 for t in times)
    assert len(times) <= 12


def test_an_unreadable_answer_stays_uncertain():
    item = vision.observation(0, 30, {"role": "cinematic"})
    assert item["data"]["status"] == "uncertain"
    assert item["data"]["measured"] is False


def test_a_locked_camera_conversation_is_kept_and_a_loud_noise_is_not_the_highlight():
    from clipstudio.editor import signals
    lanes = {"motion": [1.0] * 200, "newness": [2.0] * 200}
    idle = [dict(signals.event("idle", 30, 150, .7, "picture", looks="almost nothing changes"), id="idle")]
    watch = ev("watch", 30, 150, .92, status="complete", role="cinematic", measured=True,
               visual="Two characters talk while the camera stays still",
               gameplay="The player is in a story scene", story="This scene sets up the boss",
               visual_score=.7, gameplay_score=.8, story_score=.9, entertainment_score=.4)
    doc = decide.plan([ev("speech", 0, 10), watch] + idle, 200, PROFILES["souls-like"], lanes=lanes)
    kept = next(d for d in doc["decisions"] if d["action"] in ("KEEP", "CUT") and d["start"] <= 80 < d["end"])
    assert kept["action"] == "KEEP"
    assert kept["visual"].startswith("Two characters") and kept["analysis"] == "complete"
    assert kept["gameplay"].startswith("The player") and kept["confidence"] == .92
    assert scoring.highlights([ev("loud jump", 80, 81, .3)], PROFILES["souls-like"]) == []
    assert scoring.highlights([watch], PROFILES["souls-like"])[0]["anchor"] == "watch"


def test_a_story_beat_keeps_a_stretch_a_later_scene_needs():
    lanes = {"motion": [1.0] * 200, "newness": [2.0] * 200}
    watch = ev("watch", 40, 100, .8, status="complete", role="idle", measured=True,
               visual="The player stands still", gameplay_score=.1, visual_score=.1, story_score=.2,
               entertainment_score=.1)
    beats = {"status": "complete", "summary": "A quiet talk, then a boss.",
             "beats": [{"start": 40, "end": 100, "label": "setup", "keep": True, "confidence": .77,
                        "why": "The later boss does not make sense without this"}]}
    doc = decide.plan([watch], 200, PROFILES["souls-like"], lanes=lanes, story=beats)
    kept = next(d for d in doc["decisions"] if d["start"] <= 60 < d["end"] and d["action"] in ("KEEP", "CUT"))
    assert kept["action"] == "KEEP" and kept["beat"] == "setup" and kept["origin"] == "vision:story"
    assert doc["story_status"] == "complete"


def test_the_story_pass_does_not_invent_a_plot_without_notes():
    assert story.assemble([], key="k")["status"] == "incomplete"
    sent = []

    def ask(key, images, text):
        sent.append(text)
        return '{"summary": "A boss fight.", "beats": [{"start": 0, "end": 10, "label": "climax", "why": "The boss falls", "keep": true, "confidence": 0.8}]}'

    notes = [ev("watch", 0, 10, .9, status="complete", role="boss", summary="The boss falls", measured=True,
                visual="The boss falls")]
    made = story.assemble(notes, key="k", ask=ask)
    assert made["status"] == "complete" and made["beats"][0]["label"] == "climax"
    assert "boss" in sent[0].lower()
