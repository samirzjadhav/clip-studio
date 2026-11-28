# Spec Delta

## Purpose

Lets the user pick a creator-inspired editing preset or mix several, and fine-tune the editing with plain dials,
with every preset traceable to measured evidence.

## ADDED Requirements

### Requirement: Editing dials
The user SHALL be able to set, from 0 to 100: cutting intensity, silence sensitivity, reaction emphasis, zoom
frequency, captions, meme intensity, sound effects, music, transitions, suspense and story preservation.

#### Scenario: Turning cutting down
- **WHEN** cutting intensity is lowered from 70 to 20 and the plan is made again
- **THEN** fewer stretches are cut and the longest pause kept is longer

### Requirement: Presets come only from measured profiles
A creator-inspired preset SHALL exist only for a creator with saved measurements. Its dial values SHALL be derived
from those measurements by a documented rule, and it SHALL show which videos it was measured from.

#### Scenario: A creator without measurements
- **WHEN** a creator on the research list has no measured video
- **THEN** no preset for them is offered

#### Scenario: Preset shows its evidence
- **WHEN** the user opens the Techno Gamerz-inspired preset
- **THEN** it lists the measured videos and the numbers behind each dial

### Requirement: Presets are per game category where evidence differs
When a creator's measured videos differ by game category, the preset SHALL use the measurements from the matching
category, or say that none match and use the creator's nearest category.

#### Scenario: Same creator, different games
- **WHEN** a creator was measured on a souls-like and a horror video and the stream is horror
- **THEN** the preset's values come from the horror measurement

### Requirement: Presets can be mixed
The user SHALL be able to mix two or more presets by weights, each dial being the weighted average. The mix SHALL be
saved by name.

#### Scenario: Mixing two presets
- **WHEN** the user mixes preset A at 70% and preset B at 30%
- **THEN** each dial is 0.7 times A's value plus 0.3 times B's, and the mix can be saved and picked again

### Requirement: Presets are named as inspired, not as the creator
Presets SHALL be labelled "inspired by" the creator's measured editing. They SHALL NOT use the creator's logo,
artwork, sounds or other assets.

#### Scenario: Preset label
- **WHEN** a preset built from Xyaa's measurements is shown
- **THEN** it reads "Inspired by Xyaa's measured editing" and uses no Xyaa assets
