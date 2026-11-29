"""Task 2.6: can a zero-shot image model (CLIP ViT-B/32, 8-bit ONNX) tell which game a frame shows?

    sample   <download folder> <frames folder>   26 frames a game, evenly spread, plus a contact sheet per game
    run      <frames folder>                     classifies the frames kept after checking by eye

Frames are checked by eye before scoring: docs/research/gameid-labels.json lists, per game, the frames rejected as
not gameplay (a full-screen webcam, a menu, black). The first 20 kept frames of each game are scored. The model
picks from every game in Clip Studio's catalogue plus the test games it lacks, so it is not handed the answer list.
Adopted only at 90% top-1 accuracy or better (design D6).
"""
import glob
import json
import os
import subprocess
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from clipstudio import games  # noqa: E402
from clipstudio.paths import data_dir, tool  # noqa: E402

MODEL = os.path.join(data_dir(), "models", "clip-vit-b32")
LABELS = os.path.join(ROOT, "docs", "research", "gameid-labels.json")
TEST = {"Phantom Blade Zero": ["4KiJJLR2Cto", "qX0C9F_yxwE"],
        "GTA VI": ["6y23cQpanKA", "rQLEb0W7REo", "CukTYtF72KY"],
        "GTA V": ["Xv2hqJKcq2c", "ofgPZp3-WEg"],
        "Minecraft": ["euvUkqQy6gs", "OFKEXl9DTLY", "B73MdK-f5yc", "QF5YpZI1wnk"],
        "BGMI": ["NbG3UITd_j0", "yO_TTb1b4Uo", "EBY2fqQEoEM"],
        "Delta Force": ["LwnGruokYMI", "gYFKJ8d5_bE"],
        "Granny": ["QiLIPHO5ULA", "gAzDaX2X1XE", "RTFTTlClm_o"],
        "Arma 3": ["FhOq8wDVvAE", "vSXurjyWzJU"],
        "Roblox": ["l-olx6G_b0s", "S4dShKZqqDc"],
        "Free Fire": ["mzpTzkcL93E"]}
EXTRA = ["Granny", "Delta Force", "Arma 3", "Holdfast: Nations at War", "Moon Sweepers", "Hytale", "Happy Wheels",
         "Smashing Bottles", "Gas Station Simulator", "Infinite Shift", "Those Nights at Fredbear's"]
PER_GAME, SAMPLE = 20, 26
TEMPLATES = ("a screenshot of the video game {}", "gameplay footage of {}", "{} video game")
MEAN, STD = np.array([0.4815, 0.4578, 0.4082]), np.array([0.2686, 0.2613, 0.2758])


def safe(name):
    return "".join(c if c.isalnum() else "_" for c in name)


def sample(download_folder, frames):
    log = json.load(open(os.path.join(download_folder, "downloads.json"), encoding="utf-8"))
    log.update(json.load(open(os.path.join(download_folder, "earlier.json"), encoding="utf-8")))
    from clipstudio.media import probe
    for game, vids in TEST.items():
        out = os.path.join(frames, safe(game))
        os.makedirs(out, exist_ok=True)
        spots = []
        for vid in vids:
            dur = probe(log[vid]["file"])["duration"]
            n = SAMPLE // len(vids) + (1 if vids.index(vid) < SAMPLE % len(vids) else 0)
            spots += [(vid, dur * (.1 + .8 * (i + .5) / n)) for i in range(n)]
        paths = []
        for i, (vid, t) in enumerate(spots):
            path = os.path.join(out, "%02d_%s_%d.jpg" % (i, vid, t))
            subprocess.run([tool("ffmpeg"), "-v", "error", "-y", "-ss", "%.1f" % t, "-i", log[vid]["file"],
                            "-frames:v", "1", "-vf", "scale=640:360", "-q:v", "3", path], check=True)
            paths.append(path)
        sheet = np.zeros((90 * 5, 160 * 6, 3), np.uint8)
        for i, p in enumerate(paths):
            img = cv2.resize(cv2.imread(p), (160, 90))
            cv2.putText(img, str(i), (4, 18), cv2.FONT_HERSHEY_SIMPLEX, .6, (0, 0, 0), 3)
            cv2.putText(img, str(i), (4, 18), cv2.FONT_HERSHEY_SIMPLEX, .6, (255, 255, 0), 1)
            sheet[(i // 6) * 90:(i // 6 + 1) * 90, (i % 6) * 160:(i % 6 + 1) * 160] = img
        cv2.imwrite(os.path.join(frames, "sheet_%s.png" % safe(game)), sheet)
        print(game, len(paths))


def candidates():
    names = [g["name"] for k, g in games.GAMES.items()
             if g.get("kind") != "stream" and not g.get("generic") and k not in ("retro", "other")]
    return sorted(set(names + EXTRA + list(TEST)))


class Clip:
    def __init__(self):
        import onnxruntime
        from tokenizers import Tokenizer
        self.vision = onnxruntime.InferenceSession(os.path.join(MODEL, "onnx", "vision_model_quantized.onnx"),
                                                   providers=["CPUExecutionProvider"])
        self.text = onnxruntime.InferenceSession(os.path.join(MODEL, "onnx", "text_model_quantized.onnx"),
                                                 providers=["CPUExecutionProvider"])
        self.tok = Tokenizer.from_file(os.path.join(MODEL, "tokenizer.json"))

    def image(self, path):
        img = cv2.cvtColor(cv2.imread(path), cv2.COLOR_BGR2RGB)
        h, w = img.shape[:2]
        s = 224 / min(h, w)
        img = cv2.resize(img, (round(w * s), round(h * s)), interpolation=cv2.INTER_CUBIC)
        h, w = img.shape[:2]
        y, x = (h - 224) // 2, (w - 224) // 2
        img = (img[y:y + 224, x:x + 224] / 255.0 - MEAN) / STD
        x = img.transpose(2, 0, 1)[None].astype(np.float32)
        out = self.vision.run(None, {self.vision.get_inputs()[0].name: x})
        emb = next(o for o, meta in zip(out, self.vision.get_outputs()) if "embed" in meta.name)
        return emb[0] / np.linalg.norm(emb[0])

    def texts(self, texts):
        ids = [self.tok.encode(t).ids for t in texts]
        n = max(len(i) for i in ids)
        pad = self.tok.token_to_id("<|endoftext|>")
        arr = np.array([i + [pad] * (n - len(i)) for i in ids], np.int64)
        feed = {self.text.get_inputs()[0].name: arr}
        if len(self.text.get_inputs()) > 1:
            feed[self.text.get_inputs()[1].name] = (np.arange(n)[None] < np.array([[len(i)] for i in ids])).astype(
                np.int64)
        out = self.text.run(None, feed)
        emb = next(o for o, meta in zip(out, self.text.get_outputs()) if "embed" in meta.name)
        return emb / np.linalg.norm(emb, axis=1, keepdims=True)


def run(frames):
    labels = json.load(open(LABELS, encoding="utf-8"))
    clip = Clip()
    names = candidates()
    classes = np.stack([clip.texts([t.format(n) for t in TEMPLATES]).mean(axis=0) for n in names])
    classes /= np.linalg.norm(classes, axis=1, keepdims=True)
    results, wrong = {}, []
    for game in TEST:
        rejected = set(labels["rejected"].get(game, []))
        paths = sorted(glob.glob(os.path.join(frames, safe(game), "*.jpg")))
        kept = [p for p in paths if int(os.path.basename(p)[:2]) not in rejected][:PER_GAME]
        right = 0
        for p in kept:
            pick = names[int(np.argmax(classes @ clip.image(p)))]
            right += pick == game
            if pick != game:
                wrong.append((game, os.path.basename(p), pick))
        results[game] = (right, len(kept))
    total = sum(r for r, _ in results.values()), sum(n for _, n in results.values())
    return {"model": "Xenova/clip-vit-base-patch32 @ 6b7c5237, 8-bit ONNX (vision_model_quantized, "
                     "text_model_quantized)", "candidates": len(names), "per_game": results, "total": total,
            "accuracy": round(total[0] / max(total[1], 1), 3), "wrong": wrong}


if __name__ == "__main__":
    if sys.argv[1] == "sample":
        sample(sys.argv[2], sys.argv[3])
    else:
        print(json.dumps(run(sys.argv[2]), indent=1, ensure_ascii=False))
