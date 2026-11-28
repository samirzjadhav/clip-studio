# Creator editing research

Evidence for the AI gaming editor (`openspec/changes/add-ai-gaming-editor`). Every number here comes from a
measurement saved in this folder; anything not measured yet is marked **not studied** rather than described from
memory or reputation. Status as of 2026-11-23.

## 1. What has been studied so far

| Stage | Done | Evidence |
|---|---|---|
| Channel and upload lists for all 24 creators (metadata only, no video) | 24 / 24 | `channels.json` |
| Reference videos chosen per creator | 23 / 24 automatically, 5 need your pick (section 5) | `reference-queue.json` |
| Videos measured with the automated style tool (v2) | 10 videos from 7 channels | `measurements/*_style2.json` |
| Measured events checked by eye (contact sheets) | 16 events from 3 videos | `spot-checks/*.png` |
| Videos watched end to end by a person | 0 | none |
| v3 measurements, and events judged by eye from them | see [v3-results.md](v3-results.md) | `measurements/v3/`, `spotchecks.json`, `spot-checks/v3/` |

Measured so far: BeastBoyShub (2), Techno Gamerz (2), Nischay Malhan Plays (2, not on the list but measured
earlier at your request), Live Insaan (1), Xyaa (1), GamerFleet (1, from @NotGamerFleet), PyarSM (1).
**Not studied yet:** CarryisLive, Mythpat, YesSmartyPie, MortaL, Scout, Dynamo Gaming, Total Gaming, Jonathan Gaming,
Payal Gaming, Markiplier, CoryxKenshin, Jacksepticeye, VanossGaming, SovietWomble, CaptainSparklez, DanTDM,
theRadBrad and MrBeast Gaming. Their reference videos are queued (section 5); nothing about their editing is
claimed in this document.

## 2. How the v2 measurements were made

`scripts/research/measure_style_v2.py`, run on each video downloaded at low resolution:

- Frames are read at **10 fps, 320×180, greyscale**. A **cut** is a frame-to-frame change over 4× the local median.
- The **webcam** is found as the steadiest detailed block along the frame edges. A cut where the webcam block also
  jumps is a **jump cut** (the editor skipped time); a cut where the webcam does not jump is a **game cut** (the
  game's own camera). With no webcam found, every cut is counted as plain **cut** and the two cannot be separated.
- A **zoom** is a cut whose next frame matches a centred crop of the previous one at 1.15–2.5× (template match over
  0.75). Its centre near the webcam block means a webcam zoom.
- **Loud jumps** are 100 ms audio levels over 12 dB above the 20-second median, rising from under +6 dB.
- **Shot length** is the time between editor cuts (jump cuts and plain cuts).

### Known limits of v2 (why its numbers are only a first pass)

1. **Zoom false positives are confirmed.** Xyaa's video at 174.5 s is logged as a 1.15× "zoom in" but the
   contact sheet shows a full-screen TV colour-bars frame (`spot-checks/z_xyaa.png`, row 2). Game camera moves can
   also match a centred crop. Zoom counts are therefore upper bounds.
2. **Slow zoom ramps are missed**: only a jump between two frames 0.1 s apart is tested.
3. **BeastBoyShub's horror video had no webcam found**, so its 5.17 cuts/min mix editor cuts with game camera cuts
   and its 2.6 s median shot is not comparable with the others.
4. **Loud jumps of 0.00/min** (Techno Gamerz, PyarSM) mean no jump passed the threshold, which happens with heavily
   compressed audio. It does **not** mean those videos have no sound effects.
5. Not measured at all by v2: silence kept or removed, slow motion, freeze frames, captions, memes, music, ducking,
   hooks and story structure.

## 3. Measurements (v2)

Per minute of finished video. "Zoom on webcam" counts zooms centred on the webcam out of all zooms found.

| Video | Creator | Game | Min | Webcam found | Jump cuts | Game cuts | Zoom-ins (upper bound) | Zoom on webcam | Median shot | Shot IQR | Loud jumps |
|---|---|---|---|---|---|---|---|---|---|---|---|
| [4KiJJLR2Cto](https://www.youtube.com/watch?v=4KiJJLR2Cto) | BeastBoyShub | Phantom Blade Zero | 57.2 | top right | 0.96 | 1.73 | 0.17 | 0 / 13 | 24.4 s | 5.6–60.4 s | 6.26 |
| [JRdaPbXxwCw](https://www.youtube.com/watch?v=JRdaPbXxwCw) | BeastBoyShub | horror | 48.2 | none (limit 3) | 5.17 all cuts | n/a | 1.10 | 0 / 88 | 2.6 s | 0.6–11.8 s | 2.66 |
| [6y23cQpanKA](https://www.youtube.com/watch?v=6y23cQpanKA) | Techno Gamerz | GTA 6 | 66.5 | top right | 1.94 | 2.50 | 0.36 | 0 / 30 | 9.6 s | 4.2–36.8 s | 0.00 |
| [RHxyCfnHYPg](https://www.youtube.com/watch?v=RHxyCfnHYPg) | Techno Gamerz | gas station simulator | 29.5 | top right | 2.21 | 5.43 | 0.31 | 0 / 11 | 7.1 s | 2.9–24.2 s | 0.00 |
| [MvbjA4vmcLk](https://www.youtube.com/watch?v=MvbjA4vmcLk) | Live Insaan | horror (Backrooms) | 30.1 | top left | 0.53 | 3.15 | 1.46 | 0 / 55 | 3.5 s | 1.6–11.4 s | 9.79 |
| [LTWFo3zJtkA](https://www.youtube.com/watch?v=LTWFo3zJtkA) | Xyaa | Elden Ring (blindfolded) | 18.9 | bottom right | 1.06 | 1.00 | 0.42 | 0 / 10 | 14.7 s | 1.8–57.2 s | 2.06 |
| [l-olx6G_b0s](https://www.youtube.com/watch?v=l-olx6G_b0s) | GamerFleet | Roblox, with friends | 37.6 | bottom right | 0.11 | 4.26 | 0.16 | 0 / 7 | 182.3 s | 11.4–583.4 s | 6.26 |
| [0CcSwtGqajY](https://www.youtube.com/watch?v=0CcSwtGqajY) | PyarSM | Smashing Bottles (simulator) | 33.1 | top right | 0.18 | 10.39 | 0.54 | 0 / 23 | 123.7 s | 28.6–404.8 s | 0.00 |
| [qX0C9F_yxwE](https://www.youtube.com/watch?v=qX0C9F_yxwE) | Nischay Malhan Plays | Phantom Blade Zero | 61.9 | top right | 0.05 | 2.65 | 0.10 | 1 / 6 | 484.2 s | 12.0–1400.2 s | 1.84 |
| [VMgAUtfZNnU](https://www.youtube.com/watch?v=VMgAUtfZNnU) | Nischay Malhan Plays | Forza Horizon 6 | 35.1 | top right | 0.26 | 5.26 | 0.28 | 0 / 12 | 38.9 s | 20.3–165.7 s | 7.37 |

Every event behind these rows (time in seconds, kind, zoom factor, where it points) is in
`measurements/<name>_style2.json`.

## 4. Timestamped observations checked by eye

Each contact sheet shows one event per row, at 0.4 s before, 0.15 s after and 0.8 s after the logged time.

| Video | Logged as | Times (s) | What the frames show | Verdict |
|---|---|---|---|---|
| Xyaa, LTWFo3zJtkA | zoom in | 168.2 | desaturated gameplay, then the "YOU DIED" screen | not a zoom: a death |
| Xyaa, LTWFo3zJtkA | zoom in | 174.5 | full-screen TV colour bars, then black, then the boss arena | not a zoom: an inserted colour-bars/static transition after the death |
| Xyaa, LTWFo3zJtkA | zoom in | 232.6, 271.9 | gameplay; webcam bottom right unchanged | undecided from stills |
| Techno Gamerz, 6y23cQpanKA | jump cut | 639.1, 1067.8, 2646.1, 3417.7 | a different place or moment on each side of the cut, no blended or transition frame; webcam pose changes too | confirmed: plain hard jump cuts |
| Techno Gamerz, 6y23cQpanKA | zoom in | 1189.0, 1442.8, 1459.3, 1551.8 | the game framing changes; webcam the same size and place | undecided: an editor zoom and a game camera move look the same in three stills |
| Live Insaan, MvbjA4vmcLk | zoom in | 552.6, 618.4, 940.8, 1019.7 | the game framing changes; webcam the same size and place, top left | undecided, as above |

What this supports: Techno Gamerz's GTA video uses plain hard jump cuts; Xyaa's Elden Ring video marks a death with
a colour-bars transition; in every checked zoom the webcam kept its size and place. What it does not yet support:
how often any of these creators really zoom. The v3 tool (section 6) has to measure that.

## 5. Reference queue (not downloaded)

`reference-queue.json` holds, per creator, up to three uploads of 10–90 minutes from their last 40, most viewed
first. Uploads over 90 minutes were left out as likely unedited stream recordings. Titles that read like vlogs
were left out by `scripts/research/pick_references.py`. That is a title filter, so each pick is confirmed when it
is watched. 64 videos, about 37.5 hours, an estimated 9.4 GB at 360p.

**Needs your pick.** Most recent uploads on these channels are vlogs, esports or challenge videos, and the
automatic picks are weak:

- **Scout**: 16 of the long uploads were skipped as vlogs. Picks: Delta Force first look, a BGMI challenge, a
  "who knows me better" video.
- **Dynamo Gaming**: 20 skipped. The picks are not gameplay-led.
- **Payal Gaming**: 16 skipped. No long gameplay video in the last 40.
- **MortaL**: 6 skipped. One gameplay pick (Delta Force).
- **CarryisLive**: 7 skipped. Picks include a creator meetup.

For these five, send 2–3 long gameplay video links each, or older ones you think are typical.

## 6. Next measurement method (v3, planned in the change's tasks)

Not built yet. Each item below names how it will be checked, so its numbers can be trusted:

- **Cuts and jump cuts** at 25 fps, as in v2.
- **Zooms and ramps** from the scale of the optical flow between frames, with the webcam held steady. Precision
  is checked on contact sheets of 10 events per video, judged by eye and recorded.
- **Silence the editor keeps**: speech found in the finished video (Silero voice detection), then the lengths of
  the pauses left between phrases. This shows how much silence each creator leaves in, which is the setting the
  silence sensitivity dial needs.
- **Music and sound effects**: YAMNet classes over time (already in the app), giving music presence, effect
  classes, and whether music drops under speech (ducking).
- **Freeze frames**: identical frames for over 0.5 s while the audio carries on.
- **Slow motion**: repeated or blended frames with motion. Low confidence, checked by eye.
- **Captions and meme overlays**: high-contrast text or image regions that appear for under 3 s. Experimental,
  checked by eye.
- **Hooks**: whether the first 30–60 s reappear later in the video (a flash-forward), from frame fingerprints.
- **Chapters and structure**: from the video's own chapters and description, where present.

## 6b. v3 results so far (2026-11-23)

v3 (`scripts/research/stylemeter.py`) is built and tested (`tests/test_measure_style.py`). The generated numbers
are in [v3-results.md](v3-results.md): every row links its measurement file, and nothing there is typed by hand.
Downloads and measuring were still running when this was written. That page lists what is measured, what is not
studied yet and what could not be downloaded.

### What the checks by eye say about the detectors

From the sheets in `spot-checks/v3/` (three frames per event, and before/after pairs at 320 px for zooms), judged
and recorded in `spotchecks.json`:

- **Jump cuts are usable** where the webcam has a frame (71% of decided events confirmed). They are not usable
  where the webcam is a frameless cut-out over the game (CarryisLive, fp1Ywp3MmUU), because the webcam corner then
  holds game picture, or where no webcam was found.
- **Zoom counts are not usable as numbers.** Snap zooms: 40% confirmed. Zoom ramps: 20% confirmed, with most
  undecided. Game camera moves, game map zooms and flashes pass the test. The reliable sign of an editor zoom on
  the game is that the HUD gets bigger while the webcam does not. v3 does not test for that, so the next tool
  version must.
- **Freeze detection is not usable** (1 of 18 decided). Loading screens, menus, maps and outro cards hold as still
  as a freeze while the streamer sits still.
- **Slow motion, hooks, music share and pauses are not checked by eye yet.** Treat them as unverified.

### Techniques confirmed by eye, with times

| Creator | Video | Time (s) | What the frames show |
|---|---|---|---|
| Live Insaan | IGa1yav2LJc (Mimic party) | 9.5 | full-screen webcam in colour cuts to a closer black-and-white shot of the face |
| Live Insaan | IGa1yav2LJc | 1103.3 | zoom on the game (cards and names enlarge) while the webcam stays the same size |
| Live Insaan | IGa1yav2LJc | 115.2, 646.5, 1192.9, 1761.9 | jump cuts that skip to a later round; the corner webcam switches between Live Insaan and the friends playing |
| Live Insaan | MvbjA4vmcLk (Backrooms horror) | 1098.7 | zoom on the game (the valve and its on-screen prompt enlarge), webcam unchanged |
| GamerFleet | yDd-548Hxxg (Mimic party) | 0.1 | opening on an extreme close-up of the face that settles to the full webcam shot |
| GamerFleet | yDd-548Hxxg | 7.6 | full webcam cuts to a smaller, tilted, black-and-white frame |
| Xyaa | AzzM1m3ogqw (Mimic) | 0.07 | opening on a blurred, zoomed-in lobby that settles to the normal view |
| Xyaa | AzzM1m3ogqw | 2423.9 | full-screen webcam punches in closer on the face |
| Xyaa | AzzM1m3ogqw | 85.7, 2084.6 | jump cuts that skip from a menu or results screen to a later round |
| Xyaa | LTWFo3zJtkA (Elden Ring) | about 167–168 | the picture shrinks and goes black-and-white just before "YOU DIED" |
| Xyaa | LTWFo3zJtkA | 174.5 | full-screen TV colour bars after the death, then black, then the boss arena |
| Xyaa | LTWFo3zJtkA | about 306 | an inserted "A Few Moments Later" title card held for about 2 s |
| Techno Gamerz | RHxyCfnHYPg (gas station) | 1482.0 | after an explosion, the webcam is suddenly shown much bigger for the reaction |
| Techno Gamerz | RHxyCfnHYPg | 61.4, 1161.5 | jump cuts to a different place, one through a washed-out white frame |
| Techno Gamerz | 6y23cQpanKA (GTA 6) | 357.7, 2872.4 (and 639.1, 1067.8, 2646.1, 3417.7 from v2) | plain hard jump cuts to a different place or moment |
| Techno Gamerz | both | final 20–30 s | a full-screen outro card with no webcam |
| BeastBoyShub | 4KiJJLR2Cto (Phantom Blade) | 599.4 | a jump cut to a different area |
| CarryisLive | fp1Ywp3MmUU (GTA) | 6.7 | a large meme caption held on screen |

### Second round: jump cuts checked for every creator (2026-11-23)

Once all downloads finished (63 of 64; one Payal Gaming video kept resetting the connection), 4 cuts from one video
of each creator not yet checked were judged by eye. Four automatic picks turned out not to be gameplay, so they are
excluded from the tables: Dynamo Gaming (a makeup-guessing vlog), MortaL (a dumb charades vlog), Payal Gaming (a
Rangoli vlog) and Scout (a challenge filmed outdoors). For MortaL and Scout, their Delta Force videos were checked
instead. Jump-cut precision across everything judged is now 42 of 70 decided (60%), and it varies by creator.
[v3-results.md](v3-results.md) shows a cut rate only for videos whose own sample passed. The cut detector fails on:

- videos with no webcam, where scope zooms, explosions, flashes and game cameras count as cuts (theRadBrad 0 of 4,
  Jonathan Gaming's mobile BGMI 0 of 4, VanossGaming 1 of 4);
- horror and cinematic games, where the game's own blackouts and camera changes look like cuts (CoryxKenshin, the
  Phantom Blade videos);
- frameless cut-out webcams (CarryisLive).

More techniques confirmed by eye in this round:

| Creator | Video | Time (s) | What the frames show |
|---|---|---|---|
| DanTDM | euvUkqQy6gs (Minecraft) | 160.2, 4137.7 | gameplay with a small webcam cuts to a full-screen webcam shot, and back |
| MrBeast Gaming | QF5YpZI1wnk (100 days Skyblock) | 123.9, 1133.6 | a "DAY N" label stays on screen throughout; cuts to "OBJECTIVE" cards over the game |
| MrBeast Gaming | QF5YpZI1wnk | 724.9 | the corner webcam switches to another player |
| Mythpat | S4dShKZqqDc (Roblox) | 313.5, 513.9, 750.0 | a sound-wave graphic over the webcam; the webcam moves sides and switches between the siblings; filmed vlog footage mixed in |
| SovietWomble | UKrwnPEKi5c (Holdfast) | 103.3, 212.5, 493.9 | large outlined comedy captions over the game ("USURPED I SAY", "\*dead\*", "oh my god no!!"); no webcam |
| Total Gaming | mzpTzkcL93E (Free Fire) | 12.3 | full-screen webcam intro with "26 KILLS" and "BOOYAH" graphics |
| Total Gaming | mzpTzkcL93E | 861.6 | gameplay cuts to a shrunk black-and-white frame of the game |
| MortaL | LwnGruokYMI (Delta Force) | 127.8, 429.7, 562.6 | the webcam switches between small, big in a hexagon frame, and full screen |
| Scout | gYFKJ8d5_bE (Delta Force) | 178.4 | a jump cut through a digital-glitch transition frame |
| YesSmartyPie | OFKEXl9DTLY (Minecraft) | 9.1 | full-screen webcam intro cuts to gameplay |
| Jacksepticeye | mAg3rdk6FLw (Happy Wheels) | 1056.0, 1744.1 | a full-screen close-up of his face; one level straight to the next with no loading shown |
| Markiplier | nZbBLm76ZPs (Shift at Midnight) | 4222.8 | a full-screen close-up of him cuts to the game |
| Payal Gaming | 6Fs5GJGDlOY (a vlog, excluded from the tables) | 581.9 | a TV colour-bars transition |

Across both rounds, what is now seen in several channels:

- **The webcam is a working part of the edit, not a fixed corner.** It goes full screen, gets bigger for a
  reaction, switches between players, or moves sides: DanTDM, Markiplier, Jacksepticeye, Techno Gamerz, MortaL,
  YesSmartyPie, Total Gaming, Live Insaan, Mythpat, MrBeast Gaming, GamerFleet and Xyaa.
- **Black-and-white zoom or shrink as a reaction or punchline:** Live Insaan, GamerFleet, Xyaa and Total Gaming.
- **Text on screen:** comedy captions (SovietWomble), a meme caption (CarryisLive), a day counter and objective
  cards (MrBeast Gaming), and intro graphics (Total Gaming).
- **Glitch or colour-bar transitions:** Xyaa (after a death), Scout, and Payal Gaming (in a vlog).
- **Barely cut:** theRadBrad's walkthrough and Nischay Malhan Plays: 0 of 5 sampled cuts real across both.

What this already shows for the editor: a black-and-white zoom or shrink as a reaction or punchline appears in
three channels (Live Insaan, GamerFleet, Xyaa). Webcam close-ups or blow-ups appear in four (Live Insaan,
GamerFleet, Xyaa, Techno Gamerz). In GamerFleet's video it is at the opening rather than after a reaction.
The Xyaa frames at about 167, 231 and 306 s are in `spot-checks/v3/xyaa_LTWFo3zJtkA_holds.png`. In multiplayer, the webcam shown switches between players (Live Insaan).
Death screens get an inserted transition (Xyaa). These are evidence for the `editing-effects` triggers, not for how
often to use them. Frequencies wait for a zoom detector that passes its check by eye.

## 7. Rules for this research

- No timestamp, number or technique goes into a profile unless it is in a file here.
- A video that cannot be downloaded or read is listed with the reason. One upload (0CcSwtGqajY) hit YouTube's
  "confirm you're not a bot" check on a metadata request on 2026-11-23; its title came from the channel list
  instead.
- Profiles hold numbers per video, never one number per creator, because one creator edits games differently.
