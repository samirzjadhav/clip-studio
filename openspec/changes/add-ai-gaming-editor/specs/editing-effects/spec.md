# Spec Delta

## Purpose

Applies zooms, slow motion, freeze frames, shake, sound effects, captions and music only where the moment justifies
them, within budgets, so the edit feels made by a person rather than a filter.

## ADDED Requirements

### Requirement: Every effect names its trigger
An effect SHALL only be applied with a trigger from the analysis: a reaction or an important object for a zoom, an
exceptional kill or dramatic moment for slow motion, a funny failure for a freeze frame, an impact or explosion for
shake, a transition for a whoosh, an important line or reaction for a caption, and a scene mood for music.

#### Scenario: A freeze frame on a fail
- **WHEN** the streamer falls off a cliff and laughs straight after
- **THEN** a FREEZE FRAME decision is proposed at the fall, with the fall and the laugh as its trigger

#### Scenario: No trigger, no effect
- **WHEN** nothing in a stretch triggers an effect
- **THEN** no effect is placed there, whatever the style's budget allows

### Requirement: Effects stay within budgets
Each effect kind SHALL have a per-minute budget and a smallest gap between uses, both set by the style and the
category profile. Proposals over the budget SHALL keep the most confident and drop the rest.

#### Scenario: Too many zooms
- **WHEN** a style allows 0.5 zooms a minute and 30 minutes of video have 40 zoom triggers
- **THEN** the 15 most confident zooms are kept, none closer together than the smallest gap

### Requirement: The game zooms, the webcam stays
A zoom on gameplay SHALL keep the webcam overlay at its own size and place, unless the decision is a webcam
reaction zoom.

#### Scenario: Zoom on a kill
- **WHEN** a gameplay zoom plays while the webcam shows in a corner
- **THEN** the game picture is enlarged and the webcam shows unchanged

### Requirement: Slow motion and freeze frames keep sound sensible
Slow motion SHALL lower or remove game sound pitch artefacts and keep the streamer's speech from being slowed into
an unreadable sound. A freeze frame SHALL hold the picture for 0.5 to 3 seconds while its audio is chosen by the
decision (held silence, a sound effect, or the speech carrying on).

#### Scenario: Slow motion on a clutch
- **WHEN** a 2-second clutch plays at half speed
- **THEN** the picture is slowed, speech is not slowed, and the finished video stays in sync after it

### Requirement: Music and sound effects only from the user's folders
Music and sound effects SHALL come only from folders the user picks. Each file used SHALL be listed with the
video. Nothing SHALL be downloaded or bundled without its licence recorded.

#### Scenario: No music folder
- **WHEN** no music folder is set
- **THEN** no MUSIC decision is proposed and the timeline says why

### Requirement: Music ducks under speech
When music plays under speech, the music SHALL be lowered while the speech lasts and return after it.

#### Scenario: Talking over music
- **WHEN** the streamer talks for 5 seconds over background music
- **THEN** the music is at least 10 dB quieter during the talking and back to its level within a second after

### Requirement: Captions only for important lines and reactions
CAPTION decisions SHALL be made for important dialogue and strong reactions, in the stream's language as spoken,
and not as a running subtitle of everything unless the user chooses full captions.

#### Scenario: A shouted reaction captioned
- **WHEN** the streamer yells "bhai kya tha ye" after a scare
- **THEN** a CAPTION decision shows those words for the time they were said
