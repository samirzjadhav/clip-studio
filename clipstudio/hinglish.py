"""Roman Hinglish spelled the way creators and viewers type it, and the stream's own vocabulary.

The Hinglish speech model (transcribe.HINGLISH_MODEL) was trained on Hindi transliterated by rule, so it writes the
textbook spelling of each Devanagari word: "nahin", "yah", "mainne", "ke lie", "ismen", "chaahie", "achchha". On two
real streams those made up over a tenth of all words. The words themselves were right; only their spelling was not
how anyone types Hinglish ("nahi", "ye", "maine", "ke liye", "isme", "chahiye", "accha").

respell() changes spelling only: one word in, the same word out, so its timing stays exact. It never translates,
never swaps a word for a "better" one and never adds or drops words. A word it does not know stays as heard.

The vocabulary (game names, characters, places, slang, and corrections the user approved) is in vocab.py.
"""
import re

# Textbook spelling -> typed Hinglish. Only forms the model was seen writing, or their direct relatives.
SPELLING = {
    # pronouns and the words around them
    "nahin": "nahi", "yah": "ye", "vah": "wo", "vahi": "wahi", "vo": "wo", "yeh": "ye", "woh": "wo",
    "mainne": "maine", "ham": "hum", "hamen": "humein", "hamne": "humne", "hamaara": "humara", "hamaari": "humari",
    "hamaare": "humare", "hamko": "humko", "hamse": "humse", "hamlog": "humlog",
    "tumhen": "tumhe", "tumhaara": "tumhara", "tumhaari": "tumhari", "tumhaare": "tumhare",
    "unhen": "unhe", "inhen": "inhe", "jinhen": "jinhe", "kinhen": "kinhe",
    "ismen": "isme", "usmen": "usme", "unmen": "unme", "inmen": "inme", "kismen": "kisme", "jismen": "jisme",
    # places and ways
    "yahaan": "yahan", "vahaan": "wahan", "kahaan": "kahan", "jahaan": "jahan",
    "vaise": "waise", "vaisa": "waisa", "vaisi": "waisi", "vaapas": "wapas", "vagairah": "wagairah", "vaqt": "waqt",
    "vajah": "wajah", "vaala": "wala", "vaale": "wale", "vaali": "wali", "vaalon": "walon", "vaada": "wada",
    "savaal": "sawal", "javaab": "jawab", "aavaaz": "awaaz", "havaa": "hawa", "duniyaa": "duniya",
    # doubled consonants written out
    "achchha": "accha", "achchhi": "acchi", "achchhe": "acche", "achchhaa": "accha", "kuchh": "kuch",
    "pichhe": "piche", "pichhla": "pichla", "pichhli": "pichli", "pichhle": "pichle", "puchh": "puch",
    "puchha": "pucha", "puchho": "pucho", "puchhna": "puchna", "puchhta": "puchta", "bachcha": "baccha",
    "bachche": "bacche", "bachchi": "bacchi", "sachchi": "sacchi", "sachcha": "saccha", "sachche": "sacche",
    "uchchha": "ucha",
    # e for the short a before h
    "pahle": "pehle", "pahli": "pehli", "pahla": "pehla", "pahna": "pehna", "pahne": "pehne", "pahni": "pehni",
    "pahan": "pehen", "kahna": "kehna", "kahta": "kehta", "kahte": "kehte", "kahti": "kehti", "rahna": "rehna",
    "rahta": "rehta", "rahte": "rehte", "rahti": "rehti", "bahan": "behen", "bahen": "behen",
    "sahar": "shehar", "lahar": "lehar",
    # -ie, -ae endings: y between the vowels
    "chaahie": "chahiye", "chaahiye": "chahiye", "chahie": "chahiye", "islie": "isliye", "kislie": "kisliye",
    "jislie": "jisliye", "kijie": "kijiye", "dijie": "dijiye", "lijie": "lijiye", "kie": "kiye",
    "gae": "gaye", "gai": "gayi", "aae": "aaye", "aai": "aayi", "lae": "laye", "laai": "layi",
    "jaega": "jayega", "jaegi": "jayegi", "jaenge": "jayenge", "jaoonga": "jaunga", "jaoongi": "jaungi",
    "aaega": "aayega", "aaegi": "aayegi", "aaenge": "aayenge", "paega": "payega", "paegi": "payegi",
    "paenge": "payenge", "laega": "layega", "khaega": "khayega", "jaie": "jaiye", "aaie": "aaiye",
    "baithie": "baithiye", "dekhie": "dekhiye", "sunie": "suniye", "bataie": "bataiye",
    # the unsaid a, written out
    "dekhana": "dekhna", "dekhate": "dekhte", "dekhata": "dekhta", "dekhati": "dekhti", "samajhana": "samajhna",
    "samajhata": "samajhta", "samajhate": "samajhte", "khelana": "khelna", "khelate": "khelte", "khelata": "khelta",
    "nikalana": "nikalna", "bolate": "bolte", "bolata": "bolta", "sochata": "sochta", "sochate": "sochte",
    "ekadam": "ekdam", "khatm": "khatam",
    # long vowels typed short
    "shaayad": "shayad", "zyaada": "zyada", "jyaada": "zyada", "kaaphi": "kaafi", "saamne": "samne",
    "oopar": "upar", "haalaanki": "halanki", "baraabri": "barabari", "baraabar": "barabar",
    "lagaaya": "lagaya", "banaaya": "banaya", "bataaya": "bataya", "bulaaya": "bulaya", "dikhaaya": "dikhaya",
    "samjhaaya": "samjhaya", "chalaaya": "chalaya", "uthaaya": "uthaya", "hataaya": "hataya", "ghumaaya": "ghumaya",
    "loonga": "lunga", "loongi": "lungi", "doonga": "dunga", "doongi": "dungi", "karoonga": "karunga",
    "karoongi": "karungi", "kyon": "kyu", "kyonki": "kyunki", "chiz": "cheez", "chizen": "cheezein",
    "jivan": "jeevan", "munh": "muh", "hazaar": "hazar", "tyohaar": "tyohar",
    "aaraam": "aaram", "ladaai": "ladai", "padhaai": "padhai", "kamaai": "kamai",
    "bhaai": "bhai",
}
# A spelling that depends on the next word: "sikh raha hoon" is seekh (learning), "ke lie" is liye.
GIVEN = {"kar", "de", "bata", "dikha", "chhod", "bhej", "laga", "daal", "rakh", "maar", "khila", "pila", "sikha",
         "samjha", "sun", "bol", "likh", "pakad", "uda", "bacha", "jala", "bana", "utha", "pahuncha", "dila", "kara"}
AFTER = {"lie": ({"ke", "ki", "kis", "is", "us", "jis", "kiske", "iske", "uske", "mere", "tere", "apne", "unke",
                  "inke", "hamare", "humare", "tumhare", "aapke"}, "liye"),
         "die": (GIVEN, "diye")}       # "kar die" is diye; on its own "die" is the English word
BEFORE = {"sikh": ({"raha", "rahe", "rahi", "liya", "lo", "le", "na", "ta", "te", "ti", "gaya", "gaye", "jao"},
                   "seekh")}
WORD = re.compile(r"^(\W*)([\w']+)(\W*)$")


def _case(like, word):
    if like.isupper() and len(like) > 1:
        return word.upper()
    if like[:1].isupper():
        return word[:1].upper() + word[1:]
    return word


def spell(word, before="", after=""):
    """One word in typed-Hinglish spelling, punctuation and capitals kept. before/after: its neighbours."""
    m = WORD.match(word)
    if not m:
        return word
    lead, core, tail = m.groups()
    low = core.lower()
    new = SPELLING.get(low, low)
    if low in AFTER and _bare(before) in AFTER[low][0]:
        new = AFTER[low][1]
    if low in BEFORE and _bare(after) in BEFORE[low][0]:
        new = BEFORE[low][1]
    if new == low:
        return word
    return lead + _case(core, new) + tail


def _bare(word):
    return re.sub(r"[^\w']", "", word or "").lower()


def respell(words):
    """[{"w","s","e",...}] with each word in typed-Hinglish spelling. A changed word keeps what was heard in "h"."""
    out = []
    for i, w in enumerate(words):
        before = words[i - 1]["w"] if i else ""
        after = words[i + 1]["w"] if i + 1 < len(words) else ""
        new = spell(w["w"], before, after)
        if new != w["w"]:
            w = dict(w, w=new, h=w.get("h", w["w"]))
        out.append(w)
    return out


def respell_text(text):
    """A title or any text: each word in typed-Hinglish spelling."""
    tokens = (text or "").split(" ")
    return " ".join(spell(t, tokens[i - 1] if i else "", tokens[i + 1] if i + 1 < len(tokens) else "")
                    for i, t in enumerate(tokens))


VERSION = 1     # raise when SPELLING changes in a way saved clips should get too


def respell_library(library, settings):
    """Once per spelling version: the clips saved with the textbook spelling get the typed one, words and titles.
    Spelling only, so timings and every word stay; what was heard is kept in "h". Returns how many clips changed."""
    if settings.get("hinglish_spelling") == VERSION:
        return 0
    changed = 0
    for session in library.sessions():
        for clip in library.clips(session["id"]):
            fields = {}
            words = respell(clip["words"] or [])
            if words != clip["words"]:
                fields["words"] = words
            title = respell_text(clip["title"])
            if title != clip["title"]:
                fields["title"] = title
            if fields:
                library.update_clip(clip["id"], **fields)
                changed += 1
    settings.set("hinglish_spelling", VERSION)
    return changed
