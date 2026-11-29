"""A downloaded stream arrives in two copies, so work starts in minutes instead of after a multi-GB download.

1. A quick 360p copy with sound (a few percent of the size) comes first. It becomes the stream's source at once, so
   reading the audio, finding moments, captions and the long video plan all run on it. It stays afterwards as the
   stream's reader copy (screen and picture reading use 360p anyway).
2. The sharp copy, up to 1440p (fetch.SORT), downloads alongside in its own process (worker job "sharp"). When it is
   done it becomes the source: clips, the long video and exports are always cut from it. Anything that exports waits
   for it, and downloads it itself if nothing else is.

Boxes saved for a stream (where the game is, the webcam and its timeline) are in the source's pixels, so switching
scales them. A marker file, sharp-<id>.json, says a stream still waits for its sharp copy; it goes once the switch
is made. Only the holder of the stream's lock (worker.hold_session: analysis, fetch, captions, kills) may switch, so
an analysis never sees its boxes change under it.
"""
import json
import os
import time

from .paths import data_dir

POLL = 2.0


def marker_file(sid):
    return os.path.join(data_dir(), "sharp-%d.json" % sid)


def pending(sid):
    """The stream's marker ({url, folder, quick: [w, h], path once downloaded, value, note, error}) or None."""
    try:
        with open(marker_file(sid), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def start(sid, url, folder, quick_size, video_id=""):
    """Marks a stream as waiting for its sharp copy."""
    _save(sid, {"url": url, "folder": folder, "quick": list(quick_size), "id": video_id, "path": "", "value": 0.0,
                "note": "", "error": ""})


def update(sid, **fields):
    data = pending(sid)
    if data is not None:
        data.update(fields)
        _save(sid, data)


def clear(sid):
    try:
        os.remove(marker_file(sid))
    except OSError:
        pass


def _save(sid, data):
    path = marker_file(sid)
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    for _ in range(20):         # another process may be reading it this very moment
        try:
            os.replace(temp, path)
            return
        except PermissionError:
            time.sleep(.05)
    os.replace(temp, path)


class _Free:
    """A lock where Windows file locks do not exist: always granted."""


def try_lock(name):
    """A lock other processes see, held until release() or until this process dies; None when someone holds it."""
    if os.name != "nt":
        return _Free()
    import msvcrt
    handle = open(os.path.join(data_dir(), name), "a+b")
    try:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        handle.close()
        return None
    return handle


def release(handle):
    if handle is None or isinstance(handle, _Free):
        return
    try:
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:
        pass
    handle.close()


def download_lock(sid):
    return try_lock("sharp-%d.lock" % sid)


def session_lock(sid):
    return try_lock("session-%d.lock" % sid)


def download(sid, report=lambda value, note: None):
    """Downloads the sharp copy named by the marker, resuming a part already there. Returns its path."""
    from . import fetch
    data = pending(sid)
    if data is None:
        return ""
    if data.get("path") and os.path.isfile(data["path"]):
        return data["path"]
    last = [0.0]

    def progress(value, note):
        report(value, note)
        if time.monotonic() - last[0] > 1.0:        # other processes read this; once a second is plenty
            last[0] = time.monotonic()
            update(sid, value=round(value, 3), note=note, error="")
    try:
        path = fetch.download(data["url"], data["folder"], progress)
    except Exception as e:
        update(sid, error=fetch.friendly(e)[:300])
        if data.get("id"):
            fetch.clean_temp(data["folder"], data["id"])
        raise
    update(sid, path=path, value=1.0, note="", error="")
    return path


def scale_box(text, kx, ky):
    """"x,y,w,h" scaled; anything else ("" or "none") as it is."""
    try:
        values = [int(v) for v in str(text).split(",")]
    except ValueError:
        return text
    if len(values) != 4:
        return text
    x, y, w, h = values
    return "%d,%d,%d,%d" % (round(x * kx), round(y * ky), round(w * kx), round(h * ky))


def switch(library, sid, path):
    """Makes the sharp copy the stream's source and clears the marker. The caller holds the stream's lock."""
    from . import facefind, media
    from .worker import parse_facecam
    session = library.session(sid)
    data = pending(sid) or {}
    old = session["source"] or ""
    if old and os.path.normcase(os.path.abspath(old)) == os.path.normcase(os.path.abspath(path)):
        clear(sid)
        return
    big = media.probe(path)
    small = data.get("quick") or []
    if len(small) != 2 or not small[0]:
        info = media.probe(old)
        small = [info["width"], info["height"]]
    kx, ky = big["width"] / small[0], big["height"] / small[1]
    facecam = scale_box(session["facecam"], kx, ky)
    cam = parse_facecam(session["facecam"])
    try:            # the webcam found by itself, with where it moved during the stream
        with open(facefind.timeline_file(sid), encoding="utf-8") as f:
            saved = json.load(f)
        if cam and [int(v) for v in saved.get("box") or []] == list(cam):
            saved["box"] = list(parse_facecam(facecam))
            saved["timeline"] = [[e[0]] + list(parse_facecam(scale_box(",".join(str(int(v)) for v in e[1:5]), kx, ky)))
                                 for e in saved["timeline"]]
            with open(facefind.timeline_file(sid), "w", encoding="utf-8") as f:
                json.dump(saved, f)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    library.update_session(sid, source=path, facecam=facecam, view=scale_box(session["view"], kx, ky))
    carry_caches(sid, old, path)
    clear(sid)


def switch_if_ready(library, sid):
    """For a job that holds the stream's lock (analysis, captions, teaching kills): makes the switch when the 1440p copy
    is downloaded. Background captions hold the lock for hours, so without this the switch waited for them and a
    downloaded 1440p copy sat unused while the stream stayed on 360p. True when it switched."""
    data = pending(sid)
    if not data or not data.get("path") or not os.path.isfile(data["path"]):
        return False
    try:
        switch(library, sid, data["path"])
    except (OSError, RuntimeError, ValueError):
        return False            # the copy could not be read: the download job reports it
    return True


def carry_caches(sid, old, new):
    """Speech and the event track were read from the quick copy. Its sound is the very same stream, so they stay
    valid for the sharp copy: only their key changes."""
    from .editor import signals
    from .worker import longform_speech_file
    path = longform_speech_file(sid)
    try:
        with open(path, encoding="utf-8") as f:
            saved = json.load(f)
        if saved.get("source") == old:
            saved["source"] = new
            with open(path, "w", encoding="utf-8") as f:
                json.dump(saved, f)
    except (OSError, ValueError):
        pass
    before, after = signals.source_key(old), signals.source_key(new)
    folder = os.path.dirname(signals.track_path(sid))
    if not before or not after or not os.path.isdir(folder):
        return
    for root, _, names in os.walk(folder):
        for name in names:
            if not name.endswith(".json"):
                continue
            file = os.path.join(root, name)
            try:
                with open(file, encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict) and isinstance(data.get("key"), str) and data["key"].startswith(before):
                    data["key"] = after + data["key"][len(before):]
                    with open(file, "w", encoding="utf-8") as f:
                        json.dump(data, f)
            except (OSError, ValueError):
                pass


def wait(library, sid, report=lambda value, note: None, held=False):
    """Returns once the stream's source is its sharp copy (at once when it already is). Downloads it here when no
    other process is. held: this process holds the stream's lock, so it makes the switch itself."""
    while True:
        data = pending(sid)
        if data is None:
            return library.session(sid)
        if data.get("path") and os.path.isfile(data["path"]):
            lock = None if held else session_lock(sid)
            if held or lock:
                try:
                    switch(library, sid, data["path"])
                finally:
                    release(lock)
                return library.session(sid)
            report(1.0, "The 1440p copy is ready. Switching to it once the analysis is done")
            time.sleep(POLL)
            continue
        mine = download_lock(sid)
        if mine:            # nothing else is downloading it (the app was closed meanwhile, or it failed)
            try:
                download(sid, report)
            finally:
                release(mine)
            continue
        report(float(data.get("value") or 0), data.get("note") or "")
        time.sleep(POLL)
