# Spec Delta

## Purpose

Shows the original recording and every proposed edit on one timeline, and lets the user inspect, accept, reject,
change, restore, preview and undo each decision, learning from their corrections.

## ADDED Requirements

### Requirement: Timeline lanes
The timeline SHALL show, against the original recording's time, lanes for: kept and removed sections, story beats,
audio events, highlights, captions, effects and music.

#### Scenario: Lanes on a planned stream
- **WHEN** a planned stream is opened in the long video section
- **THEN** each lane shows its decisions or events at their times, and the playhead lines up across all lanes

### Requirement: Every decision can be inspected
Selecting a decision SHALL show its timestamp, action, reason, confidence, game and story context, and the signals
it used.

#### Scenario: Inspecting a zoom
- **WHEN** the user selects a zoom decision
- **THEN** the inspector shows its time, ZOOM, its reason, its confidence, the game and beat, and the events that triggered it

### Requirement: Decisions can be accepted, rejected, changed and restored
The user SHALL be able to accept or reject any decision, change its times, action or strength, and restore it to
what the plan proposed.

#### Scenario: Rejecting a cut
- **WHEN** the user rejects a CUT decision
- **THEN** that stretch stays in the video, the decision shows as rejected, and restoring it brings the cut back

### Requirement: Undo and redo
Every change SHALL be undoable and redoable, in order, and the history SHALL survive closing and reopening the
stream.

#### Scenario: Undo after reopening
- **WHEN** the user rejects three decisions, closes the app and opens the stream again
- **THEN** undo brings back the three decisions one at a time

### Requirement: Preview plays the edit
Preview SHALL play the video as it will be made: skipping cut stretches, playing compressed stretches sped up, and
showing zooms, slow motion, freeze frames and captions. It SHALL also offer the original recording with removed
sections marked.

#### Scenario: Previewing a compressed stretch
- **WHEN** preview reaches a COMPRESS decision at 4x
- **THEN** that stretch plays four times as fast and normal speed returns after it

### Requirement: Low-confidence decisions are easy to review
Decisions below a confidence threshold SHALL be marked for review, and the user SHALL be able to step through them
in order.

#### Scenario: Stepping through doubtful cuts
- **WHEN** the user asks for the next decision to review
- **THEN** the playhead goes to the next decision under the threshold and selects it

### Requirement: Corrections are learned
Each accept, reject or change SHALL be recorded with the decision's action, signals, game and confidence. Later
plans for the same user and game category SHALL adjust their thresholds from those records, and the user SHALL be
able to reset what was learned.

#### Scenario: Learned dislike of a zoom trigger
- **WHEN** the user has rejected most zooms triggered only by loud game sounds in horror streams
- **THEN** the next horror plan proposes fewer such zooms, and its decisions say a past correction lowered them

### Requirement: Original recordings are never modified
Nothing in editing, previewing, planning or learning SHALL write to, move or delete the original recording.

#### Scenario: Source untouched
- **WHEN** a stream is planned, edited, previewed and made into a video
- **THEN** the original file's size, modified time and content hash are the same as before
