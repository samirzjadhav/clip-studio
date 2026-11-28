# Spec Delta

## Purpose

Plans a long video as a story: the whole recording is understood first, split into beats, and every edit is an
explicit decision with an action, a reason, a confidence and its context.

## ADDED Requirements

### Requirement: The whole recording is analyzed before editing
No edit decision SHALL be made until analysis of the whole recording has finished, so that setups can be tied to
payoffs anywhere in the stream.

#### Scenario: A payoff late in the stream
- **WHEN** a boss is beaten at 2:40:00 after attempts starting at 1:10:00
- **THEN** the plan keeps the earliest attempt and the attempts that show progress, together with the win

### Requirement: The recording is split into story beats
The plan SHALL label stretches of the recording as hook, context, objective, progression, challenge, moment, climax
or resolution, and SHALL order the finished video so that each beat's setup comes before its payoff.

#### Scenario: Beats in a finished plan
- **WHEN** a plan is made for a story-game stream
- **THEN** it has exactly one climax, a resolution after it, and context and objective before the first challenge

### Requirement: The video opens with a hook
The plan SHALL open with a hook of 5 to 30 seconds taken from one of the strongest moments, unless the user turns
the hook off. Its full moment SHALL still appear in its place later.

#### Scenario: Hook chosen
- **WHEN** the strongest moment is a scream at 47:12
- **THEN** the video opens with a short part of it, and the full scene plays again at its place in the story

### Requirement: Every edit is a decision with a reason and a confidence
Each decision SHALL have a time range, one action (KEEP, CUT, SHORTEN, COMPRESS, MONTAGE, ZOOM, SLOW MOTION, FREEZE
FRAME, CAPTION, SOUND EFFECT, MUSIC, TRANSITION), a reason in plain words, a confidence from 0 to 1, the game and beat it
belongs to, and the signals it used.

#### Scenario: A cut explains itself
- **WHEN** a 40-second stretch is cut
- **THEN** its decision says CUT, gives the times, a reason such as "loading screen, no talking", a confidence, the game, the beat, and the loading and silence events it used

### Requirement: Important context is preserved
Decisions SHALL NOT cut important dialogue, a joke's setup without its punchline, the build-up before a scare or a
kill, a scream or its reaction, or suspenseful silence in a horror profile.

#### Scenario: Suspense kept
- **WHEN** a horror stream has 25 seconds of silence before a jumpscare
- **THEN** that silence is kept or shortened, never cut, and its reason says it builds suspense

#### Scenario: A line of dialogue is not split
- **WHEN** a cut would fall inside a spoken sentence
- **THEN** the cut moves to the nearest pause between sentences

### Requirement: Boring stretches are removed or compressed
Pauses longer than the profile allows, repeated gameplay, loading and menu screens SHALL be cut, shortened,
compressed (sped up) or turned into a montage, as the category profile decides.

#### Scenario: Repeated mining
- **WHEN** a Minecraft stream has 6 minutes of mining with little talking
- **THEN** it becomes a MONTAGE or COMPRESS decision of under 40 seconds that keeps any discovery inside it

### Requirement: A target length is met by dropping the weakest beats
When the user sets a target length, the plan SHALL reach it within 10% by shortening and dropping the
lowest-scoring stretches first, and SHALL keep the climax and resolution.

#### Scenario: A 3-hour stream to 20 minutes
- **WHEN** the target is 20 minutes
- **THEN** the planned video is 18 to 22 minutes long and still contains the climax and resolution

### Requirement: Optional AI review stays opt-in
An AI model in the cloud MAY label beats and reasons only when the user turns it on and has given a key. It SHALL
receive only low-resolution frames and transcript excerpts, and the plan SHALL work without it.

#### Scenario: No key
- **WHEN** no AI key is set
- **THEN** the plan is made entirely on this PC and nothing is sent anywhere

### Requirement: Silence is judged by what is on screen
A stretch without talk SHALL be classified as meaningful (kept), dead (removed or shortened) or unsure (kept and
marked for review) from what the picture and the game sounds show. Only idle footage, menus, maps and loading screens
SHALL be removed as dead; absence of speech or the length of a silence SHALL never remove footage on its own.

#### Scenario: Silent building
- **WHEN** a Minecraft stretch has steady building with no talk for three minutes
- **THEN** it is kept or made a montage, never removed, and its decision says what was seen

#### Scenario: Genuinely idle
- **WHEN** almost nothing changes on screen for 30 seconds and nothing is said
- **THEN** it is removed, and the reason says the picture was idle

#### Scenario: Picture not read
- **WHEN** the picture has not been read for a stream
- **THEN** every quiet stretch is kept and marked for review

### Requirement: Every decision says what was seen and heard
Each timeline decision SHALL carry a description of what was seen and what was heard in it, a moment score with its
parts (visual interest, gameplay, story, entertainment, surprise, interactions, reactions, audio, progression), and
loudness SHALL weigh only within the audio part.

#### Scenario: A loud but meaningless moment
- **WHEN** a loud bang plays over an idle picture with no reaction
- **THEN** it is not a highlight, and it scores lower than a quiet stretch with action on screen
