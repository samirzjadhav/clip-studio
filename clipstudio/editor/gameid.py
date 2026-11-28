"""Which game a recording shows, which editing category that is, how sure, and on what evidence.

Evidence is tried in order, and the first that answers wins:
    1. the game set for this stream in Clip Studio (by you, or by analysis from Settings' main game);
    2. a game the stream's title names (games.guess);
    3. a user profile that names the game in its "games" list, matched in the title;
    4. what analysis read off the screen: boss health bars and death screens point to a souls-like.
Below CONFIDENT the long video section asks you to pick the game. An image model was considered for step 4 (task
2.6) and is only added if it passes its accuracy check.
"""
import re

from .. import games

CONFIDENT = .6
CRIME = ("gta5", "gta6", "gtasa", "gtavc", "gta4")
SURVIVAL = ("minecraft", "terraria", "rust", "ark", "palworld", "valheim", "subnautica")
PARTY = ("roblox", "amongus", "fallguys", "peak")
SIMS = ("ets2", "sims", "stardew")
KIND = {"royale": "battle-royale", "shooter": "competitive-shooter", "moba": "moba", "fighting": "fighting",
        "horror": "horror", "sports": "sports", "story": "story", "classic": "story", "stream": "non-game",
        "sandbox": "survival-crafting"}


def category_of(key):
    """The editing category for a games.py key; "general" for no game."""
    if not key:
        return "general"
    if key in games.SOULS:
        return "souls-like"
    for keys, category in ((CRIME, "open-world-crime"), (SURVIVAL, "survival-crafting"),
                           (PARTY, "multiplayer-party"), (SIMS, "simulator")):
        if key in keys:
            return category
    if key in games.RACING:
        return "racing"
    return KIND.get(games.GAMES.get(key, {}).get("kind", ""), "general")


def words(text):
    return " %s " % re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def screen_hint(screens):
    """('souls-like', why) when the saved screen reads show boss health bars and death screens, else None."""
    if not screens or not len(screens.get("times", [])):
        return None
    from .. import screen
    bars = screen.runs(screen.smoothed(screens["top"]) > screen.BAR_ON, screens["times"], 10)
    deaths = screen.deaths(screens)
    if bars and len(deaths):
        return "souls-like", "boss health bars (%d) and death screens (%d) were read off the screen" % (
            len(bars), len(deaths))
    return None


def identify(session, profiles=None, screens=None):
    """{"game", "name", "category", "confidence", "evidence", "ask"} for a session row (needs "game" and "name")."""
    session = {k: session[k] for k in session.keys()} if hasattr(session, "keys") else dict(session)
    chosen = games.key_of(session.get("game") or "")
    if chosen:
        return result(chosen, category_of(chosen), .95, "the game set for this stream: %s" % games.name_of(chosen))
    named = games.guess(session.get("name") or "")
    if named and named in games.GAMES and named != "other":
        return result(named, category_of(named), .75, "the title names %s" % games.name_of(named))
    title = words(session.get("name"))
    for category, profile in (profiles or {}).items():
        for alias in profile.get("games", []):
            if words(alias) != "  " and words(alias) in title:
                return result("", category, .7, "the title names \"%s\", listed in the %s profile (%s)" % (
                    alias, profile.get("name", category), profile.get("file", "")), name=alias)
    hint = screen_hint(screens)
    if hint:
        return result("", hint[0], .4, hint[1])
    return result("", "general", .0, "nothing identified the game: the title names none and no game is set")


def result(key, category, confidence, evidence, name=""):
    return {"game": key, "name": name or (games.name_of(key) if key else ""), "category": category,
            "confidence": confidence, "evidence": evidence, "ask": confidence < CONFIDENT}
