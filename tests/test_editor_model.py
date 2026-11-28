"""Edit decisions: changes, undo and redo that survive a restart, restore, split, and old plans converted."""
import json
import random

from clipstudio import longform
from clipstudio.editor import convert, model


def small_doc():
    doc = {"version": model.VERSION, "duration": 100.0, "decisions": [], "next_id": 1, "chapters": []}
    plan = model.Plan(doc)
    for i, (a, b, action) in enumerate(((0, 20, "CUT"), (20, 50, "KEEP"), (50, 70, "CUT"), (70, 100, "KEEP"))):
        doc["decisions"].append(model.decision(plan.new_id(), a, b, action, "why %d" % i, .7))
    doc["decisions"].append(model.decision(plan.new_id(), 30, 31.5, "ZOOM", "Kill", .85, params={"zoom": 1.2}))
    return doc


def snapshot(plan):
    return json.dumps(sorted(plan.decisions, key=lambda d: d["id"]), sort_keys=True)


def random_change(plan, rng):
    d = rng.choice(plan.decisions)
    pick = rng.randrange(5)
    if pick == 0:
        plan.toggle(d["id"])
    elif pick == 1:
        plan.restore(d["id"])
    elif pick == 2:
        plan.split(rng.uniform(0, 100))
    elif pick == 3:
        plan.add("ZOOM", rng.uniform(0, 99), rng.uniform(0, 99) + 1, "Added by you")
    else:
        plan.set(d["id"], reason="note %d" % rng.randrange(1000))


def test_fifty_changes_undo_and_redo_across_a_restart(own_data_folder):
    rng = random.Random(7)
    plan = model.create(1, small_doc())
    states = [snapshot(plan)]
    for _ in range(50):
        before = len(plan.done)
        random_change(plan, rng)
        if len(plan.done) > before:
            states.append(snapshot(plan))
    steps = len(states) - 1
    assert steps >= 40
    for i in range(steps // 2):
        plan.undo()
    assert snapshot(plan) == states[steps - steps // 2]
    reopened = model.load(1)                             # closed and opened again: the history is still there
    assert snapshot(reopened) == snapshot(plan)
    while reopened.undo():
        pass
    assert snapshot(reopened) == states[0]
    while reopened.redo():
        pass
    assert snapshot(reopened) == states[-1]
    assert snapshot(model.load(1)) == states[-1]


def test_a_new_change_after_undo_drops_the_redo(own_data_folder):
    plan = model.create(2, small_doc())
    plan.toggle("d1")
    plan.undo()
    plan.toggle("d2")
    assert plan.redo() is None and model.load(2).redo() is None


def test_rejecting_flips_what_is_in_the_video_and_restore_brings_it_back(own_data_folder):
    plan = model.create(3, small_doc())
    assert model.to_render(plan)["parts"] == [(20.0, 50.0), (70.0, 100.0)]
    plan.reject("d3")                                    # a rejected cut keeps its stretch: 20 to 100 in one part
    assert model.to_render(plan)["parts"] == [(20.0, 100.0)]
    plan.reject("d5")                                    # the zoom is off
    assert model.to_render(plan)["zooms"] == []
    plan.restore_all()
    assert model.to_render(plan)["parts"] == [(20.0, 50.0), (70.0, 100.0)] and model.to_render(plan)["zooms"]
    assert model.summary(plan)["changed"] == 0


def test_split_keeps_half_and_undo_puts_the_part_back_whole(own_data_folder):
    plan = model.create(4, small_doc())
    second = plan.split(40.0)
    plan.reject(second)
    assert model.to_render(plan)["parts"] == [(20.0, 40.0), (70.0, 100.0)]
    assert plan.split(40.1) is None                      # too close to an edge
    plan.undo()
    plan.undo()
    assert plan.get(second) is None and plan.get("d2")["end"] == 50.0 and plan.get("d2")["proposed"]["end"] == 50.0


def test_user_decisions_have_no_confidence_and_go_on_restore_all(own_data_folder):
    plan = model.create(5, small_doc())
    did = plan.add("ZOOM", 80, 81.5, "Added by you")
    d = plan.get(did)
    assert d["origin"] == "user" and d["confidence"] is None and d["state"] == "accepted"
    plan.restore_all()
    assert plan.get(did) is None


def test_a_broken_history_line_is_skipped(own_data_folder):
    plan = model.create(6, small_doc())
    plan.toggle("d1")
    with open(model.history_path(6), "a") as f:
        f.write('{"do": [{"op": "set", "id": "d1"')         # cut short by a crash
    assert model.load(6).undo() is not None


def v1_edit():
    spoken = [(10, 20), (100, 130), (300, 320)]
    made = longform.plan(400, "souls", spoken, events=[{"t": 115.0, "kind": "death"}])
    edit = longform.editable(made, 400, "souls", "genre", 15)
    return made, edit


def test_old_plans_convert_to_the_same_video():
    made, edit = v1_edit()
    edit["segments"][1]["keep"] = not edit["segments"][1]["keep"]      # one part the user flipped
    edit["zooms"][0]["on"] = False
    longform.add_zoom(edit, 12.0)
    plan = model.Plan(convert.from_v1(edit, "phantomblade"))
    assert model.to_render(plan) == {**longform.from_edit(edit),
                                     "chapters": [tuple(c) for c in edit["chapters"]]}
    flipped = plan.timeline()[1]
    assert flipped["state"] == "rejected" and flipped["proposed"]["action"] == flipped["action"]
    zooms = plan.effects("ZOOM")
    assert [z["origin"] for z in zooms] == ["user", convert.ORIGIN] and zooms[0]["confidence"] is None
    assert all(0 <= d["confidence"] <= 1 for d in plan.decisions if d["origin"] != "user")
    assert plan.effects("TRANSITION")[0]["params"]["style"] == "static"


def test_rule_confidences_rank_events_above_loudness():
    assert convert.keep_confidence("Death + Talking") > convert.keep_confidence("Talking") > \
        convert.keep_confidence("Loud moment")
    assert convert.zoom_confidence("Boss down") > convert.zoom_confidence("Sudden loud moment")
    assert convert.cut_confidence("Dead air: no talking or action") > convert.cut_confidence("Trimmed for length (x)")


def test_the_view_matches_the_old_shape():
    made, edit = v1_edit()
    edit["segments"][1]["keep"] = not edit["segments"][1]["keep"]
    v = convert.view(model.Plan(convert.from_v1(edit)))
    assert [(s["a"], s["b"], s["keep"], s["auto"]) for s in v["segments"]] == \
        [(s["a"], s["b"], s["keep"], s["auto"]) for s in edit["segments"]]
    assert longform.edit_summary(v)["changed"] == 1

