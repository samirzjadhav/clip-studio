"""Finds candidate moments. Pure numpy, no model needed, so it finishes in seconds even on a 4-hour stream.

Every signal is measured against the stream's own recent past, because "loud" and "busy chat" mean different
things on different channels. A signal with no data simply drops out, so quiet streams still get a shortlist.
"""
import re

import numpy as np

from . import games

BASELINE = 301          # seconds of rolling context
MIN_GAP = 20            # two moments closer than this are the same moment
LEAD_SHARE = 0.72       # most of a clip sits before the peak, so the setup survives
DEAD_AIR = 6            # most seconds of silence allowed before the first word
REACTION = 5            # a reaction lasts at least this long after its peak
HYPE = re.compile(r"\b(lol+|lmao+|kek\w*|omega\w*|pog\w*|clip\s*(it|that)?|w+|l+|no\s*way|wtf|omg|gg+|haha+|"
                  r"bhai+|arre+|kya\s*baat|op+|mast|gajab)\b|[😂🤣💀🔥😱]", re.I)
VOICE = re.compile(r"\b(no+\s*way|oh\s*my\s*god|what+|let'?s\s*go+|holy|bro+|are\s*you\s*kidding|wow+|"
                   r"bhai+|arre+|kya|chal+|maar|gaya|gayi|nahi+|oh\s*no+)\b|भाई|अरे|क्या|नहीं|गया", re.I)
BURST = 14              # kills this close together are one moment
KILL_SCORE = {0: 1.5, 1: 3.5, 2: 6.0, 3: 8.0, 4: 9.5, 5: 11.0}
KILL_NAME = {1: "Kill", 2: "Double kill", 3: "Triple kill", 4: "Quadra kill", 5: "Ace"}
LAUGH_MIN = 0.15        # YAMNet laughter score. 99.9% of a real stream sat under 0.26, so this is already rare
WEIGHTS = {"funny": 1.0, "kills": 1.0, "deaths": 1.0, "hype": 1.0}
SHARE = 4               # each wanted kind keeps at least 1/SHARE of the shortlist, when that many exist
SHORTEST, LONGEST = 12, 59


def robust_z(series, window=BASELINE):
    """How unusual each second is against a rolling median, in spread units. Outliers cannot inflate the baseline."""
    x = np.asarray(series, dtype=np.float64)
    n = x.size
    if n == 0:
        return x
    step = max(window // 15, 1)
    probes = np.arange(0, n, step)
    half = window // 2
    med = np.empty(probes.size)
    spread = np.empty(probes.size)
    for i, p in enumerate(probes):
        part = x[max(p - half, 0):p + half + 1]
        m = np.median(part)
        med[i] = m
        spread[i] = np.median(np.abs(part - m))
    grid = np.arange(n)
    med = np.interp(grid, probes, med)
    spread = np.interp(grid, probes, spread) * 1.4826
    floor = max(float(np.std(x)) * 0.25, 1e-6)
    return (x - med) / np.maximum(spread, floor)


def smooth(series, width=5):
    series = np.asarray(series, dtype=np.float64)
    if series.size == 0:
        return series
    kernel = np.hanning(width + 2)[1:-1]
    return np.convolve(series, kernel / kernel.sum(), mode="same")


def chat_series(times, length, weights=None):
    out = np.zeros(length)
    idx = np.floor(np.asarray(times, dtype=np.float64)).astype(np.int64)
    keep = (idx >= 0) & (idx < length)
    values = 1.0 if weights is None else np.asarray(weights, dtype=np.float64)[keep]
    np.add.at(out, idx[keep], values)
    return out


def estimate_lag(loud, chat, low=2, high=40, default=10.0):
    """Viewers react after the moment. Learn this channel's delay by sliding chat over the audio."""
    n = min(len(loud), len(chat))
    if n < high * 4 or np.count_nonzero(chat[:n]) < 30:
        return default
    a = np.clip(robust_z(loud[:n]), 0, None)
    b = smooth(chat[:n], 5)
    a = a - a.mean()
    b = b - b.mean()
    denom = float(np.linalg.norm(a) * np.linalg.norm(b)) or 1.0
    best, best_score = default, 0.0
    for lag in range(low, high + 1):
        score = float(np.dot(a[:n - lag], b[lag:])) / denom
        if score > best_score:
            best, best_score = float(lag), score
    return best if best_score > 0.08 else default


GUN_FULL = .4           # YAMNet gunfire/explosion score at which a second counts as all gunfire
SHOUT_FULL = .08        # a shout this strong counts fully (reaction() uses the same scale)
CHEER_FULL = .1
VOICE_WEIGHT = 2.5      # the most a shout adds to the hype curve, in spread units like the audio lane
# With the picture known (analyze.picture_lanes), loudness over an idle picture (a lobby, a menu, waiting) keeps only
# IDLE_LOUD of its weight, loudness over an ordinary picture AUDIO_QUIET, and over a busy picture (a loud fight) all of
# it. Movement on its own adds only a little and how new the view looks nothing: checked on a Phantom Blade stream,
# weighting them more picked walks through dense forest and the intro card over real fights, because walking through
# foliage moves the picture as much as fighting. For Shorts the picture mainly takes away (loud but idle) and protects
# silent action from the dead-air cut (tighten.py); the long video planner uses it far more (editor/decide.py).
MOTION_WEIGHT = .3      # per spread unit of on-screen movement over the stream's usual
NEW_WEIGHT = 0.0        # how new the view looks: not used to pick Shorts
AUDIO_QUIET = .8        # loudness keeps this much of its weight when the picture is not busy
IDLE_MOTION, IDLE_LOUD = 3.0, .3
GUN_DAMP = .6           # loudness that is all gunfire keeps this much less of its weight
# A hype moment in a shooter needs gunfire this close to count as in game. Tuned on a 3-hour Valorant stream against
# the HUD's own round track: keeps 98% of moments in live rounds and drops half of those in lobbies and menus.
# Gunfire scores low on compressed stream audio, so even a faint shot counts.
ACTION_BEFORE, ACTION_AFTER = 60, 30
GUN_SEEN = .02


def lane(lanes, name, n):
    """One sound lane, n seconds long; silence where there is none."""
    out = np.zeros(n)
    if lanes and name in lanes:
        part = np.asarray(lanes[name], dtype=np.float64)[:n]
        out[:part.size] = part
    return out


def voice_lane(lanes, n):
    """How much the streamer is shouting or cheering, 0..1 per second. Gunfire is not excitement on its own; a yell
    is."""
    shout = np.clip(lane(lanes, "shout", n) / SHOUT_FULL, 0, 1)
    cheer = np.clip(lane(lanes, "cheer", n) / CHEER_FULL, 0, 1) * .7
    return smooth(np.maximum(shout, cheer), 5)


def gun_lane(lanes, n):
    """How much of each second is gunfire or explosions, 0..1."""
    return smooth(np.clip(np.maximum(lane(lanes, "gun", n), lane(lanes, "boom", n)) / GUN_FULL, 0, 1), 3)


def in_action(lanes, t, before=ACTION_BEFORE, after=ACTION_AFTER):
    """Was there gunfire around t? Lobbies, agent select, menus and scoreboards have none. True when nothing is known,
    so a stream without sound tagging loses nothing."""
    if not lanes or "gun" not in lanes:
        return True
    lo, hi = max(int(t) - before, 0), int(t) + after
    window = np.maximum(lane(lanes, "gun", hi)[lo:hi], lane(lanes, "boom", hi)[lo:hi])
    return int((window >= GUN_SEEN).sum()) >= 2


def score_moments(loud, chat_rows, markers, duration, lag=None, lanes=None, picture=None):
    """chat_rows: (t, platform, author, text). lanes: the sound lanes, when known. picture: per-second "motion" and
    "newness" of the game picture, when known. Returns the fused curve and the parts behind it."""
    n = max(int(np.ceil(duration)), len(loud), 1)
    level = np.full(n, -90.0)
    level[:len(loud)] = loud
    times = [r[0] for r in chat_rows]
    raw_chat = chat_series(times, n)
    lag = estimate_lag(level, raw_chat) if lag is None else lag
    shifted = np.asarray(times, dtype=np.float64) - lag
    on_time = chat_series(shifted, n)
    hype = chat_series(shifted, n, [1.0 if HYPE.search(r[3]) else 0.0 for r in chat_rows]) if chat_rows else np.zeros(n)
    platforms = {}
    for row, t in zip(chat_rows, shifted):
        platforms.setdefault(row[1], []).append(t)

    z_audio = np.clip(smooth(robust_z(level), 5), 0, 8)
    rise = np.clip(smooth(np.diff(level, prepend=level[0]), 3) / 6.0, 0, 3)
    voice = voice_lane(lanes, n)
    if lanes:   # a loud spray is the game being loud; a loud yell is the streamer
        damp = 1.0 - GUN_DAMP * gun_lane(lanes, n) * (1.0 - voice)
        z_audio = z_audio * damp
        rise = rise * damp
    per_minute = len(chat_rows) / max(duration / 60.0, 1.0)
    # Chat earns its weight: at 1 message a minute, a "spike" is two friends saying hi.
    chat_trust = float(np.clip((per_minute - 1.0) / 9.0, 0.0, 1.0))
    z_chat = np.clip(smooth(robust_z(smooth(on_time, 11)), 7), 0, 8)
    z_hype = np.clip(smooth(robust_z(smooth(hype, 11)), 7), 0, 8)
    visual = np.zeros(n)
    moving = newish = np.zeros(n)
    if picture and len(picture.get("motion", [])):
        motion = np.zeros(n)
        newness = np.zeros(n)
        m = np.asarray(picture["motion"], dtype=np.float64)[:n]
        v = np.asarray(picture.get("newness", []), dtype=np.float64)[:n]
        motion[:m.size], newness[:v.size] = m, v
        motion, newness = smooth(motion, 5), smooth(newness, 5)
        moving = np.clip(robust_z(motion), 0, 4)
        newish = np.clip(robust_z(newness), 0, 4)
        visual = MOTION_WEIGHT * moving + NEW_WEIGHT * newish
        busy = np.clip(moving / 2, 0, 1)                    # 1 when the picture moves well above its usual
        damp = np.where(motion < IDLE_MOTION, IDLE_LOUD, AUDIO_QUIET + (1 - AUDIO_QUIET) * busy)
        z_audio, rise = z_audio * damp, rise * damp
    curve = (z_audio * (1.0 - 0.45 * chat_trust) + rise + VOICE_WEIGHT * voice
             + chat_trust * (0.9 * z_chat + 0.6 * z_hype) + visual)
    return {"curve": curve, "audio": z_audio, "voice": voice, "chat": z_chat, "hype": z_hype, "lag": lag,
            "moving": moving, "newish": newish,
            "chat_trust": chat_trust,
            "markers": markers, "per_platform": {k: chat_series(v, n) for k, v in platforms.items()}}


def _reasons(parts, peak):
    lo, hi = max(peak - 6, 0), peak + 7
    out = []
    if "voice" in parts and parts["voice"][lo:hi].max(initial=0) >= .5:
        out.append("You shouted")
    if "moving" in parts and parts["moving"][lo:hi].max(initial=0) >= 2.0:
        out.append("Lots happening on screen")
    if "moving" in parts and parts["audio"][lo:hi].max(initial=0) >= 2.0 and parts["moving"][lo:hi].max(initial=0) < .5:
        out.append("Loud, though the picture was calm")
    if NEW_WEIGHT and "newish" in parts and parts["newish"][lo:hi].max(initial=0) >= 2.0:
        out.append("Something new on screen")
    if parts["audio"][lo:hi].max(initial=0) >= 2.0:
        out.append("Your audio jumped well above the level around it")
    if parts["chat_trust"] > 0 and parts["chat"][lo:hi].max(initial=0) >= 2.0:
        seen = [k for k, v in parts["per_platform"].items() if v[lo:hi].sum() >= 3]
        where = " + ".join(s.title() for s in sorted(seen))
        out.append("Chat spiked" + (" on " + where if where else ""))
    if parts["chat_trust"] > 0 and parts["hype"][lo:hi].max(initial=0) >= 2.0:
        out.append("Viewers reacted with hype words")
    return out or ["Stood out from the rest of this stream"]


def pick_moments(parts, duration, limit=12, length=45):
    """Top peaks, spaced out, with hotkey marks always first: a human choice beats any detector."""
    curve = parts["curve"].copy()
    picks = []
    for t, kind in parts["markers"]:
        if kind == "hotkey" and all(abs(p["peak"] - t) >= MIN_GAP for p in picks):
            picks.append({"peak": float(t), "score": 100.0, "reasons": ["You marked this with the hotkey"]})
            curve[max(int(t) - MIN_GAP, 0):int(t) + MIN_GAP] = 0
    floor = max(float(np.percentile(curve, 90)) if curve.size else 0.0, 0.5)
    while len(picks) < limit * 2 and curve.size:
        i = int(np.argmax(curve))
        if curve[i] < floor:
            break
        picks.append({"peak": float(i), "score": float(curve[i]), "reasons": _reasons(parts, i)})
        curve[max(i - MIN_GAP, 0):i + MIN_GAP] = 0
    for p in picks:
        p["start"] = max(p["peak"] - length * LEAD_SHARE, 0.0)
        p["end"] = min(p["start"] + length, duration)
        p["tags"] = ["marked"] if p["score"] >= 100 else ["hype"]
    return picks


def frame(first, last, lead, tail, duration):
    """Clip edges around a span of action, with the setup before it and the reaction after it."""
    start = max(first - lead, 0.0)
    end = min(last + tail, duration)
    if end - start < SHORTEST:
        start = max(end - SHORTEST, 0.0)
    if end - start > LONGEST:
        start = end - LONGEST
    return start, end


def locate(event, gun):
    """Keyframes only say a kill happened in the last few seconds. The gunshot in that gap says exactly when."""
    lo, hi = int(event["from"]), int(event["t"]) + 1
    part = gun[lo:hi] if gun is not None else np.zeros(0)
    return float(lo + int(np.argmax(part))) if part.size and part.max() > .2 else event["t"] - 2.0


def reaction(lanes, t):
    """How hard the room reacted in the seconds after t. Returns (score, laughed, shouted)."""
    if not lanes:
        return 0.0, False, False
    lo, hi = int(t), int(t) + 9
    laugh = float(lanes["laugh"][lo:hi].max(initial=0))
    shout = float(lanes["shout"][lo:hi].max(initial=0))
    return min(laugh / .25, 1) * 3 + min(shout / .08, 1) * 1.5, laugh >= LAUGH_MIN, shout >= .05


def moment(first, last, peak, score, lead, tail, duration, tags, reasons, title, events):
    start, end = frame(first, last, lead, tail, duration)
    return {"peak": float(peak), "score": float(score), "start": start, "end": end, "first": float(first),
            "last": float(last), "tags": tags, "reasons": reasons, "title": title, "events": events}


DEAD_TIME = 12          # a quiet stretch longer than this between kills is cut down in a multi-kill clip
KEEP_AFTER, KEEP_BEFORE = 3.0, 4.0      # what stays of it: the end of one fight and the setup of the next
MAX_SPAN = 240          # a multi-kill clip may cover this much stream once the quiet parts are cut


def action_edges(times, duration, lead=8, tail=5):
    """Edges and cuts for a run of action. Quiet walking between kills is cut, so a slow ace still fits a Short.

    Returns (start, end, cuts) with cuts as [[a, b], ...] in stream time, the way clip edits store them.
    """
    times = sorted(times)
    first, last = times[0], times[-1]
    start, end = max(first - lead, 0.0), min(last + tail, duration)
    cuts = []
    for keep_after, keep_before in ((KEEP_AFTER, KEEP_BEFORE), (2.0, 2.5)):
        cuts = [[round(a + keep_after, 2), round(b - keep_before, 2)]
                for a, b in zip(times, times[1:]) if b - a > max(DEAD_TIME, keep_after + keep_before + 1)]
        if end - start - sum(b - a for a, b in cuts) <= LONGEST:
            break
    while end - start - sum(b - a for a, b in cuts) > LONGEST and start < last - 2:
        start = min(start + 1.0, last - 2)      # still too long: the earliest part goes
        cuts = [c for c in cuts if c[1] > start]
        if cuts and cuts[0][0] < start:
            cuts[0][0] = start
    if not cuts and end - start < SHORTEST:
        start = max(end - SHORTEST, 0.0)
    if end - start > MAX_SPAN:
        start = end - MAX_SPAN
        cuts = [c for c in cuts if c[1] > start]
    return start, end, [c for c in cuts if c[1] > c[0] and c[0] > start]


def multi_kill(kills, lanes, duration, key="valorant", round_no=None, clutch=None, deaths=()):
    """One clip for the streamer's kills in one round or one fight, with any clutch and the reaction after."""
    kills = sorted(kills)
    n = len(kills)
    key_times = kills + ([clutch["at"]] if clutch else [])
    bonus, laughed, _ = reaction(lanes, max(key_times))
    title = games.multi_name(key, n) if n else "Clutch"
    score = KILL_SCORE[min(n, 5)] + (2.0 if n else 0) + max(n - 5, 0) * .8 + bonus
    where = " in round %d" % round_no if round_no else (" in one fight" if n > 1 else "")
    reasons = (["You got %d kills%s" % (n, where) if n > 1 else "You got the kill"]) if n else []
    events = [{"t": float(k), "kind": "kill"} for k in kills]
    if clutch:
        title = "1v%d clutch" % clutch["against"] + (", " + title.lower() if n >= 2 else "")
        score = max(score, 9.0 + clutch["against"] + bonus) + 1.0
        reasons.insert(0, "You won the round alone against %d" % clutch["against"])
        events.append({"t": float(clutch["at"]), "kind": "clutch"})
    if laughed:
        reasons.append("You laughed right after")
    start, end, cuts = action_edges(key_times, duration, 8 if n else 22, 5)
    events += [{"t": float(d), "kind": "death"} for d in deaths if start <= d <= end]
    m = {"peak": float(max(key_times)), "score": float(score), "start": start, "end": end,
         "first": float(min(key_times)), "last": float(max(key_times)),
         "tags": ["kills"] + (["funny"] if laughed else []), "reasons": reasons, "title": title, "events": events}
    if round_no:
        m["round"] = round_no
    if cuts:
        m["edit"] = {"cuts": cuts}
        m["reasons"] = m["reasons"] + ["The quiet parts between kills are cut out"]
    return m


def death_moment(t, lanes, duration):
    """Every death is a clip. A death you reacted to ranks higher; a quiet one waits at the bottom of the list."""
    bonus, laughed, shouted = reaction(lanes, t)
    reasons = ["You died"] + (["You laughed about it"] if laughed else []) + (["You yelled"] if shouted else [])
    return moment(t, t, t, 1.5 + bonus * 1.4, 12, 8, duration, ["deaths"] + (["funny"] if laughed else []), reasons,
                  "Death reaction" if bonus >= .5 else "Death", [{"t": float(t), "kind": "death"}])


def located(game, lanes):
    """Events placed on the gunshot that caused them. A clutch is a round result, so it keeps its own time."""
    gun = lanes["gun"] if lanes else None
    return [dict(e, at=e["t"]) if e["kind"] == "clutch" else dict(e, at=locate(e, gun)) for e in game["events"]]


def bursts(events):
    """Kills by the whole team, grouped by round and by time, ready for a closer look at whose they were."""
    out, burst = [], []
    for e in sorted((e for e in events if e["kind"] == "enemy_down"), key=lambda e: e["at"]):
        if burst and (e["at"] - burst[-1]["at"] > BURST or e["round"] != burst[-1]["round"]):
            out.append(burst)
            burst = []
        burst.append(e)
    if burst:
        out.append(burst)
    return out


def mine(times, dead=None):
    """The skull banner also shows while spectating, so a skull after the streamer died belongs to a teammate."""
    return [t for t in times if dead is None or t < dead]


SAME_KILL = 2.0         # seconds: a banner this close to a kill already credited is that kill


def banner_only(found, game, own):
    """Kills the skull banner showed that the top bar never counted, as [(time, round or None)].

    The top bar misses kills: in Team Deathmatch and warm-ups it has no rounds at all, and a kill a moment before
    the streamer dies can vanish with the same keyframe. The banner alone is enough to know the kill was theirs,
    except after their own death in a round, when it belongs to the teammate they are watching.
    """
    spans = game.get("spans") or []
    died = {e["round"]: e["t"] for e in game["events"] if e["kind"] == "you_down"}
    taken = [t for t, _ in own]
    out = []
    for t in sorted(found):
        if any(abs(t - u) < SAME_KILL for u in taken):
            continue
        r = next((n + 1 for n, (a, b) in enumerate(spans) if a - 3 <= t <= b + 3), None)
        if r is not None and r in died and t > died[r]:
            continue
        out.append((float(t), r))
        taken.append(t)
    return out


def game_moments(game, lanes, duration, own=None, team=(), key="valorant", assists=()):
    """The game's events as clips: one per round with the streamer's kills, every clutch, every death.

    own: [(time, round)] of the streamer's own kills, from the skull banner. None means nothing could be checked,
    so every enemy that went down counts. team: bursts nobody credited to the streamer; they become a clip when the
    streamer got an assist in them or reacted, ranked low. assists: [(time, round)] of the streamer's ASSIST banners.
    """
    events = located(game, lanes)
    if own is None:
        own = [(e["at"], e["round"]) for e in events if e["kind"] == "enemy_down"]
    deaths = [e["at"] for e in events if e["kind"] == "you_down"]
    clutches = {e["round"]: e for e in events if e["kind"] == "clutch"}
    by_round = {}
    for t, r in own:
        if r is not None and not any(abs(t - u) < .75 for u in by_round.get(r, [])):
            by_round.setdefault(r, []).append(t)
    out = [multi_kill(kills, lanes, duration, key, r, clutches.get(r), deaths)
           for r, kills in sorted(by_round.items())]
    out += fight_moments([t for t, r in own if r is None], lanes, duration, key)    # outside rounds: Deathmatch
    out += [multi_kill([], lanes, duration, key, r, c, deaths) for r, c in clutches.items() if r not in by_round]
    out += [death_moment(t, lanes, duration) for t in deaths]
    left = sorted(t for t, _ in assists)
    for burst in team:
        last = burst[-1]["at"]
        bonus, laughed, _ = reaction(lanes, last)
        helped = [a for a in left if burst[0]["from"] - 1.5 <= a <= burst[-1]["t"] + 2.5]
        left = [a for a in left if a not in helped]
        if bonus < .5 and not helped:
            continue            # a teammate's kill is not your clip, unless you helped or reacted to it
        # A teammate's kill is team_kill, never kill: the kill counter, the pop-ups and the zooms are for the
        # streamer's own kills, and the Kills filter only lists clips with them. The streamer's assist in it is
        # marked at the banner, with its own marker, label and pop-up.
        marks = [{"t": float(a), "kind": "assist"} for a in helped]
        marks += [{"t": float(e["at"]), "kind": "team_kill"} for e in burst[len(helped):]]
        reasons = (["You got the assist" if len(helped) == 1 else "You got %d assists" % len(helped)]
                   if helped else []) +             (["Your teammate got the kill" if len(burst) == 1 else "Your teammates got the kills"] if not helped
             else []) + (["You reacted"] if bonus >= .5 else [])
        title = "Assist" if helped and len(burst) == 1 else ("Team fight" if len(burst) > 1 else "Teammate's kill")
        end = max([last] + helped)
        out.append(moment(burst[0]["at"], end, end, 1.0 + .3 * len(burst) + bonus +
                          (1.0 if helped else 0), 12, 5, duration, ["hype"] + (["funny"] if laughed else []),
                          reasons, title, marks))
    for a in left:              # an assist the top bar never counted: Deathmatch, or a round it lost track of
        out.append(assist_moment(a, lanes, duration))
    return out


def assist_moment(t, lanes, duration):
    bonus, laughed, _ = reaction(lanes, t)
    return moment(t, t, t, 2.0 + bonus, 12, 5, duration, ["hype"] + (["funny"] if laughed else []),
                  ["You got the assist"] + (["You reacted"] if bonus >= .5 else []), "Assist",
                  [{"t": float(t), "kind": "assist"}])


def screen_moments(screens, lanes, duration, key=""):
    """Clips from death screens and boss health bars (screen.py): every death, and each boss you beat, with how many
    tries it took. Returns (moments, {"deaths", "bosses", "beaten"})."""
    from . import screen
    died = screen.deaths(screens)
    bosses = screen.fights(screen.attempts(screens, died))
    out, boss_deaths = [], {}
    for fight in bosses:
        for n, attempt in enumerate(fight, 1):
            if attempt["death"] is not None:
                boss_deaths[round(attempt["death"], 1)] = (n, len(fight))
        last = fight[-1]
        if not last["won"]:
            continue
        tries = len(fight)
        bonus, laughed, shouted = reaction(lanes, last["end"])
        name = games.multi_name(key, 1) if games.notice_word(key) == "boss win" else "Boss down"
        title = name + "!" if tries == 1 else "%s after %d tries" % (name, tries)
        reasons = ["You beat the boss" + (" on try %d" % tries if tries > 1 else "")]
        reasons += ["You laughed right after"] if laughed else ["You yelled"] if shouted else []
        out.append(moment(max(last["start"], last["end"] - 35), last["end"], last["end"],
                          9.0 + min(tries, 8) * .6 + bonus, 0, 14, duration,
                          ["kills", "hype"] + (["funny"] if laughed else []), reasons, title,
                          [{"t": float(last["end"]), "kind": "kill"}]))
    for t in died:
        bonus, laughed, shouted = reaction(lanes, t)
        n, of = next((v for k, v in boss_deaths.items() if abs(k - t) < 2), (0, 0))
        title = ("Boss got me (try %d)" % n) if n else ("Death reaction" if bonus >= .5 else "Death")
        reasons = (["The boss killed you on try %d" % n] if n else ["You died"]) + \
            (["You laughed about it"] if laughed else []) + (["You yelled"] if shouted else [])
        out.append(moment(t, t, t, 3.0 + (1.0 if n else 0) + bonus * 1.4, 16, 6, duration,
                          ["deaths"] + (["funny"] if laughed else []), reasons, title,
                          [{"t": float(t), "kind": "death"}]))
    montages = [m for m in (montage_moment(f, lanes, duration, key) for f in bosses) if m]
    out += montages
    return out, {"deaths": len(died), "bosses": len(bosses), "beaten": int(sum(bool(f[-1]["won"]) for f in bosses)),
                 "montages": len(montages)}


MONTAGE_TRIES = 3       # a boss that took at least this many tries gets a montage of them
DEATH_PART = (3.5, 1.5)     # seconds kept before and after each death in a montage
WIN_PART = (18.0, 9.0)      # and before and after the win
MONTAGE_MAX = 58.0


def montage_moment(fight, lanes, duration, key=""):
    """Every death to one boss, then the win if it came, as one Short: each try's last seconds ending on the death
    screen with TRY 1, TRY 2... on screen, everything between them cut, then the boss going down and your reaction.
    A boss that took fewer than MONTAGE_TRIES tries gets none. Earlier deaths go first when it would run long."""
    deaths = [a["death"] for a in fight if a["death"] is not None]
    won = fight[-1]["won"]
    if len(fight) < MONTAGE_TRIES or len(deaths) < 2:
        return None
    win = fight[-1]["end"] if won else None
    win_part = WIN_PART
    keep_deaths = list(deaths)
    while True:
        parts = [(d - DEATH_PART[0], d + DEATH_PART[1]) for d in keep_deaths]
        if win is not None:
            parts.append((win - win_part[0], min(win + win_part[1], duration)))
        total = sum(b - a for a, b in parts)
        if total <= MONTAGE_MAX:
            break
        if win is not None and win_part[0] > 12:
            win_part = (12.0, 8.0)
        elif len(keep_deaths) > 3:
            keep_deaths = keep_deaths[1:]
        else:
            break
    parts = [(max(a, 0.0), b) for a, b in parts]
    cuts = [[a[1], b[0]] for a, b in zip(parts, parts[1:]) if b[0] > a[1]]
    tries = len(fight)
    events = [{"t": float(d), "kind": "death", "label": "Try %d" % (deaths.index(d) + 1)} for d in keep_deaths]
    if won:
        name = games.multi_name(key, 1) if games.notice_word(key) == "boss win" else "Boss down"
        events.append({"t": float(win), "kind": "kill", "label": name})
        title = "Died %d times, then beat the boss" % len(deaths)
        reasons = ["%d tries at one boss: every death, then the win" % tries]
    else:
        title = "Died %d times to this boss" % len(deaths)
        reasons = ["%d deaths to one boss, back to back" % len(deaths)]
    bonus, laughed, _ = reaction(lanes, win if won else deaths[-1])
    return {"peak": float(win if won else deaths[-1]), "score": 11.0 + min(len(deaths), 10) * .4 + bonus,
            "start": parts[0][0], "end": parts[-1][1], "first": float(keep_deaths[0]),
            "last": float(win if won else deaths[-1]), "tags": ["deaths"] + (["kills", "hype"] if won else ["funny"]),
            "reasons": reasons, "title": title, "events": events, "edit": {"cuts": cuts}, "montage": True}


JUMP = 12               # dB a scare jumps over the seconds before it
CHEER = .3              # crowd or commentator cheering, from the sound model


def genre_moments(genre, loud, lanes, duration):
    """Clips a genre is known for that its sound shows: a horror stream's scares (the room goes from quiet to a sudden
    loud moment, with your scream or laugh), a racing or sports stream's crowd and commentator cheers."""
    out = []
    if genre == "horror" and loud is not None and len(loud):
        loud = np.asarray(loud, dtype=np.float64)
        found = []
        for t in range(6, len(loud) - 2):
            before = np.median(loud[t - 6:t - 1])
            if loud[t] - before < JUMP:
                continue
            voice = max(float(np.max(lane(lanes, name, len(loud))[t:t + 3])) for name in ("shout", "laugh")) \
                if lanes else 0.0
            if voice < .1:
                continue
            if found and t - found[-1][0] < 20:
                if loud[t] - before > found[-1][1]:
                    found[-1] = (t, loud[t] - before)
                continue
            found.append((t, loud[t] - before))
        for t, jump in sorted(found, key=lambda f: -f[1])[:15]:
            bonus, laughed, shouted = reaction(lanes, t)
            out.append(moment(t, t, t, 4.0 + min(jump - JUMP, 12) * .25 + bonus, 10, 6, duration,
                              ["hype"] + (["funny"] if laughed else []),
                              ["A sudden scare and you reacted"] + (["You laughed after"] if laughed else []),
                              "Jump scare", []))
    if genre in ("racing", "sports") and lanes:
        cheer = lane(lanes, "cheer", int(duration))
        peaks = []
        for t in np.argsort(-cheer):
            if cheer[t] < CHEER or len(peaks) >= 15:
                break
            if all(abs(int(t) - p) > 30 for p in peaks):
                peaks.append(int(t))
        for t in peaks:
            bonus, laughed, _ = reaction(lanes, t)
            out.append(moment(t, t, t, 4.0 + float(cheer[t]) * 4 + bonus, 12, 6, duration,
                              ["hype"] + (["funny"] if laughed else []), ["The crowd went up"],
                              "What a finish" if genre == "racing" else "Big moment", []))
    return out


# What a streamer says when they die or win, in Hinglish and English. Phrases, not single words: a game character's
# "you will die" must not make a clip a death, so plain "die"/"dead" are left out.
DIED_SAID = re.compile(r"\b(ma(i|in) mar (gaya|gayi|gaye)|mar (gaya|gayi|gaye|gae)|mara gaya|i died|i'?m dead|"
                       r"wasted|game over|phir se mar|again died)\b", re.I)
WON_SAID = re.compile(r"\b(finally|let'?s go+|jeet (gaya|gaye|gayi)|ho gaya bhai|khatam kar diya|we did it|gg)\b",
                      re.I)


def speech_tags(clip, words):
    """[(tag, reason)] a clip earns from what was said in it, for clips nothing on screen marked: dying ("mar gaya",
    "wasted") makes it a death, celebrating ("finally", "let's go") makes it hype."""
    if any(e.get("kind") in ("kill", "death") for e in clip.get("events") or []):
        return []
    text = " ".join(w["w"] for w in words).replace(",", " ").replace(".", " ")
    out = []
    if DIED_SAID.search(text) and "deaths" not in (clip.get("tags") or []):
        out.append(("deaths", "You said you died"))
    if WON_SAID.search(text) and "hype" not in (clip.get("tags") or []):
        out.append(("hype", "You celebrated"))
    return out


def fight_moments(kills, lanes, duration, key):
    """For games without rounds: kills close together are one fight, and each fight is one clip."""
    gap = games.fight_gap(key)
    out, fight = [], []
    for t in sorted(kills):
        if fight and t - fight[-1] > gap:
            out.append(multi_kill(fight, lanes, duration, key))
            fight = []
        fight.append(t)
    if fight:
        out.append(multi_kill(fight, lanes, duration, key))
    return out


def laugh_moments(lanes, duration):
    """Laughter is the best funny-moment detector there is. Most of the clip sits before it: that is the joke."""
    lane = np.array(lanes["laugh"], dtype=np.float64)
    out = []
    while lane.size:
        i = int(np.argmax(lane))
        peak = float(lane[i])
        if peak < LAUGH_MIN:
            break
        lasting = int((lanes["laugh"][max(i - 6, 0):i + 7] >= .08).sum())
        out.append(moment(i, i, i, 4.0 + peak * 7 + min(lasting, 6) * .5, 20, 6, duration, ["funny"],
                          ["You laughed" if lasting < 4 else "A long laugh"], "Funny moment",
                          [{"t": float(i), "kind": "laugh"}]))
        lane[max(i - MIN_GAP, 0):i + MIN_GAP] = 0
    return out


def overlaps(a, b):
    return a["start"] < b["end"] and b["start"] < a["end"]


def absorb(keep, other):
    """Two signals on the same moment make it better, and it stays one clip."""
    keep["score"] += other["score"] * .35
    keep["tags"] = keep["tags"] + [t for t in other["tags"] if t not in keep["tags"]]
    keep["reasons"] = keep["reasons"] + [r for r in other["reasons"] if r not in keep["reasons"]]
    keep["events"] = keep.get("events", []) + other.get("events", [])
    cut = (keep.get("edit") or {}).get("cuts") or (other.get("edit") or {}).get("cuts")
    if cut:
        # A multi-kill clip's cuts only fit its own edges, so the clip keeps one geometry: the game's, if either
        # side has it. A hotkey or a laugh on the same moment adds its reasons and nothing else.
        if "first" not in keep and "first" in other:
            for k in ("start", "end", "first", "last", "peak", "edit", "round"):
                if k in other:
                    keep[k] = other[k]
            keep["title"] = other.get("title") or keep.get("title")
        return
    if "first" in other:
        keep["first"] = min(keep.get("first", other["first"]), other["first"])
        keep["last"] = max(keep.get("last", other["last"]), other["last"])
        keep["start"] = min(keep["start"], other["start"])
        keep["end"] = max(keep["end"], other["end"])
        if keep["end"] - keep["start"] > LONGEST:
            keep["start"] = keep["end"] - LONGEST


def select(moments, limit, weights=None):
    """The shortlist: the user's priorities, no duplicates, and never twelve clips of the same kind."""
    weights = {**WEIGHTS, **(weights or {})}
    ranked = []
    for m in moments:
        if m["score"] >= 100:
            ranked.append(m)
            continue
        weight = max((weights.get(t, 1.0) for t in m["tags"]), default=1.0)
        if weight > 0:
            ranked.append(dict(m, score=m["score"] * weight))
    ranked.sort(key=lambda m: m["score"], reverse=True)
    taken = []
    for m in ranked:
        # A montage spans a whole boss fight with most of it cut: it never swallows the clips inside it, nor they it.
        twin = None if m.get("montage") else next((k for k in taken if not k.get("montage") and overlaps(k, m)), None)
        if twin:
            absorb(twin, m)
        else:
            taken.append(dict(m))
    taken.sort(key=lambda m: m["score"], reverse=True)
    chosen, spare = taken[:limit], taken[limit:]
    floor = max(limit // SHARE, 1)
    for tag in ("kills", "deaths", "funny"):
        if weights.get(tag, 1.0) <= 0:
            continue
        for extra in [m for m in spare if tag in m["tags"]][:max(floor - sum(tag in m["tags"] for m in chosen), 0)]:
            counts = {t: sum(t in m["tags"] for m in chosen) for t in ("funny", "kills", "deaths")}
            loser = next((m for m in reversed(chosen) if m["score"] < 100 and
                          all(counts[t] > floor for t in m["tags"] if t in counts)), None)
            if loser:
                chosen[chosen.index(loser)] = extra
    chosen.sort(key=lambda m: m["score"], reverse=True)
    return chosen


KEY_EVENTS = ("kill", "death", "clutch", "assist")


def refine_with_words(pick, words, max_length=59):
    """Uses the transcript to fix the classic clipper failure: starting mid-sentence and missing the setup.

    words: [{"w","s","e"}] in stream time. The start moves to the nearest real pause, so the clip opens at the
    beginning of a thought, and the end moves to the first pause after the reaction.
    """
    if not words:
        return pick
    peak = pick["peak"]
    pauses = [(a["e"], b["s"]) for a, b in zip(words, words[1:]) if b["s"] - a["e"] >= 0.7]
    start = pick["start"]
    near = [b for _, b in pauses if b <= peak - 4 and abs(b - start) <= 14]
    if near:
        start = min(near, key=lambda b: abs(b - start))
    spoken = [w for w in words if w["e"] > start]
    if spoken and spoken[0]["s"] - start > DEAD_AIR:
        start = spoken[0]["s"] - DEAD_AIR       # nobody watches half a minute of nothing on a phone
    # A reaction has short breaths inside it, so only a long pause well after the peak counts as finished.
    ends = [a["e"] for a, b in zip(words, words[1:]) if b["s"] - a["e"] >= 1.5 and a["e"] >= peak + REACTION]
    last = words[-1]["e"]
    end = ends[0] + 0.6 if ends else (last + 1.0 if last >= peak else pick["end"])
    end = max(min(end, pick["end"] + 8), peak + 2)
    if end - start > max_length:
        start = end - max_length
    # The transcript may move the edges, but never so far that the action is lost: the moment's own first and last
    # beats while analysing, and a saved clip's kills, deaths and clutches when it is captioned later.
    keep = [e["t"] for e in pick.get("events") or [] if e.get("kind") in KEY_EVENTS
            and pick["start"] - 1 <= e["t"] <= pick["end"] + 1]
    keep += [pick[k] for k in ("first", "last") if k in pick]
    first, last = (min(keep), max(keep)) if keep else (None, None)
    if first is not None:
        start = min(start, first - 3)
        end = max(end, last + 2)
        if end - start > max_length:
            start = end - max_length
    pick = dict(pick, start=max(start, 0.0), end=end)
    voice = sum(1 for w in words if pick["start"] <= w["s"] <= pick["end"] and VOICE.search(w["w"]))
    if voice >= 2:
        pick["score"] += min(voice, 5) * 0.4
        pick["reasons"] = pick["reasons"] + ["You reacted out loud"]
    return pick


def title_from(words, peak):
    near = [w["w"].strip() for w in words if peak - 8 <= w["s"] <= peak + 4]
    text = " ".join(near).strip(" ,.")
    return (text[:57] + "...") if len(text) > 60 else text
