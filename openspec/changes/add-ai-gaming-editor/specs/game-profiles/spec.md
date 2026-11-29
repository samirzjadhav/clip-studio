# Spec Delta

## Purpose

Identifies which game a recording shows and which editing category it belongs to, and holds the editing rules for
each category as data that can be added to without code.

## ADDED Requirements

### Requirement: The game and category are identified
Before editing, the system SHALL determine the recording's game and category (battle royale, competitive shooter,
survival-crafting, horror, open-world crime, story, souls-like, multiplayer party, racing, sports, simulator, MOBA,
fighting, non-game stream, or unknown), with a confidence and the evidence used.

#### Scenario: Game named in the title
- **WHEN** a stream titled "Phantom Blade Zero Pt-1" is analyzed
- **THEN** the game is Phantom Blade Zero, the category is souls-like, and the evidence says the title named it

#### Scenario: Nothing identifies the game
- **WHEN** neither the title, the session's chosen game nor the screen identifies the game
- **THEN** the category is unknown with low confidence, the general profile is used, and the timeline asks the user to pick the game

### Requirement: The user's game choice wins
A game set by the user SHALL override any automatic identification and SHALL be kept for that recording.

#### Scenario: Automatic guess corrected
- **WHEN** the system guesses GTA and the user picks Minecraft
- **THEN** the Minecraft profile is used and the guess is recorded as a correction

### Requirement: Each category has editing rules
Each category profile SHALL define what to protect, what may be compressed or montaged, the longest pause kept,
the effects allowed and their per-minute budgets, and the events that count as highlights.

#### Scenario: Battle royale
- **WHEN** the category is battle royale (PUBG, BGMI, Free Fire)
- **THEN** looting and travelling are compressed, the approach before an enemy encounter is kept as context, and kills, knocks, clutches, squad call-outs and the final win are highlights

#### Scenario: Survival-crafting
- **WHEN** the category is survival-crafting (Minecraft)
- **THEN** repeated mining and building become a montage that shows progress, and discoveries, deaths, funny failures and challenge results are highlights

#### Scenario: Horror
- **WHEN** the category is horror
- **THEN** quiet build-up before a scare, footsteps and silence are protected from dead-air cuts, and the scare, the scream and the reaction after it are kept together

#### Scenario: Open-world crime
- **WHEN** the category is open-world crime (GTA)
- **THEN** funny incidents, crashes, police chases and mission moments are highlights, and driving with nothing happening is compressed

#### Scenario: Story
- **WHEN** the category is story
- **THEN** dialogue and cinematic scenes are kept whole unless the user allows trimming, and plot continuity is never broken by a cut inside a line of dialogue

#### Scenario: Multiplayer party
- **WHEN** the category is multiplayer party (Roblox, party and co-op games)
- **THEN** conversations, teammate reactions and arguments are highlights, and a joke's setup is kept with its punchline

### Requirement: Profiles can be added without code
A new game or category SHALL be addable as a profile data file. A malformed profile SHALL be rejected with a message
naming the file and field, and the remaining profiles SHALL still load.

#### Scenario: A user adds a profile
- **WHEN** a valid profile file for a new game is placed in the profiles folder
- **THEN** the game can be picked and its rules apply on the next analysis

#### Scenario: A broken profile
- **WHEN** a profile file has a field of the wrong type
- **THEN** that profile is skipped, its file and field are named in the message, and every other profile still loads
