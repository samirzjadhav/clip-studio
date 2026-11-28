# Proposal

## Why

Clip Studio's long video today is a dead-air remover with snap zooms. It keeps seconds that score above zero
(talking, YAMNet reactions, loud jumps, boss bars, kill and death events), jump-cuts the gaps, and adds zooms by a
per-genre rate. It does not understand what happens before or after a moment, cannot shorten or compress a stretch,
has no story order, and every decision is a bare kept/cut with a short reason. Streams of any game should come out
looking cut by an experienced gaming editor, with every decision visible and changeable. The measured creator
evidence (`docs/research/creator-editing-research.md`) shows editing pace varies widely by creator and game, from
0.05 to 2.2 editor cuts a minute. A fixed rule set cannot cover that range, so the dials need evidence behind them.

## What Changes

- An **edit decision model**: every proposal is a decision with a time range, an action (KEEP, CUT, SHORTEN,
  COMPRESS, MONTAGE, ZOOM, SLOW MOTION, FREEZE FRAME, CAPTION, SOUND EFFECT, MUSIC, TRANSITION), a reason, a
  confidence, its
  game and story context, and the signals behind it. It replaces the long video plan's kept/cut segments; old
  plans are converted.
- **Game identification and game profiles**: the stream's game and category (battle royale, Minecraft-style
  survival, horror, open-world crime, story, souls-like, multiplayer party, racing, sports, simulator) choose the
  editing rules. Profiles are data files that can be added without code.
- **Multimodal analysis** across the whole recording, chunked and cached: word-level speech, pauses, reactions,
  game sounds, scene changes, facecam activity, screen-read game events. Each event carries what happened before
  and after it. Loudness alone never makes a highlight.
- **Story-first editing**: the recording is split into beats (hook, context, objective, progression, challenges,
  moments, climax, resolution) before any cut is chosen. Setup and payoff are kept together.
- **Context-justified effects**: zoom, slow motion, freeze frame, shake, whoosh and impact sounds, captions and
  mood music. Each needs a stated trigger and stays within a per-minute budget. Music and sound effects come only
  from folders the user picks.
- **Creator style mixer**: presets built only from measured creator profiles, plus dials for cutting intensity,
  silence sensitivity, reaction emphasis, zoom frequency, captions, memes, sound effects, music, transitions,
  suspense and story preservation.
- **Professional timeline**: lanes for original footage, kept and removed sections, audio events, highlights,
  captions, effects and music. Every decision can be inspected, accepted, rejected, changed, restored, previewed
  and undone. Corrections are learned per user and per game.
- **Research tooling**: the measuring tool gets a v3 method (zoom ramps, silence kept, music and effects, freeze
  frames, hooks) with recorded spot-check precision. The queued reference videos are measured after you approve
  the downloads.
- The long video section (`clipstudio/ui/longpage.py`) and renderer (`clipstudio/longform.py`) are extended, not
  replaced. Originals are never written to.

## Capabilities

### New Capabilities
- `style-measurement`: measuring how published gaming videos are edited, with provenance, known limits and
  checked precision, feeding creator profiles.
- `game-profiles`: identifying a stream's game and category and the editing rules each category uses.
- `multimodal-analysis`: time-stamped speech, audio, visual and game events across a whole recording, with
  before/after context, caching and chunking.
- `story-editing`: story beats and edit decisions (the twelve actions) with reasons, confidence and context.
- `editing-effects`: when and how often zooms, slow motion, freeze frames, shake, sound effects, captions and
  music may be applied.
- `style-mixer`: creator-inspired presets from measured evidence and adjustable editing dials.
- `edit-timeline`: showing, inspecting, changing, undoing and previewing every decision, and learning from
  corrections.
- `long-video-render`: making the MP4 from accepted decisions in the background, with progress, cancellation,
  caching, and originals left untouched.

### Modified Capabilities
- None. `openspec/specs/` is empty: the current long video plan has no spec yet, and its behavior is covered by
  the new capabilities above.

## Impact

- New package `clipstudio/editor/` (decision model, signals, game identification, story, scoring, decisions,
  effects, style, learning) and profile data files.
- Changed: `longform.py` (plans become decisions; slow motion, freeze, shake, captions, sound effects, music and
  ducking in the render graph), `ui/longpage.py` (timeline lanes, decision inspector, undo), `worker.py` (analysis
  stages, cache), `render.FILTERS` (new FFmpeg filters, kept within the LGPL build's filter set).
- New dependency to evaluate: PySceneDetect (BSD-3). Pyannote diarization and image/vision models are evaluated
  behind a gate, not added by default.
- Optional cloud step: Gemini with the user's existing key, opt-in, sending low-resolution frames and transcript
  excerpts only.
- Disk: per-stream analysis caches. Network: about 9.4 GB of reference downloads at 360p, only after approval.
