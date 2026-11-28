# Design

## Context

See proposal.md for why. What exists today and is reused:

| Need | Already in the repo | State |
|---|---|---|
| Word-level speech | `transcribe.py` (faster-whisper large-v3-turbo, local Hinglish model, Roman script), `aicaption.py` (Gemini, user key), `groqcaption.py` (Groq Whisper, user key) | works on clip windows; never run over a whole stream |
| Voice activity | `longform.speech` (Silero VAD from faster-whisper), cached per stream in `longform-speech-<sid>.json` | works on whole streams: the 69-minute Phantom Blade stream planned in 11 s including voice detection |
| Reaction and game sound lanes | `sound.py` YAMNet Tagger: laugh, gun, boom, shout, cheer per second, stored in `signals/s<sid>.npz` | works |
| Loudness | per-second loudness in the same npz | works |
| Picture | `screen.py` (2 fps 192×108 reads: death screens, boss bars, attempts and fights), `hud.py` (Valorant HUD templates), `facefind.py` (webcam box), reader copy (360p H.264) from `fetch.py` | works; genre-specific |
| Game | `games.py` catalogue, `guess()` from the title, genres (souls, story, horror, sandbox, racing, sports) | title-only identification |
| Moments | `detect.py` (moments for Shorts), `tighten.py` (genre dead-air rules) | Shorts-oriented |
| Long video | `longform.py` plan (kept/cut with reasons, zooms, static, chapters), editable plan JSON, grouped render with trims, punch zooms, clean webcam overlay, static, concat; `ui/longpage.py` section | works, made the 14:33 Phantom Blade video |
| Background jobs | `worker.py` subprocess jobs, `ui/jobs.py` queue, pause, cancel, process-group kill | works |

Constraints: Windows desktop app, many users on CPU only. The shipped FFmpeg is the BtbN LGPL build, and every
filter must be listed in `render.FILTERS` and pass the release smoke test. Streams run 1–4 hours. Hinglish speech
plays over loud game audio. All processing is local unless the user turns on a cloud key.

## Goals / Non-Goals

**Goals:**
- One decision model that every analyzer feeds and the timeline, learning and renderer all read.
- Each stage ships and is tested on its own; the long video keeps working after every stage.
- Deterministic, explainable rules first; learned and AI parts adjust them, never replace them silently.

**Non-Goals:**
- Recreating any creator's videos, sounds, music or branding.
- Cloud processing by default, or sending whole recordings anywhere.
- Real-time editing during a live stream.
- Training a large model from scratch.

## Decisions

### D1. A new `clipstudio/editor/` package, one module per concern
`model.py` (decisions, plan document, history), `signals.py` (one event track from all analyzers), `gameid.py`,
`profiles.py` plus `profiles/*.json`, `story.py` (beats and hook), `scoring.py` (context-aware highlight scores),
`decide.py` (actions from profile, style and scores), `fx.py` (effect selection and budgets), `style.py` (dials,
presets, mixer), `learn.py` (corrections to thresholds). `longform.py` stays the renderer and gains the new effects;
`ui/longpage.py` becomes the timeline.
*Alternative:* extend `longform.py` in place. Rejected: it would become one 2,000-line file mixing analysis, policy
and FFmpeg graphs, which makes stage-by-stage testing hard.

### D2. The decision document
A plan is JSON at `data_dir()/editor/<sid>/plan.json`: version, source path and size, profile, style, beats, and
decisions. A decision has `id`, `start`, `end`, `action`, `params` (speed, zoom, file), `reason`, `confidence`,
`beat`, `game`, `signals` (ids of the events it used), `state` (proposed / accepted / rejected / changed), and
`origin` (rule name, learned adjustment, AI). The history is an append-only `history.jsonl` of inverse operations,
so undo survives restarts. Today's `longform-plan-<sid>.json` v1 is converted on open: kept segments become KEEP,
gaps CUT, zooms ZOOM and static TRANSITION, all `accepted` when the user changed them and `proposed` otherwise.
*Alternative:* SQLite tables in the library database. Rejected for now: one file per plan is easy to diff, back up
and test, and plans are small (a 4-hour stream is about 2,000 decisions).

### D3. One event track, built in cached chunks
`signals.py` turns every analyzer's output into events `{id, kind, start, end, confidence, source, data}`. Analysis
runs per 10-minute chunk, and each chunk's result is cached under a key of source size and mtime, chunk index and
analyzer version. A cancelled job resumes from the first missing chunk; a new analyzer version recomputes only its
own results. Context windows (build-up before, reaction after) are computed on the merged track, not per chunk, so
chunk edges never cut context.

### D4. Whole-stream speech only where there is speech
Full transcription of 3 hours on CPU takes too long. Silero VAD (already cached) finds speech; only those regions
are transcribed, highest-interest regions first, so a plan can start before all words are done. Words go through
the same local model as captions, or Groq or Gemini when the user has a key and allows it.
*Alternative:* transcribe everything with a small model. Rejected: small models mangle Hinglish, and dialogue
preservation depends on the words.

### D5. Scene changes from FFmpeg's `scdet` on the reader copy
`scdet` runs on the 360p reader copy that already exists, at no extra decode cost beyond one pass, and needs no new
dependency. PySceneDetect's AdaptiveDetector is the fallback, adopted only if `scdet` scores under 80% precision on
the hand-labelled gameplay set (task 3.4).
*Alternative:* PySceneDetect first. Kept as the fallback: it would add a dependency and a second decode for a
result `scdet` may already give.

### D6. Game identification by evidence order
1. the user's choice for the session; 2. the title and description (`games.guess`); 3. screen signatures (existing
HUD templates; new: death or victory screens and menus per profile); 4. optionally a zero-shot image model on
sampled frames. PyTorch is already installed with demucs, so a CLIP-type model needs only its weights, but it is
added only if it reaches 90% on the labelled frame set (task 2.5). Each step records its evidence and confidence;
below 0.6 the timeline asks the user.

### D7. Teammates come from a separate audio track, not diarization
Multiplayer editing needs to know when friends talk. When OBS records voice chat on its own track (`track`
parameter already exists), that track becomes the "teammates" lane. Pyannote diarization needs a gated model, a
Hugging Face token and heavy CPU time per hour, so it is evaluated behind task 3.6 and not shipped by default.

### D8. Story beats from blocks, not from a language model
`story.py` splits the stream into blocks at scene changes, game-state changes (boss bar on and off, match start and
end, death screens) and long silences. It scores each block with `scoring.py`, picks the climax (the
highest-scoring block holding a decisive game event, otherwise the highest overall, in the last two-thirds), the
resolution (after the climax until talking stops), and context and objective (the first block where the streamer
talks about the plan, found by phrases in the profile such as "aaj hum", "today we", "is video mein"). The hook is
5–30 s from the climax or the top moment. An optional Gemini pass may relabel beats and rewrite reasons, using
240p frames every 10 s and transcript excerpts. Its labels are stored with `origin: ai` and can be turned off.
*Alternative:* let a multimodal model plan the whole video. Rejected as the default: it costs money and time per
hour of video, cannot run offline, and its choices cannot be traced to signals.

### D9. Context-aware scoring
A candidate's score combines event weights from the category profile, a build-up window (the profile's lead-up,
for example 10 s before a souls-like death, 20 s before a battle-royale fight) and a reaction window (5–8 s after).
A candidate needs a game event, or two independent signal families (speech or reaction, picture, game sound,
chat), and loudness counts as at most one family. This applies the `multimodal-analysis` "loudness alone" rule in
one place.

### D10. Actions and their FFmpeg form
| Action | Render | Notes |
|---|---|---|
| CUT, SHORTEN | trims (existing) | SHORTEN keeps the start and end of a stretch |
| COMPRESS | `setpts=PTS/k`, `atempo` chain | game audio ducked, speech never compressed (sped-up speech is cut instead) |
| MONTAGE | several short trims, `xfade` between them, optional music | |
| ZOOM | existing punch with the clean webcam copy | eased ramps via `zoompan`-free crop expressions |
| SLOW MOTION | `setpts=2*PTS`, `minterpolate` off by default (CPU), `atempo=0.5` on game audio | only where no speech overlaps |
| FREEZE FRAME | `tpad=stop_mode=clone` on a one-frame trim | audio by decision |
| shake (part of ZOOM or TRANSITION) | `crop` with sine offsets | |
| CAPTION | ASS subtitles via the existing caption styles, 16:9 layout | |
| SOUND EFFECT, MUSIC | extra inputs, `amix`, `sidechaincompress` for ducking | user folders only |
| TRANSITION | existing static (`noise`, `hue`), `xfade` whoosh-cuts | |
New filters (`xfade`, `tpad`, `sidechaincompress`, `atempo`, `subtitles` or `ass`) are added to `render.FILTERS`
and checked against the LGPL build by the release smoke test before they are used.

### D11. Effect budgets and triggers in one place
`fx.py` takes trigger events, the style's per-minute budgets and minimum gaps, and the profile's allowed effects.
It returns effect decisions with confidence, keeping the most confident within budget. The measured evidence sets
the starting budgets (for example zoom-ins measured at 0.10–1.46 a minute as upper bounds; see the research doc).

### D12. Presets from measurements by a published rule
`style.py` maps measurements to dials: cutting intensity from jump cuts a minute (0.05 → 0, 2.2 → 100, linear,
clamped), silence sensitivity from the v3 pause distribution, zoom frequency from confirmed zooms a minute, and so
on. Each preset stores the video ids it came from. Creators without measurements have no preset.

### D13. Learning is counting, not training
`learn.py` keeps, per user, category, action and trigger family, the accepted and rejected counts as a Beta(1, 1)
prior. The proposal threshold for that bucket moves with the posterior mean (bounded to ±0.25). Every adjusted
decision names the adjustment in `origin`. Reset clears the counts. Transparent, safe with little data, needs no
model.

### D14. Originals stay read-only
The editor opens sources read-only, and writes only under `data_dir()/editor/` and the exports folder. A test
hashes the source before and after a full plan, edit, preview and render.

### D15. Render reuse
Each render group's key is a hash of its decisions, settings and source. A finished group's file is kept in
`data_dir()/editor/<sid>/render/` until the plan changes or the cache is cleaned, so a small change re-renders
one group.

## Testing strategy

- **Unit:** each `editor/` module on small synthetic event tracks (written as JSON fixtures), with the
  expected decisions spelled out, as `tests/test_longform.py` does today.
- **Golden plans:** three hand-labelled excerpts from the user's own streams (Phantom Blade boss fight, a GTA
  stretch, a horror stretch), with the decisions the user wants. Plans are scored on kept-time agreement and must not
  get worse between stages.
- **Render:** FFmpeg graph strings asserted, plus a 20-second `lavfi testsrc` render per effect, checked for
  duration, audio–video sync (under 40 ms drift) and filter availability.
- **UI:** offscreen Qt tests for lanes, inspector, accept, reject, undo across reopen, and preview skipping.
- **Non-destructive:** source hash unchanged after a full run.
- **Performance:** a 3-hour stream plans in under 15 minutes on the user's PC once speech is cached; memory stays
  under 2 GB.

## Risks / Trade-offs

- [Detectors over-count, as v2's zooms did] → every detector has a precision check on contact sheets before its
  numbers set a preset or a budget.
- [Whole-stream transcription is slow on CPU] → VAD-gated, interest-ordered, cached, optional cloud keys (D4).
- [Rules feel robotic] → budgets, minimum gaps, triggers, golden plans reviewed by the user each stage, and
  learning from corrections.
- [Category rules are guesses until measured] → each rule names its evidence or is marked "starting value",
  replaced as v3 measurements arrive.
- [Copyright of music and effects] → user folders only, files listed beside the video, nothing bundled.
- [Gemini sends frames off the PC] → opt-in per user, low resolution, excerpts only, off by default.
- [Bigger UI] → the timeline keeps today's simple controls and puts the inspector and extra lanes in a panel that
  can be collapsed.

## Migration Plan

Stage 1 converts v1 plans on open and keeps writing the v1 file until stage 1 is accepted, so rolling back means
deleting `data_dir()/editor/`. Each later stage is behind a setting until its golden-plan check passes, and the
setting's default turns on when it does.

## Open Questions

- Which three excerpts from your own streams become the golden plans. They are needed by stage 3, and any of your
  existing streams can serve.
- Whether to bundle a small set of self-made or CC0 sound effects later. Stage 5 works with your own folder either
  way.
