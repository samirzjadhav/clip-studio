"""The game's own announcer lines, taken out of local captions.

Valorant's announcer talks in English over every round ("1 enemy remaining", "Spike planted", "Last round before the
switch"), and a speech model writes it down like the streamer's words. Gemini is told to skip it; for the local models
and Groq these fixed lines are recognised here and dropped word by word, so the streamer's own words around them stay.
"""
import re

LINES = (
    "enemy remaining", "enemies remaining", "last player standing", "player standing", "layer standing",
    "live ammunition", "live munition", "spike planted", "spike down",
    "spike defused", "spike detonated", "last round before the switch", "we cannot keep our goods after this",
    "cannot keep our goods", "spend all", "match point", "switching sides", "round won", "round lost",
    "buy phase", "one minute remaining", "thirty seconds remaining",
)
COUNTS = {"1", "2", "3", "4", "one", "two", "three", "four", "won", "to", "too"}     # "1 enemy" is often heard "won enemy"
SAME = 5                # letters that must match: "standing" heard as "stand", "planted" as "plant"


def _token(word):
    return re.sub(r"[^\w]", "", word.lower())


def _match(heard, wanted):
    return heard == wanted or (len(wanted) >= SAME and len(heard) >= SAME - 1 and heard[:SAME] == wanted[:SAME])


PHRASES = sorted((tuple(line.split()) for line in LINES), key=len, reverse=True)


def drop(words):
    """words ([{"w","s","e"}]) without the announcer's lines."""
    tokens = [_token(w["w"]) for w in words]
    gone = set()
    i = 0
    while i < len(tokens):
        for phrase in PHRASES:
            n = len(phrase)
            if i + n <= len(tokens) and all(_match(tokens[i + k], phrase[k]) for k in range(n)):
                gone.update(range(i, i + n))
                if phrase[0].startswith("enem") and i and tokens[i - 1] in COUNTS:
                    gone.add(i - 1)
                i += n - 1
                break
        i += 1
    return [w for k, w in enumerate(words) if k not in gone]
