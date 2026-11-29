"""YouTube uploads: the text written from a clip, Google sign-in, the resumable upload and the upload job."""
import io
import json
import threading
import urllib.error
import urllib.request

import pytest

from clipstudio import worker, youtube
from clipstudio.db import Library
from clipstudio.settings import Settings


def clip(**extra):
    words = [{"w": w, "s": 100 + i, "e": 100.4 + i} for i, w in enumerate("bhai ye kya ho gaya".split())]
    c = {"id": 7, "start": 90.0, "end": 115.0, "peak": 104.0, "title": "Double kill", "tags": ["kills"],
         "words": words, "events": [{"t": 101.0, "kind": "kill"}, {"t": 104.0, "kind": "kill"},
                                    {"t": 106.0, "kind": "assist"}], "upload": {}}
    c.update(extra)
    return c


def test_the_text_comes_from_the_kills_the_words_and_the_game():
    d = youtube.draft(clip(), "Valorant", "hi", "@MyChannel", "https://www.youtube.com/live/abc?si=track123")
    assert d["title"] == 'DOUBLE KILL 😱 "bhai ye kya ho gaya" | Valorant #shorts'
    assert len(d["title"]) <= youtube.TITLE_MAX
    assert "2 kills · 1 assist" in d["description"] and "🎮 Valorant" in d["description"]
    assert "Full stream: https://www.youtube.com/live/abc" in d["description"] and "si=" not in d["description"]
    assert "Streamed live on @MyChannel" in d["description"] and "#valorant" in d["description"]
    assert d["tags"][:4] == ["valorant", "valorant shorts", "valorant clips", "valorant highlights"]
    assert {"valorant double kill", "assist", "hinglish", "MyChannel"} <= set(d["tags"])
    assert sum(len(t) + 1 + (2 if " " in t else 0) for t in d["tags"]) <= youtube.TAGS_MAX


def test_a_clip_with_no_words_still_gets_an_honest_title():
    quiet = clip(words=[], events=[{"t": 100.0, "kind": "kill"}], title="Kill")
    assert youtube.title_for(quiet, "Valorant") == "Clean kill in Valorant 🎯 #shorts"
    funny = clip(tags=["funny"], events=[], title="Funny moment")
    assert youtube.title_for(funny, "GTA VI").startswith("Bhai ye kya ho gaya 💀 | GTA VI")
    long = clip(words=[{"w": "word%d" % i, "s": 103 + i * .1, "e": 103.05 + i * .1} for i in range(9)],
                title="1v4 clutch, ace", events=[{"t": 104.0, "kind": "clutch", "against": 4}])
    assert len(youtube.title_for(long, "Valorant")) <= youtube.TITLE_MAX


def test_scheduled_uploads_are_private_until_their_time_and_spaced_out():
    now = 1_000_000.0
    assert youtube.next_slot(0, 0, now) == (None, now)                  # no spacing: public at once
    assert youtube.next_slot(4, 0, now) == (None, now)                  # nothing waiting yet
    at, slot = youtube.next_slot(4, now - 3600, now)                    # the last one went up an hour ago
    assert at == slot == now + 3 * 3600
    body = youtube.body_for({"title": "x", "description": "d", "tags": ["a"]}, "public", at, "Valorant", "hi")
    assert body["status"]["privacyStatus"] == "private" and body["status"]["publishAt"].endswith("Z")
    assert body["snippet"]["categoryId"] == youtube.GAMING and body["snippet"]["defaultAudioLanguage"] == "hi"
    assert youtube.body_for({"title": "x"}, "unlisted")["status"] == {"privacyStatus": "unlisted",
                                                                     "selfDeclaredMadeForKids": False}


class FakeYouTube:
    """Answers the resumable upload the way YouTube does: a session address, then 308s until the last piece.
    The second piece fails once with a dropped connection."""

    def __init__(self, size):
        self.size, self.have, self.dropped, self.body = size, 0, False, None

    def __call__(self, request, timeout=0):
        if request.get_method() == "POST":
            self.body = json.loads(request.data)
            return Answer(200, {"Location": "https://upload.example/session1"})
        span = request.headers["Content-range"]
        if span.startswith("bytes */"):
            return self.resume()
        first, last = (int(x) for x in span.split()[1].split("/")[0].split("-"))
        if first > 0 and not self.dropped:
            self.dropped = True
            raise urllib.error.URLError("connection reset")
        assert first == self.have
        self.have = last + 1
        if self.have >= self.size:
            return Answer(200, {}, json.dumps({"id": "vid123"}).encode())
        return self.resume()

    def resume(self):
        raise urllib.error.HTTPError("https://upload.example/session1", 308, "Resume", {"Range": "bytes=0-%d" %
                                                                                       (self.have - 1)}, None)


class Answer(io.BytesIO):
    def __init__(self, status, headers, body=b""):
        super().__init__(body)
        self.status, self.headers = status, headers

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_an_upload_goes_up_in_pieces_and_carries_on_after_a_dropped_connection(tmp_path, monkeypatch):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"x" * (youtube.CHUNK * 2 + 1000))
    fake = FakeYouTube(video.stat().st_size)
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    seen = []
    body = youtube.body_for({"title": "T", "description": "D", "tags": ["t"]})
    assert youtube.upload(str(video), body, "token", seen.append, sleep=lambda s: None) == "vid123"
    assert fake.dropped and fake.have == video.stat().st_size and fake.body["snippet"]["title"] == "T"
    assert seen[-1] == 1.0


def test_youtube_errors_are_said_in_the_streamers_words(monkeypatch):
    def quota(request, timeout=0):
        body = json.dumps({"error": {"code": 403, "message": "quota", "errors": [{"reason": "quotaExceeded"}]}})
        raise urllib.error.HTTPError("u", 403, "Forbidden", {}, io.BytesIO(body.encode()))
    monkeypatch.setattr(urllib.request, "urlopen", quota)
    with pytest.raises(youtube.YouTubeError, match="daily upload limit"):
        youtube.channel_name("token")

    def expired(request, timeout=0):
        raise urllib.error.HTTPError("u", 400, "Bad", {}, io.BytesIO(b'{"error": "invalid_grant"}'))
    monkeypatch.setattr(urllib.request, "urlopen", expired)
    with pytest.raises(youtube.YouTubeError, match="Sign in again"):
        youtube.access_token("id", "secret", "refresh")


def test_signing_in_answers_googles_redirect_on_this_pc(monkeypatch):
    sent = {}

    def token(url, form):
        sent.update(form)
        return {"refresh_token": "r1", "access_token": "a1"}
    monkeypatch.setattr(youtube, "_post", token)
    monkeypatch.setattr(youtube, "channel_name", lambda access: "My Channel")

    def browser(url):           # what Google does after the streamer allows access: back to the loopback address
        q = dict(youtube.urllib.parse.parse_qsl(youtube.urllib.parse.urlparse(url).query))
        assert q["code_challenge_method"] == "S256" and "youtube.upload" in q["scope"]
        back = q["redirect_uri"] + "/?" + youtube.urllib.parse.urlencode({"code": "c1", "state": q["state"]})
        threading.Thread(target=lambda: urllib.request.urlopen(back, timeout=5).read()).start()
    result = youtube.sign_in("id", "secret", browser, wait=10)
    assert result == {"token": "r1", "channel": "My Channel"}
    assert sent["code"] == "c1" and len(sent["code_verifier"]) >= 43 and sent["grant_type"] == "authorization_code"


def test_the_upload_job_uses_the_streamers_edits_and_remembers_the_video(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CLIPSTUDIO_DATA", str(tmp_path))
    lib = Library(str(tmp_path / "lib.db"))
    sid = lib.add_session("s", "v.mp4")
    lib.update_session(sid, game="Valorant")
    lib.replace_clips(sid, [{"start": 90.0, "end": 115.0, "peak": 104.0, "score": 5, "reasons": [], "tags": ["kills"],
                             "title": "Kill", "events": [{"t": 100.0, "kind": "kill"}]}])
    cid = lib.clips(sid)[0]["id"]
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"x" * 10)
    lib.update_clip(cid, exported=str(video), upload={"title": "My own title #shorts", "privacy": "unlisted"})
    settings = Settings()
    for k, v in (("youtube_client_id", "id"), ("youtube_client_secret", "s"), ("youtube_token", "r")):
        settings.set(k, v)
    monkeypatch.setattr(youtube, "access_token", lambda *a: "a1")
    sent = {}
    monkeypatch.setattr(youtube, "upload", lambda path, body, token, progress: sent.update(body) or "vid9")
    assert worker.do_upload(lib, cid) == 0
    assert sent["snippet"]["title"] == "My own title #shorts" and sent["status"]["privacyStatus"] == "unlisted"
    assert sent["snippet"]["tags"] and "Valorant" in sent["snippet"]["description"]     # the rest written for it
    saved = lib.clip(cid)["upload"]
    assert saved["id"] == "vid9" and saved["title"] == "My own title #shorts"
    assert '"done": true' in capsys.readouterr().out
    assert worker.do_upload(lib, cid) == 0          # never twice
    assert "already" in capsys.readouterr().out
    lib.close()


def test_a_clip_that_is_not_exported_is_not_uploaded(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CLIPSTUDIO_DATA", str(tmp_path))
    lib = Library(str(tmp_path / "lib.db"))
    sid = lib.add_session("s", "v.mp4")
    lib.replace_clips(sid, [{"start": 0.0, "end": 20.0, "peak": 10.0, "score": 5, "reasons": [], "tags": []}])
    cid = lib.clips(sid)[0]["id"]
    assert worker.do_upload(lib, cid) == 1
    assert "Export this clip first" in capsys.readouterr().out
    assert "Export this clip first" in lib.clip(cid)["upload"]["error"]
    lib.close()


def test_the_client_file_google_downloads_fills_in_the_id_and_secret(tmp_path):
    good = tmp_path / "client_secret_1.json"
    good.write_text(json.dumps({"installed": {"client_id": "1-abc.apps.googleusercontent.com",
                                              "client_secret": "GOCSPX-x", "redirect_uris": ["http://localhost"]}}))
    assert youtube.read_client_file(str(good)) == ("1-abc.apps.googleusercontent.com", "GOCSPX-x")
    web = tmp_path / "web.json"
    web.write_text(json.dumps({"web": {"client_id": "a", "client_secret": "b"}}))
    with pytest.raises(youtube.YouTubeError, match="Desktop app"):
        youtube.read_client_file(str(web))
    junk = tmp_path / "junk.json"
    junk.write_text("not json")
    with pytest.raises(youtube.YouTubeError, match="Download JSON"):
        youtube.read_client_file(str(junk))
