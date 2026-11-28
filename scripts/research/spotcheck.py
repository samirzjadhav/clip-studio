"""Contact sheets for judging measured events by eye, and the record of those judgements.

`sheet` picks up to four events of each checked kind from a v3 measurement (evenly spread through the video) and
draws them one per row: just before, just after and a little after. The judgements go into
docs/research/spotchecks.json as {video id: [{"t", "kind", "verdict", "note", "tool"}]}, verdict being confirmed,
rejected or undecided. `precision` turns them into the share confirmed per kind, counting undecided apart.
usage: spotcheck.py sheet <measurement.json> <video file> <out.png>
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import stylemeter  # noqa: E402

RECORDS = os.path.join(os.path.dirname(os.path.dirname(HERE)), "docs", "research", "spotchecks.json")
CHECKED = (("jump cut", ("jump cut", "cut")), ("zoom", ("snap zoom", "zoom ramp")),
           ("freeze", ("freeze", "still screen")))
PER_KIND = 4


def picks(measurement):
    """[(time, kind label)] to judge: up to PER_KIND of each checked kind, spread evenly."""
    out = []
    for label, kinds in CHECKED:
        found = [e for e in measurement["events"] if e["kind"] in kinds]
        if not found:
            continue
        step = len(found) / min(PER_KIND, len(found))
        out += [(found[int(i * step + step / 2)]["t"], found[int(i * step + step / 2)]["kind"])
                for i in range(min(PER_KIND, len(found)))]
    return out


def sheet(measurement_path, video, out):
    m = json.load(open(measurement_path, encoding="utf-8"))
    rows = picks(m)
    if not rows:
        return []
    stylemeter.contact_sheet(video, [t for t, _ in rows], out, width=160)
    return rows


def load():
    return json.load(open(RECORDS, encoding="utf-8")) if os.path.exists(RECORDS) else {}


def record(video_id, t, kind, verdict, note="", tool=stylemeter.VERSION):
    assert verdict in ("confirmed", "rejected", "undecided")
    records = load()
    rows = [r for r in records.get(video_id, []) if not (abs(r["t"] - t) < .01 and r["kind"] == kind
                                                          and r["tool"] == tool)]
    rows.append({"t": t, "kind": kind, "verdict": verdict, "note": note, "tool": tool})
    records[video_id] = sorted(rows, key=lambda r: r["t"])
    with open(RECORDS, "w", encoding="utf-8") as f:
        json.dump(records, f, indent=1, ensure_ascii=False)


def precision(rows):
    """{kind: (confirmed, rejected, undecided, precision or None)}; precision counts decided events only."""
    out = {}
    for r in rows:
        c = out.setdefault(r["kind"], [0, 0, 0])
        c[("confirmed", "rejected", "undecided").index(r["verdict"])] += 1
    return {k: (a, b, u, round(a / (a + b), 2) if a + b else None) for k, (a, b, u) in out.items()}


if __name__ == "__main__":
    if sys.argv[1] == "sheet":
        for t, kind in sheet(sys.argv[2], sys.argv[3], sys.argv[4]):
            print(t, kind)
