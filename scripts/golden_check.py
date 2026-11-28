"""Scores the classic and the context-aware long video planners against your golden excerpts (task 4.3).

Both planners are run fresh for each golden excerpt's stream, without touching the plan saved for that stream.
usage: golden_check.py [golden folder]   (default: docs/ai-editor/golden and the app's own golden folder)
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from clipstudio.db import Library  # noqa: E402
from clipstudio import worker  # noqa: E402


def main(folder=None):
    print(json.dumps(worker.golden_scores(Library(), folder), indent=1))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
