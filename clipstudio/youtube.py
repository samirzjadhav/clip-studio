"""Uploading finished clips to the streamer's YouTube channel, with a title, description and tags written from the clip.

Sign-in is Google's own page in the browser (OAuth for installed apps, with PKCE and a one-time loopback address on
this PC), so Clip Studio never sees the Google password. What it keeps is a refresh token, encrypted by Windows like
the other keys. The OAuth client (a client ID and secret) comes from the streamer's own Google Cloud project; the
YouTube card in Settings says how to make one.

Uploads use the YouTube Data API's resumable upload: the file goes up in pieces, and a dropped connection carries on
from the last piece YouTube has. The text is written here from what analysis already knows about the clip: its kills,
assists and clutches, the words spoken at the peak, the game and the channel. No AI service is involved.
"""
import base64
import hashlib
import http.server
import json
import os
import re
import secrets
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

from . import games as game_list
from . import insights

AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
REVOKE = "https://oauth2.googleapis.com/revoke"
API = "https://www.googleapis.com/youtube/v3"
UPLOAD = "https://www.googleapis.com/upload/youtube/v3/videos"
SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"
GAMING = "20"               # YouTube's category for gaming videos
ENTERTAINMENT = "24"        # podcasts, IRL and Just Chatting
TITLE_MAX = 100             # YouTube's limits
DESCRIPTION_MAX = 4900      # 5000 bytes; a little room for the emoji's extra bytes
TAGS_MAX = 450              # 500 characters of tags, counted with the commas and quotes YouTube adds
CHUNK = 8 * 1024 * 1024     # bytes per piece of a resumable upload
TRIES = 6
PRIVACY = ("public", "unlisted", "private")
SIGN_IN_WAIT = 300          # seconds the browser has to finish signing in


class YouTubeError(Exception):
    """A failure the streamer can act on, in their words."""


# ---- what the video says
def counts(clip):
    events = [e for e in clip.get("events") or [] if clip["start"] <= e["t"] <= clip["end"]]
    kinds = [e["kind"] for e in events]
    return kinds.count("kill"), kinds.count("assist"), next((e for e in events if e["kind"] == "clutch"), None)


def spoken(clip, before=6, after=3, most=9):
    """The words said around the peak, when they make a short line."""
    peak = clip.get("peak", clip["start"])
    text = " ".join(w["w"].strip() for w in clip.get("words") or [] if peak - before <= w["s"] <= peak + after)
    text = re.sub(r"\s+", " ", text).strip(" ,.")
    return text if 2 <= len(text.split()) <= most else ""


def headline(clip, game=""):
    """The moment in a few words: the game's own name for a multi-kill or clutch, then the line said at the peak."""
    key = game_list.key_of(game) or "valorant"
    kills, assists, clutch = counts(clip)
    tags = clip.get("tags") or []
    big = ""
    title = clip.get("title") or ""
    if clutch or title.lower().startswith("1v"):
        big = title if title.lower().startswith("1v") else "Clutch"
    elif kills >= 2:
        big = game_list.multi_name(key, kills)
    quote = spoken(clip)
    if big and quote:
        return "%s 😱 \"%s\"" % (big.upper(), quote)
    if big:
        return "%s %s" % (big.upper(), "in " + game + " 🔥" if game else "🔥")
    if quote:
        return quote[0].upper() + quote[1:] + (" 💀" if "funny" in tags else " 😳" if kills or assists else " 😂")
    if kills == 1:
        return "Clean kill%s 🎯" % (" in " + game if game else "")
    if assists:
        return "The assist that won the fight%s" % (" in " + game if game else "")
    ideas = insights.titles(clip, game)
    return ideas[0] if ideas else (game + " moment" if game else "Stream moment")


def fit(text, most):
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= most:
        return text
    cut = text[:most - 1].rsplit(" ", 1)[0].rstrip(" ,.|-")
    return cut + "…"


def title_for(clip, game=""):
    """At most 100 characters, the game named once, and #shorts so YouTube files it as a Short."""
    title = headline(clip, game)
    if game and game.lower() not in title.lower() and len(title) + len(game) + 3 <= TITLE_MAX - 8:
        title += " | " + game
    title = fit(title, TITLE_MAX - 8)
    return title + " #shorts"


def tags_for(clip, game="", language="", channel=""):
    """Search tags: the game, the kind of moment, the language and the channel, within YouTube's 500 characters."""
    key = game_list.key_of(game)
    playing = not key or game_list.is_game(key)
    kills, assists, clutch = counts(clip)
    words = []
    if game:
        g = game.lower()
        words += [g, g + " shorts", g + " clips", g + " highlights"]
        if kills >= 2:
            words.append(g + " " + game_list.multi_name(key or "valorant", kills).lower())
        if clutch:
            words.append(g + " clutch")
    if kills >= 2:
        words.append(game_list.multi_name(key or "valorant", kills).lower())
    if clutch:
        words.append("clutch")
    if assists:
        words.append("assist")
    for kind in clip.get("tags") or []:
        words += {"funny": ["funny moments", "funny gaming moments"], "deaths": ["gaming fails"],
                  "kills": ["kills", "highlights"], "hype": ["hype moments"]}.get(kind, [])
    if language == "hi":
        words += ["hindi gaming", "hinglish", "indian gamer"]
    if channel:
        name = channel.lstrip("@")
        words += [name, name + " clips"]
    words += (["gaming", "gaming shorts"] if playing else []) + ["shorts", "stream highlights"]
    out, used, seen = [], 0, set()
    for w in words:
        w = re.sub(r"[<>,\"]", "", w).strip()
        cost = len(w) + 1 + (2 if " " in w else 0)
        if w and w not in seen and used + cost <= TAGS_MAX:
            seen.add(w)
            out.append(w)
            used += cost
    return out


def description_for(clip, game="", language="", channel="", stream_url=""):
    kills, assists, clutch = counts(clip)
    lines = [title_for(clip, game).replace(" #shorts", "")]
    said = spoken(clip, before=12, after=6, most=40)
    if said:
        lines += ["", "“%s”" % said]
    facts = []
    if game:
        facts.append("🎮 " + game)
    if kills:
        facts.append("%d kill%s" % (kills, "" if kills == 1 else "s"))
    if assists:
        facts.append("%d assist%s" % (assists, "" if assists == 1 else "s"))
    if clutch:
        facts.append("1v%d clutch" % clutch.get("against", 1) if clutch.get("against") else "clutch")
    if facts:
        lines += ["", " · ".join(facts)]
    if channel or stream_url:
        lines.append("")
    if channel:
        lines.append("🔴 Streamed live on " + channel)
    if stream_url:
        lines.append("Full stream: " + clean_url(stream_url))
    lines += ["", " ".join(insights.hashtags(clip, game, language))]
    text = "\n".join(lines)
    return text if len(text) <= DESCRIPTION_MAX else text[:DESCRIPTION_MAX - 1].rstrip() + "…"


def clean_url(url):
    """The stream link without share-tracking parameters (YouTube's si=, utm_...)."""
    parts = urllib.parse.urlsplit(url.strip())
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query) if k != "si" and not k.startswith("utm_")]
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


def draft(clip, game="", language="", channel="", stream_url=""):
    """{"title", "description", "tags"} for this clip, ready to upload or to edit first."""
    return {"title": title_for(clip, game), "description": description_for(clip, game, language, channel, stream_url),
            "tags": tags_for(clip, game, language, channel)}


def upload_info(clip):
    """The clip's saved upload state: a draft the streamer edited, and the video once it is up."""
    value = clip.get("upload") or {}
    return value if isinstance(value, dict) else {}


def watch_url(video_id):
    return "https://youtube.com/shorts/" + video_id


# ---- signing in
def _post(url, form):
    data = urllib.parse.urlencode(form).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=30) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise YouTubeError(_reason(e)) from None
    except (urllib.error.URLError, socket.timeout) as e:
        raise YouTubeError("Could not reach Google: %s" % getattr(e, "reason", e)) from None


def _reason(error):
    """What went wrong, from Google's JSON error, in the streamer's words where it is a known case."""
    try:
        body = json.loads(error.read().decode())
    except (ValueError, OSError):
        body = {}
    err = body.get("error")
    if isinstance(err, str):            # OAuth endpoints
        if err == "invalid_grant":
            return "YouTube sign-in has expired. Sign in again in Settings > YouTube."
        if err == "invalid_client":
            return "Google does not know this client ID and secret. Check them in Settings > YouTube."
        return body.get("error_description") or err
    reasons = [x.get("reason", "") for x in (err or {}).get("errors", [])]
    message = (err or {}).get("message", "") or "HTTP %d" % error.code
    if "quotaExceeded" in reasons or "dailyLimitExceeded" in reasons:
        return "YouTube's daily upload limit for this app is used up. It resets at midnight Pacific time."
    if "uploadLimitExceeded" in reasons:
        return "Your channel has reached YouTube's upload limit for today. Try again tomorrow."
    if error.code == 401:
        return "YouTube sign-in has expired. Sign in again in Settings > YouTube."
    if "youtubeSignupRequired" in reasons:
        return "This Google account has no YouTube channel yet. Make one on youtube.com, then sign in again."
    return re.sub(r"<[^>]+>", "", message)


def _pkce():
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


DONE_PAGE = ("<html><body style='font-family:sans-serif;background:#111;color:#eee;text-align:center;padding-top:80px'>"
             "<h2>%s</h2><p>You can close this tab and go back to Clip Studio.</p></body></html>")


def sign_in(client_id, client_secret, open_url=webbrowser.open, wait=SIGN_IN_WAIT):
    """Google's sign-in page in the browser, answered on a one-time address on this PC.

    Returns {"token": refresh token, "channel": the channel's name}.
    """
    if not client_id.strip() or not client_secret.strip():
        raise YouTubeError("Paste your client ID and client secret first.")
    verifier, challenge = _pkce()
    state = secrets.token_urlsafe(16)
    answer = {}
    got = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
            if query.get("state") != state:
                self.send_response(404)
                self.end_headers()
                return
            answer.update(query)
            ok = "code" in query
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write((DONE_PAGE % ("Signed in to YouTube" if ok else "Sign-in was cancelled")).encode())
            got.set()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    redirect = "http://127.0.0.1:%d" % server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        open_url(AUTH + "?" + urllib.parse.urlencode({
            "client_id": client_id.strip(), "redirect_uri": redirect, "response_type": "code", "scope": SCOPES,
            "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
            "access_type": "offline", "prompt": "consent"}))
        if not got.wait(wait):
            raise YouTubeError("Sign-in took too long. Press Sign in with Google to try again.")
    finally:
        server.shutdown()
        server.server_close()
    if "code" not in answer:
        raise YouTubeError("Sign-in was cancelled" + (": " + answer["error"] if answer.get("error") else "."))
    tokens = _post(TOKEN, {"code": answer["code"], "client_id": client_id.strip(),
                           "client_secret": client_secret.strip(), "redirect_uri": redirect,
                           "grant_type": "authorization_code", "code_verifier": verifier})
    if not tokens.get("refresh_token"):
        raise YouTubeError("Google did not give Clip Studio lasting access. Sign in again and allow access.")
    return {"token": tokens["refresh_token"], "channel": channel_name(tokens["access_token"])}


def read_client_file(path):
    """(client ID, client secret) from the JSON file Google Cloud offers as Download JSON for an OAuth client."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        raise YouTubeError("That file is not a Google client file. In Google Cloud, open your OAuth client and "
                           "press Download JSON.") from None
    if "web" in data and "installed" not in data:
        raise YouTubeError("This client is a Web application. Create one of type Desktop app instead.")
    client = data.get("installed") or {}
    if not client.get("client_id") or not client.get("client_secret"):
        raise YouTubeError("That file has no client ID and secret. In Google Cloud, open your OAuth client (type "
                           "Desktop app) and press Download JSON.")
    return client["client_id"], client["client_secret"]


def access_token(client_id, client_secret, refresh):
    if not refresh:
        raise YouTubeError("Sign in to YouTube first: Settings > YouTube.")
    return _post(TOKEN, {"client_id": client_id.strip(), "client_secret": client_secret.strip(),
                         "refresh_token": refresh, "grant_type": "refresh_token"})["access_token"]


def _get(url, token):
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(request, timeout=30) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise YouTubeError(_reason(e)) from None
    except (urllib.error.URLError, socket.timeout) as e:
        raise YouTubeError("Could not reach YouTube: %s" % getattr(e, "reason", e)) from None


def channel_name(token):
    items = _get(API + "/channels?part=snippet&mine=true", token).get("items") or []
    if not items:
        raise YouTubeError("This Google account has no YouTube channel yet. Make one on youtube.com, then sign in "
                           "again.")
    return items[0]["snippet"]["title"]


def sign_out(refresh):
    """Takes back Clip Studio's access at Google too, not only on this PC."""
    if refresh:
        try:
            _post(REVOKE, {"token": refresh})
        except YouTubeError:
            pass


# ---- uploading
def body_for(meta, privacy="public", publish_at=None, game="", language=""):
    """The video resource sent with the upload. A scheduled video is private until its time comes."""
    key = game_list.key_of(game)
    snippet = {"title": fit(meta["title"], TITLE_MAX) or "Clip", "description": meta.get("description", ""),
               "tags": list(meta.get("tags") or []),
               "categoryId": GAMING if not key or game_list.is_game(key) else ENTERTAINMENT}
    if language:
        snippet["defaultAudioLanguage"] = language
    status = {"privacyStatus": privacy if privacy in PRIVACY else "public", "selfDeclaredMadeForKids": False}
    if publish_at:
        status["privacyStatus"] = "private"
        status["publishAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(publish_at))
    return {"snippet": snippet, "status": status}


def _send(request, timeout=120):
    """(status, headers, body) of a request, where 308 (YouTube's "go on") is an answer, not an error."""
    try:
        with urllib.request.urlopen(request, timeout=timeout) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        if e.code == 308:
            return 308, e.headers, b""
        if e.code >= 500:
            return e.code, e.headers, b""
        raise YouTubeError(_reason(e)) from None


def upload(path, body, token, progress=lambda done: None, sleep=time.sleep):
    """Sends the file in pieces and returns the new video's ID. A dropped piece is asked about and sent again."""
    if not os.path.isfile(path):
        raise YouTubeError("The exported file is gone: " + path)
    size = os.path.getsize(path)
    start = urllib.request.Request(
        UPLOAD + "?uploadType=resumable&part=snippet,status", data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json; charset=UTF-8",
                 "X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"})
    code, headers, _ = _send(start, 60)
    session = headers.get("Location") if code < 300 else None
    if not session:
        raise YouTubeError("YouTube did not start the upload (HTTP %d). Try again in a minute." % code)
    sent, tries = 0, 0
    with open(path, "rb") as f:
        while True:
            f.seek(sent)
            piece = f.read(CHUNK)
            last = sent + len(piece) - 1
            request = urllib.request.Request(session, data=piece, method="PUT", headers={
                "Authorization": "Bearer " + token, "Content-Length": str(len(piece)),
                "Content-Range": "bytes %d-%d/%d" % (sent, last, size) if piece else "bytes */%d" % size})
            try:
                code, headers, data = _send(request)
            except (urllib.error.URLError, socket.timeout, ConnectionError):
                code, headers, data = 0, {}, b""
            if code in (200, 201):
                progress(1.0)
                return json.loads(data.decode())["id"]
            if code == 308:
                got = re.match(r"bytes=0-(\d+)", (headers.get("Range") or ""))
                sent = int(got.group(1)) + 1 if got else 0
                tries = 0
                progress(sent / max(size, 1))
                continue
            tries += 1
            if tries >= TRIES:
                raise YouTubeError("The upload kept failing (connection or YouTube busy). Try again later.")
            sleep(min(2 ** tries, 30))
            sent = _uploaded_so_far(session, size, token, sent)


def _uploaded_so_far(session, size, token, guess):
    request = urllib.request.Request(session, data=b"", method="PUT", headers={
        "Authorization": "Bearer " + token, "Content-Length": "0", "Content-Range": "bytes */%d" % size})
    try:
        code, headers, _ = _send(request, 30)
    except (urllib.error.URLError, socket.timeout, ConnectionError, YouTubeError):
        return guess
    if code == 308:
        got = re.match(r"bytes=0-(\d+)", (headers.get("Range") or ""))
        return int(got.group(1)) + 1 if got else 0
    return guess


# ---- schedule
def next_slot(gap_hours, last_slot, now=None):
    """When the next upload goes public: right away, or gap_hours after the last scheduled one.

    Returns (publish time or None for right away, the slot to remember)."""
    now = time.time() if now is None else now
    due = (last_slot or 0) + gap_hours * 3600
    if not gap_hours or due <= now:
        return None, now                # nothing waiting: this one goes public now
    at = max(due, now + 15 * 60)        # YouTube wants a scheduled time a little ahead of now
    return at, at
