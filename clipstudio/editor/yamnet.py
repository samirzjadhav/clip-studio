"""YAMNet's class names, from the official class map (tensorflow/models, research/audioset/yamnet/
yamnet_class_map.csv, Apache License 2.0), kept beside this file and checked by its hash.

Used to pick classes by name rather than by number from memory, and by tests that keep every class number the app
uses tied to the right name.
"""
import csv
import hashlib
import os

CLASS_MAP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "yamnet_class_map.csv")
SHA256 = "cdf24d193e196d9e95912a2667051ae203e92a2ba09449218ccb40ef787c6df2"
# The classes the event track reads beyond sound.py's lanes, by kind of event.
AMBIENCE = {"footsteps": (48,), "scary music": (276,), "creak": (480,), "thump or bang": (454, 460),
            "door": (348, 351, 353), "breathing": (36,), "heartbeat": (59,), "growl": (74,),
            "whoosh": (453,), "sound effect": (498,)}


def names():
    """{index: display name}. Raises if the file is not the one this app was checked against."""
    with open(CLASS_MAP, "rb") as f:
        data = f.read()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise RuntimeError("The YAMNet class map does not match its expected hash.")
    rows = list(csv.reader(data.decode("utf-8").splitlines()))[1:]
    return {int(r[0]): r[2] for r in rows}
