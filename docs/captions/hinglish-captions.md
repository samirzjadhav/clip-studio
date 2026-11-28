# Hinglish captions: what was wrong and what changed

Measured on GAMEONSAMIR's own streams (GTA VI Pt.5, 179 min; Phantom Blade Zero, 69 min), with the caption setting
the app was using: the **Hinglish** speech model (Oriserve Whisper-Hindi2Hinglish Apex, on the CPU).

## Why the captions were inaccurate

| Problem | Evidence | Cause |
|---|---|---|
| Misspelled Hinglish | "nahin" ×291, "yah" ×157, "vah" ×108, "mainne" ×43, "ismen" ×34, "ke lie" ×34, "vaala", "kyon", "chaahie", "shaayad", "achchha", "kuchh", "kaaphi"… over a tenth of all words | The model was trained on Hindi transliterated by rule, so it writes the textbook spelling of each Devanagari word, not how Hinglish is typed |
| Names misheard | "Luziya"/"loosiya" for Lucia, "Jaison" for Jason, "White city" for Vice City, "Play station" | Proper nouns the model never learnt; game word hints were switched off for this model |
| Captions before the speech | 6.9% of words started in the pause before them | Whisper's word starts often begin in the silence before a word |
| Timing lost after an edit | changing one word re-timed the whole line evenly | the transcript editor spread every word over the clip when the word count changed |
| Lines split phrases | "bhai usko knock kar / diya" | lines broke after 4 words wherever that fell |
| Creator's own "subscribe" lines dropped | any line containing "subscribe" was thrown away | a filter for Whisper's invented "subscribe" in silence |
| Music written as words | "DDDDDDDDDDDD" at the start of a clip | music read as speech |

Checked and **not** a cause:

- **The model itself.** Large-v3 (Studio quality) was clearly worse on the same audio ("tray", "vyuars", "kavart",
  "pen kilar" for painkiller). The Hinglish model heard the words right; it spelled them the textbook way.
- **Its word-timing heads.** Switching them to large-v3-turbo's moved word starts by at most 0.06 s over 279 words,
  so that change was dropped.
- **Removing game sound first** (Demucs) changed one word in six 30-second windows, so it stays off for this model.

## What changed (the existing pipeline, no second caption system)

1. **Typed-Hinglish spelling** (`clipstudio/hinglish.py`). One word in, the same word out, so timing stays exact.
   It never translates, adds or drops words: nahin→nahi, yah→ye, mainne→maine, ke lie→ke liye, kar die→kar diye
   (English "die" stays), chaahie→chahiye, achchha→accha. Every provider's words go through it (Hinglish model,
   Studio, Gemini, Groq). Saved clips were respelled once when the app opened, and what was heard is kept.
2. **Game vocabulary and names** (`clipstudio/vocab.py`). GTA 5/6, Valorant, BGMI/PUBG, Free Fire, Minecraft, Hogwarts
   Legacy, Phantom Blade and common gaming and streaming words. A heard word that sounds like a name is only changed
   when **the audio agrees**: the stretch is read again with the name as a hint, and the name must come back.
   Otherwise the word stays as heard and is underlined "might be Lucia" for you to decide. Numbers must match ("GTA 5"
   is never GTA 6), and everyday words are never treated as names.
3. **Words to check.** Words the model gave under 35% confidence (about 2% of words) and possible names are
   underlined in amber in the review desk. Hovering shows what was heard; *Next to check* selects the word and plays
   it.
4. **Your corrections are remembered.** After you fix words, *Remember: Luziya → Lucia…* saves them, and later
   streams write them your way. Stored in `vocabulary.json` in the app's data folder.
5. **Sync.** A word starting in the pause moves to where its speech begins (Silero speech detection): words starting
   in silence went from 6.9% to 0.6%, with a median move of 0.28 s and none over 0.42 s. Editing a word keeps every
   other word's exact timing; a changed word takes the time of the word it replaced.
6. **Lines keep phrases together.** "bhai usko / knock kar diya / aur phir hum log / nikal gaye".
7. "subscribe" is only dropped when the line is short and doubtful, and music junk like "DDDDDDDD" is dropped.
   Screams like "Aaaaah" and laughter stay.

## Before and after (real clips, GTA VI stream)

> **Before:** Main nahin aaya tha video agar check out karna. Play station recently li hai abhi. Nabbe hazaar pukhe ek
> game ke lie milk karna to banta hai. Is game ko milk karoonga main. … Thoda sa tumhen feel bhi hoga but you know
> karenge ham.
>
> **After:** Main nahi aaya tha video ke liye check out karna. PlayStation recently li hai abhi. Nabbe hazar pukhe ek
> game ke liye milk karna to banta hai. Is game ko milk karunga main. … Thoda sa tumhe feel bhi hoga but you know
> karenge hum.

> **Before:** Free fire vaala maja hi nahin hai. Detail yaar. Luziya ka chhota bhai lag raha tha thumbnail mein.
>
> **After:** Free fire wala maja hi nahi hai. Detail yaar. Lucia ka chhota bhai lag raha thumbnail mein.
> ("Luziya" → Lucia confirmed by listening again.)

> **Before:** To mainne Jesen ki hi nahin banvai to Lucie to door hai.
>
> **After:** To maine Jesen ki hi nahi banvai to looshiya to door hai. ("looshiya" underlined: *might be Lucia*. The
> audio did not confirm it, so it was not guessed.)

## Onimusha and backstab (Phantom Blade Zero, 10:00)

You pointed out that "honi muh shaah" is **Onimusha**, and that you also said **backstab** there.

- **Onimusha** is now in the vocabulary, along with other games people compare, every game the app knows, and combat
  words (backstab, parry, combo, stagger). A name heard in up to three pieces is matched by sound ("honi munh shaah",
  "honi musha"), and silent or breathy h is ignored. The audio check listens with 3 s of context, since shorter
  snippets made Whisper loop ("vahi vahi vahi"). Once one place is confirmed, the same sound elsewhere in the clip
  counts too. Result on the real stretch: all three became Onimusha, confirmed by the audio, with their timing kept.
- **backstab** came out as "Accept", "Pacific", "back step" or "Special" depending on the run. Whisper also timed it
  at 10:05.7, though it is said at about 10:20.7, just before "karna hai kya". Hinting the game's words for the whole
  pass did find it, but changed 23% of all words over 8 windows and dropped a whole passage, so it is not used. What
  happens now:
  - the word is underlined when the model was unsure of it;
  - a word stretched over a long silence moves to where it is said;
  - fixing it in the review desk and pressing Remember saves "backstab" as one of your words. It is not saved as an
    "accept" → "backstab" swap: a fix that sounds nothing like what was heard is never applied blindly to later
    streams.

## Providers

| Provider | Hinglish | Cost | Status |
|---|---|---|---|
| Hinglish model (local) | best of the local models on these streams | free | default, kept |
| Studio, large-v3 (local) | worse: Devanagari, then romanised | free | kept for other languages |
| Gemini | writes typed Hinglish; phrase timings only | free tier, rate limited | kept, opt-in |
| Groq Whisper | large-v3 in the cloud | free tier | kept as Gemini's backup |
| Sarvam Saaras | made for Indian code-mixed speech | about ₹30 per audio hour ([pricing](https://docs.sarvam.ai/api/getting-started/pricing)) | **not added**: paid, and needs your budget OK and an API key |

All providers return the same word list, so adding Sarvam later is one more module beside `groqcaption.py`.

## Not done yet

- **Overlapping speakers** need speaker separation (pyannote, waiting on its access token).
- **Stylish captions that emphasise key words** and **Devanagari or mixed-script output** with the Hinglish model:
  the existing presets, fonts, highlights and animations are unchanged.
- No hand-checked word error rate yet. That needs a few clips typed out exactly as said.
