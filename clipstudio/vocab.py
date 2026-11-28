"""The stream's vocabulary: game names, characters, places, weapons, slang, and the user's own corrections.

Speech models spell names they never learnt by ear: "Luziya" for Lucia, "Lamaar" for Lamar. check() compares what
was heard with the game's vocabulary by sound (a key that ignores how Hinglish spells the same sound: aa/a, ee/i,
w/v, ph/f, doubled letters) and sorts what it finds:

- sure: sounds almost exactly like a vocabulary term. The caller still checks it against the audio
  (transcribe.verify) before the word is changed, and what was heard is kept in "h".
- maybe: sounds a bit like one. Nothing changes; the word is flagged for review with the suggestion.

Common Hindi and English words are never matched ("jaisan" stays, it is not Jason), and nothing is ever corrected to
a term from another game. Corrections the user approves in the review desk are remembered (remember()) and applied
on every later stream as they are, since the user heard them.
"""
import json
import os
import re

from .paths import data_dir

# Every stream: platforms, streaming and gaming slang, spelled the way creators write them.
COMMON = ("YouTube", "Twitch", "Instagram", "Discord", "PlayStation", "PS5", "Xbox", "Steam", "Epic Games", "Nvidia",
          "superchat", "Super Chat", "membership", "subscribe", "stream", "streamer", "lobby", "loot", "spawn", "respawn",
          "checkpoint", "cutscene", "NPC", "glitch", "ping", "FPS", "headshot", "noob", "camper", "clutch", "revive",
          "knock", "knocked", "teammate", "squad", "boss fight", "side quest", "gameplay", "trailer", "DLC",
          "speedrun", "Rockstar", "Ubisoft", "backstab", "parry", "combo", "stagger", "dodge", "finisher", "Capcom",
          "Onimusha", "Devil May Cry", "Ghost of Tsushima", "Black Myth Wukong", "Nioh", "Lies of P", "Stellar Blade",
          "Soulslike")
GAMES = {
    "gta6": ("Lucia", "Jason", "Jason Duval", "Lucia Caminos", "Vice City", "Leonida", "Leonida Keys",
             "Port Gellhorn", "Ambrosia", "Grassrivers", "Mount Kalaga", "Cal Hampton", "Boobie Ike",
             "Dre'Quan Priest", "Real Dimez", "Raul Bautista", "Brian Heder", "GTA 6"),
    "gta5": ("Los Santos", "Blaine County", "Sandy Shores", "Paleto Bay", "Vinewood", "Vespucci", "Franklin",
             "Michael", "Trevor", "Lester", "Lamar", "Chop", "Simeon", "Amanda", "Tracey", "Jimmy", "Cayo Perico",
             "Diamond Casino", "Oppressor", "Kosatka", "Ammu-Nation", "Los Santos Customs", "heist", "LSPD", "GTA 5",
             "GTA Online"),
    "phantomblade": ("Phantom Blade", "Phantom Blade Zero", "Soul", "S-Game", "kung fu", "wuxia"),
    "valorant": ("Valorant", "Jett", "Reyna", "Sage", "Omen", "Phoenix", "Raze", "Sova", "Killjoy", "Cypher",
                 "Viper", "Brimstone", "Breach", "Skye", "Yoru", "Astra", "KAY/O", "Chamber", "Neon", "Fade",
                 "Harbor", "Gekko", "Deadlock", "Iso", "Clove", "Vyse", "Tejo", "Waylay", "Vandal", "Phantom",
                 "Operator", "Sheriff", "Spectre", "Marshal", "Odin", "spike", "defuse", "Ascent", "Bind", "Haven",
                 "Split", "Icebox", "Breeze", "Fracture", "Pearl", "Lotus", "Sunset", "Abyss"),
    "bgmi": ("BGMI", "Erangel", "Miramar", "Sanhok", "Vikendi", "Livik", "Pochinki", "Georgopol", "M416", "AKM",
             "Groza", "AWM", "Kar98", "UMP", "airdrop", "chicken dinner"),
    "pubg": ("PUBG", "Erangel", "Miramar", "Sanhok", "Vikendi", "Pochinki", "M416", "AKM", "Groza", "AWM", "Kar98",
             "airdrop", "chicken dinner"),
    "freefire": ("Free Fire", "Bermuda", "Purgatory", "Kalahari", "Booyah", "gloo wall"),
    "minecraft": ("Minecraft", "Creeper", "Enderman", "Nether", "Netherite", "Ender Dragon", "villager",
                  "redstone"),
    "hogwarts": ("Hogwarts", "Hogwarts Legacy", "Hogsmeade"),
}
# Words that look like names to the matcher but are everyday Hinglish or English.
PROTECTED = set("""
hai hain nahi nahin to toh bhai the you kya raha main bhi par ke mein se hi kar ki hoon ho ko tha mere na ek game are
do ka is rahi abhi aa yaar haan ok rahe and aur it accha kuch gaya maine aise this lag for but in that thik stream le
phir pata welcome oh on isme pehle liye chal gaadi sahi go jo thi me baat be hum dekho of wala ja diya man up know sakte
de karna like not your bahut no good ab badhiya am can by baar idhar wahi what just kyu paas we thoda get sa hoga they
aap kahan aisa haal khel mujhe my yeah thank jaana kaise hua so out hota gayi karo will got baad kaun aaj kal all kiya
karta train chala mera back time yahan jaata ruk here log kisi upar guys dikh iske right mat tak tum hogi see how karte
paise too hume koi shayad karne sakta yes way uske lo deta have us liya usko samne sab ruko kaam meri bol black cheez
laga sir poora bas change there uska minute isliye iski saath hazar ghar thodi naam aaya come wale wali pasand dekha ya
maar chat ne jao free bola phone usme light who isko wahan char even with doon bana batao try now he kyunki padega zyada
abe red aayi agar tumhe fire want kaafi li lagega daal atak bill sun son sone soon season reason jaise jaisa
lambi lamba frank raise race jet split ice
""".split())
PROTECTED |= {"voice", "band", "leather", "astro"}


def _protect_spellings():
    from .hinglish import SPELLING
    PROTECTED.update(v.lower() for v in SPELLING.values())


_protect_spellings()            # every word the spelling list writes is an everyday word
SURE, MAYBE = .86, .72
RESPELL = .6                # a remembered fix this close in sound is a spelling, applied as it is      # sound similarity for a correction, and for a suggestion only
SHORTEST = 4                # letters in a term's sound key: shorter names match too much
SHORT = 6                   # a lower-case term (slang: "ping") this short is only matched when it sounds the same
DIGITS = re.compile(r"\d+")


def sound(text):
    """A sound key: the same for spellings of one sound ("Luziya", "Lucia" -> "lusia"; "vaala", "wala" -> "vala")."""
    s = re.sub(r"[^a-z0-9]", "", text.lower())
    for a, b in (("ph", "f"), ("w", "v"), ("ck", "k"), ("q", "k"), ("x", "ks"), ("z", "s"), ("ce", "se"),
                 ("ci", "si"), ("c", "k"), ("kh", "k"), ("ee", "i"), ("oo", "u"), ("aa", "a"), ("ou", "u"),
                 ("y", "i"), ("th", "t"), ("dh", "d"), ("sh", "s"), ("ii", "i"), ("h", "")):
        s = s.replace(a, b)         # h last: breathy and silent h ("honi munh shaah" is Onimusha)
    s = re.sub(r"(.)\1+", r"\1", s)
    return s


def skeleton(key):
    return re.sub(r"[aeiou]", "", key)


def close_enough(key, tkey):
    """A short name ("Sage", "Raze", "Jason") sounds like a heard word only when it starts the same and has the same
    consonants: "Jaison" is Jason, but "saare" is not Sage and "base" is not Raze."""
    bones = skeleton(tkey)
    return key[:1] == tkey[:1] and skeleton(key) == bones and len(bones) >= 2


def similarity(a, b):
    """1 for the same sound key, 0 for nothing in common (edit distance over the longer key)."""
    if not a or not b:
        return 0.0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        row = [i]
        for j, cb in enumerate(b, 1):
            row.append(min(prev[j] + 1, row[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = row
    return 1 - prev[-1] / max(len(a), len(b))


def user_file():
    return os.path.join(data_dir(), "vocabulary.json")


def user_vocab():
    """{"replace": {heard (lower case): written}, "terms": [words of this creator]} the user approved."""
    try:
        with open(user_file(), encoding="utf-8") as f:
            data = json.load(f)
        return {"replace": dict(data.get("replace") or {}), "terms": list(data.get("terms") or [])}
    except (OSError, ValueError, AttributeError):
        return {"replace": {}, "terms": []}


def remember(pairs, terms=()):
    """Saves approved corrections [(heard, written)] and terms, for every later stream.

    A fix that sounds like what was heard ("loosie" -> Lucia, "gameonsamir" -> GAMEONSAMIR) is a spelling: it is
    applied as it is from now on. One that sounds nothing like it ("Accept" -> backstab) was a mishearing of that one
    moment; replacing every later "accept" would be wrong, so the written word becomes one of the user's terms
    instead, for the name check and the second listen to find."""
    data = user_vocab()
    for heard, written in pairs:
        heard, written = heard.strip(), written.strip()
        if not heard or not written or heard == written:
            continue
        if similarity(sound(heard), sound(written)) >= RESPELL and heard.lower() not in PROTECTED:
            data["replace"][heard.lower()] = written
        elif written not in data["terms"]:
            data["terms"].append(written)
    for term in terms:
        if term.strip() and term.strip() not in data["terms"]:
            data["terms"].append(term.strip())
    tmp = user_file() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, user_file())
    return data


def forget(heard):
    """Drops one remembered correction."""
    data = user_vocab()
    data["replace"].pop(heard.strip().lower(), None)
    with open(user_file(), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def terms_for(game_key):
    """The vocabulary of a stream of this game: its own terms, the common ones, every game's name (creators compare
    games) and the user's."""
    from .games import GAMES as ALL, name_of
    titles = [name_of(k) for k in ALL if k not in ("other", "irl", "justchatting", "podcast", "music", "art",
                                                    "coding", "cooking", "fitness", "study", "reaction",
                                                    "sportswatch", "retro", "horror", "pop")]
    return list(GAMES.get(game_key or "", ())) + list(COMMON) + titles + user_vocab()["terms"]


def hints(game_key):
    """Words to listen for again, short enough for the model's hint (about 200 tokens): the game's own, the user's,
    then the common ones."""
    out, size = [], 0
    for term in list(GAMES.get(game_key or "", ())) + user_vocab()["terms"] + list(COMMON):
        if term not in out and size + len(term) + 2 <= 600:
            out.append(term)
            size += len(term) + 2
    return out


def _bare(word):
    return re.sub(r"[^\w'/-]", "", word)


def apply_user(words):
    """The user's approved corrections, applied as they are. Returns the words; changed ones keep "h"."""
    replace = user_vocab()["replace"]
    if not replace:
        return words
    out = []
    for w in words:
        m = re.match(r"^(\W*)(.*?)(\W*)$", w["w"])
        lead, core, tail = m.groups()
        new = replace.get(core.lower())
        if new and new != core:
            w = dict(w, w=lead + new + tail, h=w.get("h", w["w"]))
        out.append(w)
    return out


def check(words, game_key):
    """Words that sound like a vocabulary term but are spelled otherwise.

    Returns [{"i": first word, "n": how many words, "term": ..., "score": ..., "sure": bool}], best first, never two
    overlapping. Exact spellings (any capitals) are left alone."""
    terms = [(t, sound(t), len(t.split())) for t in terms_for(game_key)]
    terms = [(t, k, n) for t, k, n in terms if len(k) >= SHORTEST]
    known = {t.lower() for t, _, _ in terms}
    proper = {t.lower(): t for t, _, _ in terms if t != t.lower()}     # names: "Jason", "Free Fire"
    stems = [t for t in known if len(t) >= SHORTEST]
    found = []
    for i in range(len(words)):
        for n in (1, 2, 3):
            if i + n > len(words):
                break
            heard = [_bare(w["w"]) for w in words[i:i + n]]
            if not all(heard) or all(h.lower() in PROTECTED for h in heard) or (n == 1 and heard[0].lower() in
                                                                                PROTECTED):
                continue                # everyday words are never a name alone ("muh" may be part of "Onimusha")
            text = " ".join(heard)
            key = sound(text)
            low_text = text.lower()
            if low_text in proper and text != proper[low_text] and len(proper[low_text].split()) == n:
                found.append({"i": i, "n": n, "term": proper[low_text], "score": 1.0, "sure": True, "case": True})
                continue                # the name as heard, only its capitals: nothing to check against the audio
            if len(key) < SHORTEST or low_text in known or (n == 1 and any(low_text.startswith(t) for t in stems)):
                continue                # a term already ("steam" is Steam), or one with an ending ("streams")
            for term, tkey, tn in terms:
                low = term.lower()
                if not 0 <= n - tn + 1 <= 3 or text.lower() == low:      # a name may be heard as up to 3 pieces
                    continue
                if DIGITS.findall(text) != DIGITS.findall(term):
                    continue            # "GTA 5" is never GTA 6, "PlayStation 6" never just PlayStation
                if n == 1 and low.startswith(low_text):
                    continue            # a cut-off word ("stream" heard, "streamer" meant): too close to call
                score = similarity(key, tkey)
                least = SURE if n != tn or (len(tkey) < SHORT and term == low) else MAYBE
                if score < SURE and len(tkey) < SHORT and not close_enough(key, tkey):
                    continue
                if score >= least:
                    found.append({"i": i, "n": n, "term": term, "score": round(score, 3), "sure": score >= SURE})
    found.sort(key=lambda f: (-f["score"], -f["n"]))
    taken, out = set(), []
    for f in found:
        span = set(range(f["i"], f["i"] + f["n"]))
        if span & taken:
            continue
        taken |= span
        out.append(f)
    return out


def replace(words, i, n, term):
    """words with words[i:i+n] written as term, timed over the same stretch. What was heard is kept in "h"."""
    span = words[i:i + n]
    heard = " ".join(w.get("h", w["w"]) for w in span)
    tail = re.search(r"[.,!?;:]+$", span[-1]["w"])
    parts = term.split()
    a, b = span[0]["s"], span[-1]["e"]
    if len(parts) == n:
        new = [dict(w, w=p, h=w.get("h", w["w"])) for w, p in zip(span, parts)]
    else:
        step = (b - a) / len(parts)
        new = [{"w": p, "s": round(a + k * step, 3), "e": round(a + (k + 1) * step, 3), "h": heard if k == 0 else ""}
               for k, p in enumerate(parts)]
    if tail:
        new[-1]["w"] += tail.group(0)
    for w in new:
        w.pop("u", None)
        w.pop("maybe", None)
    return words[:i] + new + words[i + n:]
