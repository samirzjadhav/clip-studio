"""Measures every downloaded reference video with the v3 method (stylemeter.py).

Reads <folder>/downloads.json (download_references.py) and writes one file per video to
docs/research/measurements/v3/<creator>__<id>.json. Videos already measured with this version are skipped, so it can
run again as more downloads finish. A video that cannot be measured is recorded with its error.
usage: measure_style_v3.py <download folder> [workers]
"""
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import stylemeter  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.dirname(HERE)), "docs", "research", "measurements", "v3")


def out_path(creator, vid):
    return os.path.join(OUT, "%s__%s.json" % ("".join(c if c.isalnum() else "_" for c in creator), vid))


def one(job):
    vid, entry = job
    meta = {"id": vid, "url": "https://www.youtube.com/watch?v=" + vid, "creator": entry["creator"],
            "title": entry.get("title"), "channel": entry.get("channel"), "upload_date": entry.get("upload_date"),
            "downloaded_height": entry.get("height")}
    info = os.path.splitext(entry["file"])[0] + ".info.json"
    if os.path.exists(info):
        try:
            data = json.load(open(info, encoding="utf-8"))
            meta.update(channel=data.get("channel"), duration=data.get("duration"), title=data.get("title"),
                        upload_date=data.get("upload_date"), chapters=data.get("chapters"))
        except ValueError:
            pass
    path = out_path(entry["creator"], vid)
    try:
        result = stylemeter.measure(entry["file"], meta, say=lambda stage: None)
    except Exception as e:
        result = {"tool": stylemeter.VERSION, "video": meta, "error": str(e)[-300:]}
    stylemeter.save(result, path)
    return vid, result.get("error", "ok")


def main(folder, workers=2):
    os.makedirs(OUT, exist_ok=True)
    log = json.load(open(os.path.join(folder, "downloads.json"), encoding="utf-8"))
    earlier = os.path.join(folder, "earlier.json")          # the videos measured with v2, downloaded before
    if os.path.exists(earlier):
        log.update(json.load(open(earlier, encoding="utf-8")))
    jobs = []
    for vid, entry in log.items():
        if not entry.get("ok"):
            continue
        path = out_path(entry["creator"], vid)
        if os.path.exists(path):
            try:
                if json.load(open(path, encoding="utf-8")).get("tool") == stylemeter.VERSION:
                    continue
            except ValueError:
                pass
        jobs.append((vid, entry))
    with ProcessPoolExecutor(workers) as pool:
        for vid, state in pool.map(one, jobs):
            print(vid, state, flush=True)


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 2)
