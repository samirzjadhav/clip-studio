# Spec Delta

## Purpose

Makes the finished long video from the accepted decisions as an MP4, in the background, with progress, cancelling
and reuse of finished work, without touching the original recording.

## ADDED Requirements

### Requirement: The MP4 matches the accepted decisions
The finished MP4 SHALL contain exactly the accepted kept stretches in plan order, with every accepted effect, and
none of the rejected ones.

#### Scenario: A rejected cut stays in
- **WHEN** the user rejected one CUT decision and accepted the rest
- **THEN** the finished video contains that stretch and is longer by its length than the fully accepted plan

### Requirement: Chapters and an edit list come with the video
Beside the MP4 the system SHALL save YouTube chapters for the story beats and a list of the music and sound effect
files used.

#### Scenario: Files beside the video
- **WHEN** a long video is made with background music
- **THEN** a text file beside it holds the chapters starting at 0:00 and names each music file used

### Requirement: Rendering runs in the background with progress and cancel
Rendering SHALL run outside the app's window process, report progress at least every 5 seconds, and stop within 5
seconds of cancelling, leaving no partial file named as finished.

#### Scenario: Cancelled render
- **WHEN** the user cancels a render at 40%
- **THEN** it stops within 5 seconds, no file with the finished name exists, and the app stays responsive

### Requirement: Finished render parts are reused
A repeat render after a small change SHALL reuse parts whose decisions did not change.

#### Scenario: One zoom removed
- **WHEN** one zoom is removed from a made video and it is made again
- **THEN** only the part containing that zoom is rendered again

### Requirement: Effects use only filters the shipped FFmpeg has
Every FFmpeg filter the render uses SHALL be in the app's filter list, and a release check SHALL fail if the
shipped FFmpeg lacks one.

#### Scenario: A filter missing from the build
- **WHEN** a render graph uses a filter not in the shipped FFmpeg
- **THEN** the release smoke test fails and names the filter
