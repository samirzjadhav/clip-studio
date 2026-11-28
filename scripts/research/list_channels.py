"""Lists each creator's recent uploads (metadata only, nothing downloaded) to choose reference videos from."""
import json
import os
import subprocess
import sys
import time

PY = sys.executable
OUT = sys.argv[1] if len(sys.argv) > 1 else "channels.json"
CREATORS = [
    ("BeastBoyShub", "india", "@BeastBoyShub"), ("Xyaa", "india", "@XyaaLive"),
    ("Live Insaan", "india", "@liveinsaan"), ("CarryisLive", "india", "@CarryisLive"),
    ("PyarSM", "india", "@PyarSM"), ("Techno Gamerz", "india", "@TechnoGamerzOfficial"),
    ("Mythpat", "india", "@Mythpat"), ("GamerFleet", "india", "@NotGamerFleet"),
    ("YesSmartyPie", "india", "@YesSmartyPie"), ("MortaL", "india", "@MortaLyt"),
    ("Scout", "india", "@officialscoutop"), ("Dynamo Gaming", "india", "@DynamoGaming"),
    ("Total Gaming", "india", "@TotalGaming093"), ("Jonathan Gaming", "india", "@JONATHANGAMINGYT"),
    ("Payal Gaming", "india", "@PAYALGAMING"),
    ("Markiplier", "intl", "@markiplier"), ("CoryxKenshin", "intl", "@CoryxKenshin"),
    ("Jacksepticeye", "intl", "@jacksepticeye"), ("VanossGaming", "intl", "@VanossGaming"),
    ("SovietWomble", "intl", "@SovietWomble"), ("CaptainSparklez", "intl", "@CaptainSparklez"),
    ("DanTDM", "intl", "@DanTDM"), ("theRadBrad", "intl", "@theRadBrad"), ("MrBeast Gaming", "intl", "@MrBeastGaming"),
]
done = json.load(open(OUT, encoding="utf-8")) if os.path.exists(OUT) else {}
for name, region, handle in CREATORS:
    if done.get(name, {}).get("videos"):
        continue
    url = "https://www.youtube.com/%s/videos" % handle
    r = subprocess.run([PY, "-m", "yt_dlp", "--flat-playlist", "--no-warnings", "-I", "1:40", "-J", url],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    entry = {"region": region, "handle": handle, "url": url, "videos": [], "error": ""}
    try:
        data = json.loads(r.stdout or "null") or {}
        if not data:
            raise ValueError
        entry["channel"] = data.get("channel") or data.get("title")
        entry["followers"] = data.get("channel_follower_count")
        for v in data.get("entries") or []:
            entry["videos"].append({k: v.get(k) for k in ("id", "title", "duration", "view_count")})
    except ValueError:
        entry["error"] = (r.stderr.strip().splitlines() or ["no output"])[-1][:300]
    done[name] = entry
    json.dump(done, open(OUT, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print(name, len(entry["videos"]), entry["error"][:120], flush=True)
    time.sleep(4)
sys.exit(0)
