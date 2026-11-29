# Spec Delta

## Purpose

Measures how published gaming videos are edited, so every creator profile and preset rests on recorded evidence
with its method, its limits and its checked precision.

## ADDED Requirements

### Requirement: Measurements record their provenance
Every measurement SHALL be saved with the video id, channel, title, duration, the tool version and date, and every
event behind its numbers (time in seconds, kind, and the values that decided it).

#### Scenario: A measured video can be traced back
- **WHEN** a creator profile states a jump-cut rate for a video
- **THEN** the measurement file for that video lists every jump cut with its time, and names the tool version that found them

### Requirement: Unverified techniques are never claimed
A creator profile SHALL only state a technique or number that a saved measurement or a recorded spot check supports.
Anything not measured SHALL be marked "not studied".

#### Scenario: A creator with no measured video
- **WHEN** a creator has no saved measurement
- **THEN** their profile says "not studied" for every technique and states no numbers

#### Scenario: A detector event contradicted by a spot check
- **WHEN** a spot check shows that a logged zoom is a colour-bars transition
- **THEN** the event is recorded as rejected with the reason, and the profile's zoom count is reported as an upper bound or recomputed without it

### Requirement: Detector precision is checked by eye
Each event kind used in a profile (jump cut, zoom, freeze frame, slow motion, caption overlay, sound effect) SHALL
have a recorded precision from contact sheets of sampled events judged by a person, per measured video.

#### Scenario: Zoom precision recorded
- **WHEN** zooms are measured in a video
- **THEN** at least 10 sampled zoom events (or all, if fewer) are shown before and after, each judged confirmed, rejected or undecided, and the precision is stored with the measurement

### Requirement: Inaccessible videos are documented
A reference video that cannot be fetched or read SHALL be listed with the date and the reason, and SHALL NOT be
replaced by assumptions.

#### Scenario: YouTube asks for sign-in
- **WHEN** fetching a reference video fails with a bot check
- **THEN** the research record lists the video, the date and the error, and the profile does not count it

### Requirement: Reference downloads need approval
Reference videos SHALL only be downloaded after the user approves the list with titles, sources and the estimated
total size, and only at the lowest resolution that the measurements need.

#### Scenario: A queue waiting for approval
- **WHEN** a reference queue exists and the user has not approved it
- **THEN** no reference video is downloaded and only metadata is fetched

### Requirement: Silence the editor kept is measured
For each measured video, the lengths of the pauses left between speech SHALL be measured from the finished video
and stored as a distribution, so silence sensitivity presets come from evidence.

#### Scenario: Pause distribution saved
- **WHEN** a video with speech is measured
- **THEN** its measurement holds the median, 75th and 95th percentile pause lengths and the count of pauses over 2 seconds per minute
