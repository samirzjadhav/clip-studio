# Spec Delta

## Purpose

Turns a whole recording into time-stamped events from speech, sound, picture and game state, each with what
happened before and after it, so editing decisions rest on several signals rather than on loudness.

## ADDED Requirements

### Requirement: Speech is transcribed with word times
The whole recording's speech SHALL be transcribed with a start and end time for each word, in the stream's language
including Hinglish written in Roman letters.

#### Scenario: Words placed in time
- **WHEN** analysis finishes on a stream with talking
- **THEN** every transcribed word has a start and end time within 0.3 seconds of when it was said, checked on a hand-timed sample

### Requirement: Silences and reactions are detected
The system SHALL detect silences, laughter, screams and shouts, and cheering, each with a start, an end and a
confidence.

#### Scenario: A scream after a jumpscare
- **WHEN** the streamer screams after a sudden loud game sound
- **THEN** a scream event and a sudden game sound event are both recorded, with the scream starting after the sound

### Requirement: Game sounds are detected
The system SHALL detect important game sounds (gunfire, explosions, footsteps, sudden stings) separately from the
streamer's voice where the audio allows.

#### Scenario: Footsteps in a quiet horror scene
- **WHEN** footsteps sound during a silent stretch in a horror game
- **THEN** a footsteps event is recorded and marks that silence as suspense rather than dead air

### Requirement: Picture events are detected
The system SHALL detect scene changes, loading and menu screens, death and victory screens, boss health bars, and
facecam activity, each with times and confidence.

#### Scenario: Loading screen found
- **WHEN** a loading screen shows for 20 seconds
- **THEN** a loading event covers those 20 seconds and is offered for cutting

### Requirement: Events carry their context
Each highlight candidate SHALL record what happened in the time before it (the build-up) and after it (the
reaction), and the decision SHALL use both.

#### Scenario: A kill with its build-up
- **WHEN** a kill is detected
- **THEN** its candidate holds the fight or approach before it and the reaction after it, and a cut never removes the build-up while keeping the kill

### Requirement: Loudness alone never makes a highlight
A highlight SHALL need either a game event or at least two independent signals (for example speech or reaction,
picture, game sound). Sudden loudness counts as at most one of them.

#### Scenario: A loud noise with nothing else
- **WHEN** the audio jumps 15 dB but there is no reaction, no speech, no game event and no picture change
- **THEN** no highlight is created from it

### Requirement: Long recordings are analyzed in chunks with a cache
Analysis SHALL work through recordings of several hours in chunks, report progress, stop when cancelled, and keep
finished chunks so a repeat or resumed analysis does not redo them.

#### Scenario: Resumed after cancelling
- **WHEN** analysis of a 3-hour stream is cancelled at 60% and started again
- **THEN** the chunks already finished are read from the cache and the analysis continues from the first unfinished chunk

#### Scenario: Cache invalidated by a new method
- **WHEN** an analyzer's version changes
- **THEN** only that analyzer's cached results are recomputed
