# Tasks

Each group is one stage: it ships, it is tested, and the long video section still works after it.

## 1. Research measurements (v3) and creator profiles

- [x] 1.1 Write `scripts/research/stylemeter.py` and `measure_style_v3.py` (cuts and jump cuts at the video's own frame rate, snap zooms, optical-flow zoom ramps, freeze frames and still screens, slow-motion candidates, pause distribution, YAMNet "Music" share, hook flash-forward). Verified with `tests/test_measure_style.py`: a made-up video's cut and 1 s freeze are found within 0.15 s; a 4% zoom, a jump cut, a menu-versus-freeze case and the pause statistics are unit-tested
- [x] 1.2 Add contact-sheet spot checks that record confirmed, rejected or undecided per event (`scripts/research/spotcheck.py`, `docs/research/spotchecks.json`). The 16 v2 events are stored as records
- [ ] 1.3 After you approve the queue in `docs/research/reference-queue.json` (and pick videos for Scout, Dynamo Gaming, Payal Gaming, MortaL and CarryisLive), download at 360p and measure each. Verify every video has a measurement file or a recorded reason it could not be read
- [x] 1.4 Re-measure the 10 v2 videos with v3. `docs/research/v3-results.md` is rebuilt from the files by `scripts/research/build_tables.py`, with no hand-typed numbers
- [ ] 1.6 Zoom detector v3.1: an editor zoom on the game makes the HUD bigger while the webcam stays the same size, so test HUD-region scale separately from the game picture, and drop freeze detection unless it can tell loading screens and menus from freezes. Verify that precision of decided events reaches at least 60% on a fresh sample of 40 events judged by eye, or record that it does not
- [ ] 1.7 Sound effect classes and ducking: YAMNet's official class map is in `clipstudio/editor/` with its hash, and every class index the app uses is tested against it (done). Still to do: measure effect classes and music level under speech across the reference videos, and verify by listening checks on 10 events, which need you
- [x] 1.8 Judge jump cuts on one video of every creator (4 per video), exclude picks that are not gameplay, and rebuild `v3-results.md`. Every creator with a measured gameplay video has its cuts checked; rates are shown only for videos whose own check passed
- [ ] 1.5 Write per-creator profiles in `docs/research/creator-editing-research.md`, every number linked to a measurement file and every unmeasured item marked "not studied". Verify with a check script that every number in the profiles appears in a measurement file

## 2. Decision model, timeline basics and game identification

- [x] 2.1 Create `clipstudio/editor/model.py` (decisions, plan document, append-only history, undo and redo across reopen). Verify with `tests/test_editor_model.py`: apply, undo and redo of 50 random changes, then reload from disk, gives the same plan
- [x] 2.2 Convert v1 long video plans (`longform-plan-<sid>.json`) to decisions on open (`editor/convert.py`). Verified: the Phantom Blade plan converts to 14:33 kept, 46 parts, 6 ZOOM and 1 TRANSITION decisions. Converted decisions carry rule-set starting confidences, labelled as not measured
- [x] 2.3 Make the renderer read decisions (KEEP, CUT, ZOOM, TRANSITION) and keep the old output. Verified: for the converted Phantom Blade plan, `model.to_render` gives exactly the parts, zooms and static the v1 plan gave, so the render graph is the same; `tests/test_editor_profiles.py` makes a real video from an edited decision plan
- [x] 2.4 Add the inspector (timestamp, action, reason, confidence, context, signals), accept, reject, restore, and undo and redo buttons to `ui/longpage.py`. Verify with an offscreen UI test that rejects a cut, reopens the page and undoes it
- [x] 2.5 Create `clipstudio/editor/gameid.py` and `profiles/*.json` (battle royale, competitive shooter, survival-crafting, horror, open-world crime, story, souls-like, multiplayer party, racing, sports, simulator, MOBA, fighting, non-game, general; written by `scripts/make_profiles.py`), using the session game, the title and the screen signatures. Verify with tests for each evidence step and for a malformed profile file being skipped with its field named
- [x] 2.6 Evaluate a zero-shot image model for game identification on labelled frames from the reference videos. Done on 192 frames checked by eye (CLIP ViT-B/32, 8-bit): 15% naming the game, 52% at best for the category, 62% when taught from other videos. Not adopted (bar: 90%). Recorded in `docs/ai-editor/evaluations.md`
- [x] 2.7 Add a source-hash test covering plan, edit, undo and render (`tests/test_editor_profiles.py`). It passes. The preview only opens the file for reading through Qt's player, so it is not in the test

## 3. Multimodal event track

- [x] 3.1 Create `clipstudio/editor/signals.py`: speech, teammates, YAMNet sounds, loudness, screen reads, game events, chat, still screens, webcam movement and scene changes in one event track, in 10-minute chunks cached per analyzer version and inputs. Verified by `tests/test_editor_signals.py` (a cancelled build resumes from cached chunks; a new version or new inputs redo only that analyzer); built for the Phantom Blade stream in 33 s
- [ ] 3.2 Transcribe speech regions across the whole stream, interest-ordered and cached per chunk. Built and run (`editor/words.py`, 289 s of talk read in 5 min 12 s, 100% of the talk now has words). Still to verify: word times within 0.3 s on a 2-minute Hinglish excerpt hand-timed by you
- [x] 3.3 Add still screens (menus, maps, loading, black) and webcam movement from the reader copy; death screens and boss bars come from screen.py. Checked by eye on the Phantom Blade stream: still screens 12 of 12, webcam movement 5 of 6 decided (`docs/ai-editor/evaluations.md`)
- [x] 3.4 Add scene changes with FFmpeg `scdet` on the reader copy. Checked by eye on 20 sampled changes (not 100): 17 of 19 decided real, 89%, above the 80% bar, so PySceneDetect is not added. Recheck on a second game before stage 4 relies on it
- [ ] 3.5 Add footsteps and sudden game stings (YAMNet classes) for horror profiles. Built (`signals.Ambience`: footsteps, creak, door, thump or bang, breathing, heartbeat, growl, scary music, whoosh, sound effect, picked by name from the official class map). Checked by eye: 8 of 8 footsteps moments show walking. Still to verify by ear, which needs you
- [ ] 3.6 Use a separate voice-chat track as the teammates lane when present (done: `signals.Team`, tested on a made-up two-track file), and evaluate Pyannote behind a setting (waits on you: it needs a Hugging Face token and accepting a gated model's terms)

## 4. Context-aware scoring and cutting decisions

- [x] 4.1 Create `clipstudio/editor/scoring.py` with build-up and reaction windows per profile and the two-family rule (loudness and YAMNet game sounds are one family; talk counts as a reaction only when it starts within 2 s after the moment). Verified by `tests/test_editor_decide.py`: a loud noise alone makes no highlight, a kill keeps its build-up
- [x] 4.2 Create `clipstudio/editor/decide.py` with KEEP, CUT, SHORTEN, COMPRESS and MONTAGE decisions from profile fields (`quiet_play`, `suspense`, `whole_dialogue`), cuts never inside a word and, in dialogue profiles, never inside a sentence. Verified by fixture tests for horror suspense, Minecraft montage, battle-royale speed-ups, story dialogue, menus and target length; run on the Phantom Blade stream (`docs/ai-editor/evaluations.md`)
- [ ] 4.3 Golden check: `clipstudio/editor/golden.py`, `scripts/golden_check.py` and a blind marking mode in the long video section (Golden excerpt: the plan hidden, G to keep, Save, Score the planners) are built and tested. Waiting on you: three excerpts marked in the app. Until they show the context-aware planner agrees at least as well, the classic planner stays the default
- [x] 4.4 Preview COMPRESS at speed and MONTAGE piece by piece in the timeline, and render COMPRESS with `setpts` and `atempo`. Verified by an offscreen UI test (playback rate 4x in a sped-up stretch, back to 1x when Play the edit is off; montage gaps skipped) and a render-graph test

## 5. Story beats and hook

- [ ] 5.1 Create `clipstudio/editor/story.py` (blocks, beat labels, climax, resolution, context and objective phrases per profile). Verify with fixture tests: exactly one climax, resolution after it, context before the first challenge
- [ ] 5.2 Add the hook (5–30 s from the climax or the top moment, with the full scene kept in place) and a target length within 10% that keeps the climax and resolution. Verify with tests on a 3-hour fixture track
- [ ] 5.3 Add a beats lane to the timeline and chapters from beats. Verify with a UI test and the chapters text
- [ ] 5.4 Add the optional Gemini beat review (opt-in, 240p frames every 10 s and transcript excerpts, `origin: ai`). Verify with a mocked API test that nothing is sent when it is off

## 6. Effects

- [ ] 6.1 Add `xfade`, `tpad`, `atempo`, `sidechaincompress` and `ass` to `render.FILTERS` and check them against the shipped LGPL FFmpeg in `scripts/smoke.py`. Verify that the smoke test passes and fails when a filter is removed
- [ ] 6.2 Create `clipstudio/editor/fx.py` (triggers, budgets, minimum gaps, game zooms with the webcam kept). Verify with budget and trigger tests
- [ ] 6.3 Render SLOW MOTION, FREEZE FRAME, shake and TRANSITION. Verify each on a 20-second `testsrc` render for duration and under 40 ms audio–video drift
- [ ] 6.4 Add CAPTION decisions for important lines and reactions, rendered in 16:9 with the existing caption styles. Verify with a render test and a UI captions lane
- [ ] 6.5 Add SOUND EFFECT and MUSIC from the user's folders with ducking, and list the files used beside the video. Verify music is at least 10 dB lower during speech in a test render

## 7. Style mixer and presets

- [ ] 7.1 Create `clipstudio/editor/style.py` (the eleven dials, the measurement-to-dial rule, presets with their source videos, weighted mixing, saved mixes). Verify that a creator without measurements has no preset and that a 70/30 mix averages correctly
- [ ] 7.2 Add the style panel to the long video section, with "Inspired by … measured editing" labels and the evidence list. Verify with a UI test
- [ ] 7.3 Document the dials and presets in `docs/ai-editor/styles.md` from the generated preset data

## 8. Learning from corrections

- [ ] 8.1 Create `clipstudio/editor/learn.py` (per user, category, action and trigger counts, bounded threshold shifts, reset). Verify that rejecting loud-sound zooms in horror lowers them on the next plan and that the decisions name the adjustment
- [ ] 8.2 Add "Review doubtful decisions" (step through those under the threshold) and "Reset what was learned" to the timeline. Verify with UI tests

## 9. Render reuse and long-stream integration

- [ ] 9.1 Cache rendered groups by decision hash, and re-render only changed groups. Verify that removing one zoom re-renders one group
- [ ] 9.2 Run end to end on the Phantom Blade stream and one GTA or horror stream of yours. Record planning time, render time, memory and the golden-plan scores in `docs/ai-editor/evaluations.md`

## Workflow follow-up

- Review the finished stages with the golden plans before turning each stage's setting on by default.
- Archive the change with `openspec archive add-ai-gaming-editor` once all groups are done and accepted.
