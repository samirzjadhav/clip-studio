# Evaluations

Each entry: what was tested, on what, the result, and the decision. Raw results are reproducible with the scripts
named.

## 2.6 Game identification from frames with a zero-shot image model (2026-11-23)

**Question.** Can an image model tell which game, or at least which category of game, a stream frame shows? It
would be step 4 of game identification (design D6), used when the title and the stream's set game say nothing.
The bar was 90% top-1 accuracy.

**Model.** CLIP ViT-B/32, 8-bit ONNX (`Xenova/clip-vit-base-patch32`, revision `6b7c5237`,
`vision_model_quantized.onnx` and `text_model_quantized.onnx`, 156 MB). This is the version the app would ship, run
on CPU with onnxruntime, which the app already uses. Downloaded with your approval to
`<app data>/models/clip-vit-b32/`.

**Frames.** 10 games from the reference videos, using only videos whose game is certain: Phantom Blade Zero (2
videos), GTA VI (3), GTA V (2), Minecraft (4), BGMI (3), Delta Force (2), Granny (3), Arma 3 (2), Roblox (2) and
Free Fire (1). For each game, 26 frames were spread evenly from 10% to 90% through its videos and every frame was
checked by eye. 35 were rejected as not gameplay (full-screen webcam, menus, maps, black), listed with reasons in
`docs/research/gameid-labels.json`. The first 20 kept frames per game were scored: 192 frames, because Delta Force
had only 13 gameplay frames and Roblox 19. Frames still include webcam overlays and editor captions, as real streams
do. Frames: `E:\ClipStudio research\gameid-frames` (not in the repo).

**Results.**

| Method | Accuracy | Script |
|---|---|---|
| Name the game, from all 105 games in Clip Studio's catalogue plus the test games it lacks | **15%** (29 of 192) | `scripts/research/eval_gameid_clip.py run` |
| The category of the game it named | **46%** | `scripts/research/eval_gameid_categories.py` |
| Asked for the category directly (13 category descriptions) | **52%** | same |
| Taught each game from frames of its other videos, tested on a video it had not seen (nearest average; Free Fire left out, one video only; all 197 kept frames) | **62%** | run inline on 2026-11-23, same frames and model |

Per game, naming the game: Minecraft 20 of 20; everything else 0–5 of 20. The model confuses look-alikes: Free Fire
as PUBG (10) or Fortnite (5), GTA V as GTA Vice City (7), Phantom Blade Zero as Ghost of Tsushima (8), Granny as Max
Payne (8), BGMI as Fortnite (6) or PUBG (4). Taught from other videos: Minecraft 20 of 21, Granny 21 of 24, Phantom
Blade 17 of 22, GTA VI 18 of 24, but BGMI 6 of 25 (two creators' HUDs differ) and GTA V 10 of 25.

**Decision.** Not adopted: every method is far below 90%. Game identification stays as built in stage 2: the
stream's set game, the title, games named in user profiles, and the screen hint. Below 60% confidence it asks you.
For your own streams the title and set game already name the game (the Phantom Blade stream: "the game set for this
stream", 95%).

**Not tested.** A larger model (ViT-L/14, about 1.7 GB), cropping the webcam and HUD out before classifying, and
teaching from many more frames of your own streams. The 62% result suggests the last is the most promising. It would
only matter for streams whose title and set game say nothing.

**The downloaded files** (156 MB) are not used by the app. They can be deleted, or kept if one of the untested
options is tried later.

## 3.1–3.4 The event track on a real stream (2026-11-23)

**Stream.** "I waited For this WHOLE YEAR… PHANTOM BLADE (Pt-1)", 69 minutes, session 1. The track was built by
`main.py --worker events 1` in **33 seconds** (cached chunks reused after that): 964 events. 353 talk, 185
silences, 132 webcam movement, 106 scene changes, 71 loud jumps, 55 "explosion" and 38 "gunfire" (YAMNet's names;
in a sword game these are clashes, and the inspector says they are YAMNet labels), 12 still screens, 8 boss bars,
2 kills (boss down), 1 death, 1 death screen.

**Checked by eye** (contact sheets, three frames per event, from the stream's 360p reader copy):

| Detector | Checked | Confirmed | Rejected | Undecided | Precision of decided | Notes |
|---|---|---|---|---|---|---|
| Still screen (menu, map, loading, black) | all 12 | 12 | 0 | 0 | 100% | its "black or loading" vs "menu or map" label was right on 11 of 12 (one dark menu called black) |
| Webcam movement | 10 sampled | 5 | 1 | 4 | 83% | the rejected one is the "Starting soon" screen (no webcam yet); movement is not the same as a reaction, so it stays weak (0.4) |
| Scene change (FFmpeg scdet, threshold 10, 10 fps) | 20 sampled | 17 | 2 | 1 | 89% | misses: a title screen fading in, a caption over still clouds. Mostly cutscene shot changes and menu/map switches |
| Death screen | not re-checked | | | | | measured when screen.py was built: all 14 found on a Phantom Blade stream, no false ones (screen.py docstring) |

**Decision on scene changes (task 3.4).** scdet's 89% is above the 80% bar, so PySceneDetect is not added. The
sample was 20 events, not the 100 the task named; the decision should be rechecked on a second game before stage 4
leans on scene changes.

## 3.2 Every word across the stream (2026-11-23)

Built (`clipstudio/editor/words.py`, job `words`, the "Read all talk" button). On the same stream: 15.4 minutes of
talk in 69 minutes. 76% already had words from clip captions; the remaining **289 seconds of talk were read in 5
minutes 12 seconds** with the Hinglish model on this PC, about real time, so 100% of the talk now has words. A
fresh stream with no clip captions would take about as long as its talking.

**Not verified yet:** the task's check is word times within 0.3 s on a hand-timed 2-minute Hinglish excerpt. Timing
words by hand needs someone listening; it waits for you to time a 2-minute excerpt of one of your streams.

## 3.6 Teammates (2026-11-23)

A recording with a second audio track (OBS recording voice chat on its own track) now gives "teammate talk" events
from that track (tested on a made-up two-track file). Your downloaded streams have one track, so nothing changes for
them. Pyannote speaker separation was **not evaluated**: it needs a Hugging Face account token and accepting a gated
model's terms, which only you can do.

## 3.5 Footsteps, creaks and scary music (2026-11-23)

**Class map.** YAMNet's official `yamnet_class_map.csv` (tensorflow/models, Apache 2.0) was downloaded with your
approval and is kept in `clipstudio/editor/` with its SHA-256. Every class number the app already used checks out
against it (laughter 13, 15–18; shouts and screams 6–9, 11; cheering 61–62; explosion 420; gunfire 421–425; music
132), and a test now holds them to their names.

**What these classes do on real stream audio.** Scored per second on two horror reference videos (Live Insaan:
Backrooms, 30 min; Granny 3, 42 min), with the streamer talking over the game: footsteps above 0.2 for 18 seconds
and 1 second, scary music never above 0.02, creak, thump, bang, door and knock a few seconds at most. So in a mixed
stream they fire rarely. Threshold 0.2, at least 1 second; confidence is YAMNet's own score.

**Checked.** By eye only: all 8 "footsteps" moments sampled in the Backrooms video show the player walking down a
corridor, which fits but does not prove the sound. **Not checked by ear**: every event carries `checked: not by
ear`. On the Phantom Blade stream the analyzer adds 72 door, 65 thump or bang, 25 breathing, 14 whoosh, 9 footsteps,
3 creak, 1 scary music and 1 heartbeat. In a sword-fighting game "door" and "thump" are likely fight sounds.

**What this means for horror editing.** Suspense should rest on what is reliable, silences with no talk (speech
detection) and still screens, with these classes as extra hints only.

## 4 The context-aware planner on a real stream (2026-11-23)

Run on the Phantom Blade stream (souls-like profile, identified from the game set for the stream), without saving
over the plan you had:

| | Classic planner | Context-aware planner |
|---|---|---|
| Video when keeping every good part | 32.6 min, 147 parts | 31.7 min |
| With "About 15 minutes" | 14.6 min (the video already made) | 14.8 min |
| Highlights | none named (talk, loud seconds, events) | 7: 2 boss kills and the death (each with its build-up), and 4 loud moments with webcam movement or talk right after |

**A rule changed after looking at real output.** The first version found 10 highlights; 7 were "loud moment +
gunfire/explosion". In a sword game those YAMNet classes are loud clashes, and loudness and YAMNet sounds come from
the same audio, so they were not independent evidence. Now they count as one family ("game audio"), and talk counts
as a reaction only when it starts within 2 seconds after the moment. That left the 7 above.

**The 4 non-event highlights, checked by eye** (3 frames each, sound not heard): 190 s a dramatic cutscene with
lightning, 2547 s and 2964 s fights with sparks and blood, 1679 s nothing visible (a character standing in a forest).
No clear reaction on the webcam in any of them. These are starting rules; the golden excerpts decide.

**Golden check (task 4.3).** `scripts/golden_check.py` scores both planners against golden excerpts in
`docs/ai-editor/golden/` (format in `clipstudio/editor/golden.py`). There are none yet, so the context-aware
planner stays an option ("Context-aware (new, being tested)") and the classic planner stays the default.

## Seeing as well as hearing: silence judged by the picture (2026-11-24)

**Why loudness was deciding.** Three places picked by sound alone. The Shorts clip finder
(`detect.score_moments`) scores loudness z-scores, rises, voice and chat, and nothing from the picture. The classic
long video planner (`longform.interest`) keeps loud seconds, zooms on "sudden loud moments", and cuts everything
without talk, events or loudness as dead air. The context-aware planner cut every quiet stretch the game's profile
did not speed up or montage. Nothing measured what happens on screen beyond menus, death screens and boss bars.

**What changed.** The picture reader (event track, version 2) now measures per second the game picture's motion
and how new it looks against the 4–20 seconds before, and marks action, new views, idle and sudden changes. The
context-aware planner judges every quiet stretch by it: meaningful (kept), dead (idle or a menu or loading screen:
removed), repetitive (sped up or montaged by profile), or unsure (kept, marked for review). Silence alone removes
nothing. Loudness no longer starts a highlight, and is one small share of one of the nine parts of the moment score.
The context-aware planner is now the default; the classic planner stays selectable.

**Checked by eye on the Phantom Blade stream:**

| What | Checked | Result |
|---|---|---|
| Idle | 8 sampled | 8 idle (title menu, a tutorial pop-up, the character standing still) |
| Action (fast motion) | 8 sampled | 8 running or fighting |
| New views | 8 sampled | 8 something new: 4 exploring, 2 fights or cutscene shots, 2 the intro and outro cards |
| Sudden changes | 10 sampled | 1 a sword slash, 1 a dramatic scene; the rest scene cuts, menus, title cards. Weak evidence only, never a highlight on its own |
| "No HUD = cutscene" | 12 sampled | 3 cutscenes, 9 ordinary play (the game hides its HUD outside fights): not used |
| Unsure stretches | 8 sampled | 3 fights, 3 ordinary play, 1 "Starting soon" card, 1 a paused tutorial. Led to the next rule |

**Picture and sound together.** Sword fights moved less than the fast-motion mark, so 3 of 8 unsure stretches were
fights. Now moderate movement with game sounds around it (clashes, bangs, whooshes) counts as silent gameplay.

**The plan on the stream** (69.4 min):

| | Classic | Context-aware, before | Context-aware, now |
|---|---|---|---|
| Keeping every good part | 32.6 min | 31.7 min | 65.7 min: 31.2 talk and highlights, 20.8 meaningful silent play, 6.1 short gaps kept for continuity, 7.6 unsure (33 to review); 3.6 min removed as dead (idle, loading) |
| About 15 minutes | 14.6 min | 14.8 min | 15.0 min: unsure and continuity go first, then the lowest-scoring parts; highlights stay |

Keeping every good part now keeps nearly the whole stream, because quiet play is mostly not dead in this game. The
length setting is the way to a tighter video, and the 33 unsure parts are the ones to review.

**Tests:** `tests/test_editor_decide.py` covers silent Minecraft building (montage, never a cut), horror suspense
with and without a scream, a silent PUBG approach and fight, a funny silent moment, a silent cutscene, a loud but
meaningless moment (removed, and scored below a quiet important one), idle footage (removed with its reason), quiet
with no picture read (kept for review), and a fight heard and seen together.

**Not changed yet:** the Shorts clip finder still picks moments by sound and chat only.

## Shorts: the clip finder and dead-air cut see the picture (2026-11-24)

Analysis now measures the game picture's motion and newness (the long video planner's measures; 17.5 s for the
69-minute Phantom Blade stream, identical numbers) and saves them with the stream's signals.

**Picking Shorts moments** (`detect.score_moments`). Three weightings were tried on the Phantom Blade stream and the
differing picks checked by eye:

| Weighting | Top 12 changed | What the changed picks showed |
|---|---|---|
| Movement and newness added strongly, loudness at 0.6 | 9 of 12 | gained 2 cutscene fights, but 3 forest walks and the intro card; lost 2 real fights and a shout |
| Newness lighter, loudness full when the picture is busy | 7 of 12 | still the walks and the intro card; the fights still lost |
| **Kept:** movement adds a little (0.3), newness nothing, loudness 0.3 over an idle picture, 0.8 over an ordinary one, full over a busy one | 4 of 12 | gained a cutscene fight, a fight with sparks, a cutscene sword clash and a climb; dropped an armour close-up with nothing happening, a standing shot before a fade, and a near-black loading screen |

Walking through dense foliage moves the picture as much as fighting, so for Shorts the picture mainly takes away
(loud but idle) and confirms (loud and busy) rather than picking on its own. Each pick's reasons now say "Lots
happening on screen" or "Loud, though the picture was calm".

**Dead air inside a Short** (`tighten.py`): seconds with action or new views on screen are protected from the
dead-air cut even when nobody talks (test: a silent fight in the middle of a clip is no longer cut). Streams analysed
before this use the long video section's event track for the picture when it exists.

**Not re-run:** the Phantom Blade stream's Shorts were not re-analysed, so its existing clips are unchanged; a new
analysis of any stream uses the picture.
