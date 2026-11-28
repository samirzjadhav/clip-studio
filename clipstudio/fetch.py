"""Brings in a stream that already happened, from its YouTube, Twitch or Kick link."""
import json
import os
import re
import shutil

from .paths import tool

FORMAT = "bv*[vcodec!^=av01]+ba[ext=m4a]/bv*+ba[ext=m4a]/bv*+ba/b"
# The sharpest copy up to 1440p: YouTube keeps H.264 only up to 1080p, and its 1440p VP9 copy of a 1080p60 stream
# carries about 3x the bitrate (12 against 4 Mbps on a real stream), so clips come out much cleaner. At equal size
# H.264 wins (lighter to decode), then VP9; AV1 only when nothing else exists, since not every PC decodes it well.
# "res" is the smaller side, so a vertical 1440x2560 stream counts as 1440p. Capping height instead left vertical
# streams with only their 360p copy. At equal size, the live copy usually has the higher bitrate, so it wins.
SORT = ["res:1440", "fps", "vcodec:h264", "tbr"]
KEEP_FREE = 5e9                     # never leave a drive with less than this
TYPICAL_BYTES_PER_SECOND = 700_000
PLATFORMS = (("youtube", re.compile(r"^https?://(www\.|m\.)?(youtube\.com/(watch|live/)|youtu\.be/)", re.I)),
             ("twitch", re.compile(r"^https?://(www\.|m\.)?twitch\.tv/(videos/\d+|\w+/video/\d+)", re.I)),
             ("kick", re.compile(r"^https?://(www\.)?kick\.com/[\w-]+/videos/[\w-]+|"
                                 r"^https?://(www\.)?kick\.com/video/[\w-]+", re.I)))
HELP = (("private video", "This video is private. Make it unlisted or public, then try again."),
        ("members-only", "This stream is for members only, so it cannot be downloaded."),
        ("subscriber", "This stream is for subscribers only, so it cannot be downloaded."),
        ("sign in to confirm", "YouTube asked for a sign-in check. Try again later, or add the recording file instead."),
        ("sign in", "This stream needs a sign-in, so it cannot be downloaded."),
        ("this live event will begin", "This stream has not started yet."),
        ("video is unavailable", "This video is unavailable."),
        ("video unavailable", "This video is unavailable."),
        ("404", "That link was not found. The platform may have deleted this past stream."),
        ("unsupported url", "That link is not a past stream on YouTube, Twitch or Kick."),
        ("no space left", "The disk is full. Free some space, then try again."))


def platform_of(url):
    url = url.strip()
    for name, pattern in PLATFORMS:
        if pattern.search(url):
            return name
    return ""


def friendly(error):
    text = re.sub(r"\x1b\[[0-9;]*m", "", str(error))
    low = text.lower()
    for key, message in HELP:
        if key in low:
            return message
    return "Could not get this stream: " + text.replace("ERROR: ", "")[:160]


def base_options():
    options = {"quiet": True, "no_warnings": True, "noprogress": True, "ffmpeg_location": tool("ffmpeg"),
               "windowsfilenames": True, "retries": 5, "fragment_retries": 10, "concurrent_fragment_downloads": 4,
               "socket_timeout": 30}
    runtimes = {name: {} for name in ("deno", "node") if shutil.which(name)}
    if runtimes:
        options["js_runtimes"] = runtimes       # YouTube needs a JavaScript runtime for some formats
    return options


def inspect(url):
    import yt_dlp
    with yt_dlp.YoutubeDL({**base_options(), "format": FORMAT, "format_sort": SORT}) as ydl:
        info = ydl.extract_info(url, download=False)
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming", "post_live"):
        raise ValueError("This stream is still live or still processing. Try again once the platform has finished it.")
    if info.get("_type") == "playlist":
        raise ValueError("That is a playlist. Paste the link of one past stream.")
    return info


def size_of(info):
    """Platforms often leave out the size of long streams, so fall back to bitrate, then to a typical 1080p rate."""
    duration = info.get("duration") or 0
    total = 0
    for f in info.get("requested_formats") or [info]:
        total += f.get("filesize") or f.get("filesize_approx") or (f.get("tbr") or 0) * 125 * duration
    return total or duration * TYPICAL_BYTES_PER_SECOND


def fixed_drives():
    """Local hard drives and SSDs only: never USB sticks, network shares or optical drives."""
    if os.name != "nt":
        return []
    import ctypes
    kernel = ctypes.windll.kernel32
    mask = kernel.GetLogicalDrives()
    roots = ["%s:\\" % chr(65 + i) for i in range(26) if mask >> i & 1]
    return [r for r in roots if kernel.GetDriveTypeW(r) == 3]


def has_parts(folder, video_id):
    try:
        return any("[%s]" % video_id in name for name in os.listdir(folder))
    except OSError:
        return False


def free_space(folder):
    path = os.path.abspath(folder)
    while not os.path.exists(path):
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    return shutil.disk_usage(path).free


def choose_folder(preferred, size, video_id="", drives=None, free=free_space):
    """Finds room for a download without ever filling a drive.

    Video and audio are joined at the end, so both copies exist at once: a stream needs about twice its size, and a
    margin stays free so Windows keeps working. A folder already holding this stream's parts wins, so it can resume.
    """
    drives = fixed_drives() if drives is None else drives
    folders = [preferred] + [os.path.join(d, "Clip Studio", "Past streams") for d in drives
                             if not os.path.abspath(preferred).lower().startswith(d.lower())]
    for folder in folders:
        if video_id and has_parts(folder, video_id) and free(folder) >= size * 1.1 + KEEP_FREE:
            return folder
    need = size * 2.1 + KEEP_FREE
    for folder in folders:
        if free(folder) >= need:
            return folder
    if len(folders) == 1:
        raise ValueError("This stream needs about %.0f GB of free space, but only %.0f GB is free in %s. "
                         "Choose another folder." % (need / 1e9, free(folders[0]) / 1e9, folders[0]))
    raise ValueError("This stream needs about %.0f GB of free space and no drive has that much. Free some space, "
                     "then try again." % (need / 1e9))


def clean_temp(folder, video_id):
    """A half-joined file is useless and huge. Finished video and audio parts stay, so a retry skips the download."""
    for name in os.listdir(folder):
        if "[%s]" % video_id in name and ".temp." in name:
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                pass


def describe(done, total, eta):
    if not total:
        return "%.0f MB so far" % (done / 1e6)
    note = "%.2f of %.2f GB" % (done / 1e9, total / 1e9)
    return note + ("  ·  about %d min left" % max(eta // 60, 1) if eta else "")


def download(url, folder, on_progress=lambda value, note: None):
    """Interrupted downloads resume from their .part files when this runs again."""
    import yt_dlp

    def hook(d):
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes") or 0
            on_progress(done / total if total else 0.0, describe(done, total, d.get("eta")))

    options = {**base_options(), "format": FORMAT, "format_sort": SORT, "merge_output_format": "mp4/mkv",
               "continuedl": True,
               "outtmpl": os.path.join(folder, "%(title).70B [%(id)s].%(ext)s"), "progress_hooks": [hook]}
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=True)
    return info["requested_downloads"][0]["filepath"]


# A small H.264 copy of the stream, video only, for reading the screen. Deaths and boss bars are read at 192 x 108,
# so 360p is plenty, and H.264 lets the reader decode keyframes only instead of every frame of a 1440p VP9 copy:
# an 85-minute stream read in about a minute instead of six.
READER_FORMAT = "bv*[vcodec^=avc1][height<=480]/bv*[height<=480]/wv*"
READER_SORT = ["res:360", "vcodec:h264"]


def download_reader_copy(url, folder):
    """The reader copy's path. A few percent of the stream's size; it goes when the stream is removed."""
    import yt_dlp
    options = {**base_options(), "format": READER_FORMAT, "format_sort": READER_SORT, "continuedl": True,
               "outtmpl": os.path.join(folder, "%(title).60B [%(id)s].reader.%(ext)s")}
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=True)
    return info["requested_downloads"][0]["filepath"]


# The quick copy (sharp.py): 360p H.264 with the stream's own sound, so analysis starts after a few percent of the
# download. "res" is the smaller side, so a vertical stream gets its 360-wide copy too. Its sound is the same m4a the
# sharp copy gets, so what was heard on it holds for the sharp copy.
QUICK_FORMAT = "bv[vcodec^=avc1]+ba[ext=m4a]/bv+ba[ext=m4a]/bv*+ba/b"
QUICK_SORT = ["res:360", "vcodec:h264"]


def download_quick_copy(url, folder, on_progress=lambda value, note: None):
    """The quick copy's path. It is also the stream's reader copy afterwards."""
    import yt_dlp

    def hook(d):
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes") or 0
            on_progress(done / total if total else 0.0, describe(done, total, d.get("eta")))

    options = {**base_options(), "format": QUICK_FORMAT, "format_sort": QUICK_SORT, "merge_output_format": "mp4/mkv",
               "continuedl": True, "outtmpl": os.path.join(folder, "%(title).60B [%(id)s].360p.%(ext)s"),
               "progress_hooks": [hook]}
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=True)
    return info["requested_downloads"][0]["filepath"]


def youtube_chat(url, folder):
    """YouTube keeps a chat replay for past streams. Returns rows for the library, or [] if there is none."""
    import yt_dlp
    options = {**base_options(), "skip_download": True, "writesubtitles": True, "subtitleslangs": ["live_chat"],
               "outtmpl": os.path.join(folder, "chat-%(id)s.%(ext)s")}
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=True)
    path = os.path.join(folder, "chat-%s.live_chat.json" % info["id"])
    if not os.path.isfile(path):
        return []
    try:
        return parse_live_chat(path)
    finally:
        os.remove(path)


def parse_live_chat(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                replay = json.loads(line)["replayChatItemAction"]
                t = int(replay.get("videoOffsetTimeMsec", -1)) / 1000
            except (ValueError, KeyError, TypeError):
                continue
            if t < 0:
                continue
            for action in replay.get("actions", []):
                item = (action.get("addChatItemAction") or {}).get("item") or {}
                body = item.get("liveChatTextMessageRenderer") or item.get("liveChatPaidMessageRenderer")
                if not body:
                    continue
                runs = (body.get("message") or {}).get("runs", [])
                text = "".join(r.get("text") or (r.get("emoji") or {}).get("shortcuts", [""])[0] for r in runs)
                author = (body.get("authorName") or {}).get("simpleText", "?")
                rows.append((t, "youtube", author, text))
    return rows


def channel_url(text):
    """A channel's past-streams page from what a person types: @handle, a channel link, or a Twitch or Kick name."""
    text = (text or "").strip().rstrip("/")
    if not text:
        return ""
    low = text.lower()
    if "twitch.tv/" in low:
        name = re.split(r"twitch\.tv/", text, flags=re.I)[1].split("/")[0]
        return "https://www.twitch.tv/%s/videos?filter=archives" % name
    if "kick.com/" in low:
        name = re.split(r"kick\.com/", text, flags=re.I)[1].split("/")[0]
        return "https://kick.com/%s/videos" % name
    if "youtube.com/" in low or "youtu.be/" in low:
        base = re.sub(r"/(streams|videos|featured|live|shorts)$", "", text, flags=re.I)
        return base + "/streams"
    if text.startswith("@"):
        return "https://www.youtube.com/%s/streams" % text
    return "https://www.youtube.com/@%s/streams" % text


def recent_streams(channel, limit=15):
    """The channel's latest finished streams, newest first: id, title, url, duration, thumbnail."""
    import yt_dlp
    url = channel_url(channel)
    if not url:
        raise ValueError("Type your channel first, like @yourname.")
    options = {**base_options(), "extract_flat": "in_playlist", "playlistend": limit}
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:
        raise ValueError(friendly(e) if "unsupported" not in str(e).lower() else
                         "That channel's past streams could not be listed. Paste a stream link instead.")
    out = []
    for e in info.get("entries") or []:
        if not e or e.get("live_status") in ("is_live", "is_upcoming", "post_live"):
            continue
        link = e.get("url") or e.get("webpage_url") or ""
        if link and not link.startswith("http"):
            link = "https://www.youtube.com/watch?v=" + link
        thumbs = e.get("thumbnails") or []
        out.append({"id": e.get("id") or "", "title": e.get("title") or "Untitled stream", "url": link,
                    "duration": float(e.get("duration") or 0), "thumbnail": thumbs[-1].get("url", "") if thumbs else ""})
    return out
