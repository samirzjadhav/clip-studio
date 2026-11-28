"""Downloads the approved reference videos at 360p for the editing measurements.

Reads reference-queue.json (pick_references.py) and saves each video as <folder>/<creator>/<id>.mp4, with the app's
own yt-dlp settings. It waits between videos so YouTube is not hammered, skips videos already there, and records
every result in <folder>/downloads.json: the file, or the date and the error when a video could not be fetched.
usage: download_references.py <reference-queue.json> <folder>
"""
import json
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import yt_dlp  # noqa: E402

from clipstudio.fetch import base_options  # noqa: E402

FORMAT = "bv*[height<=360][vcodec^=avc1]+ba[ext=m4a]/bv*[height<=360]+ba/b[height<=360]/b"


def safe(name):
    return "".join(c if c.isalnum() or c in " -_" else "_" for c in name).strip()


def main(queue_path, folder):
    queue = json.load(open(queue_path, encoding="utf-8"))
    log_path = os.path.join(folder, "downloads.json")
    log = json.load(open(log_path, encoding="utf-8")) if os.path.exists(log_path) else {}
    todo = [(creator, v) for creator, entry in queue.items() for v in entry["videos"]]
    for n, (creator, video) in enumerate(todo, 1):
        out_dir = os.path.join(folder, safe(creator))
        path = os.path.join(out_dir, video["id"] + ".mp4")
        if os.path.exists(path):
            log.setdefault(video["id"], {"creator": creator, "title": video["title"], "file": path, "ok": True})
            continue
        os.makedirs(out_dir, exist_ok=True)
        options = {**base_options(), "format": FORMAT, "merge_output_format": "mp4",
                   "outtmpl": os.path.join(out_dir, "%(id)s.%(ext)s"), "writeinfojson": True}
        entry = {"creator": creator, "title": video["title"], "date": time.strftime("%Y-%m-%d %H:%M")}
        try:
            try:
                with yt_dlp.YoutubeDL(options) as ydl:
                    info = ydl.extract_info("https://www.youtube.com/watch?v=" + video["id"], download=True)
            except yt_dlp.utils.DownloadError as first:
                if "403" not in str(first):
                    raise
                # YouTube sometimes refuses the separate video and audio streams; its plain 360p file (18) often
                # still comes through.
                time.sleep(random.uniform(20, 40))
                with yt_dlp.YoutubeDL({**options, "format": "18/b[height<=360]"}) as ydl:
                    info = ydl.extract_info("https://www.youtube.com/watch?v=" + video["id"], download=True)
            entry.update(ok=True, file=path, height=info.get("height"), fps=info.get("fps"),
                         channel=info.get("channel"), duration=info.get("duration"),
                         upload_date=info.get("upload_date"))
        except Exception as e:          # recorded, never guessed around
            entry.update(ok=False, error=str(e).strip().splitlines()[-1][:300])
        log[video["id"]] = entry
        json.dump(log, open(log_path, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
        print("%d/%d %s %s %s" % (n, len(todo), creator, video["id"], "ok" if entry["ok"] else entry["error"][:120]),
              flush=True)
        time.sleep(random.uniform(8, 20))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
