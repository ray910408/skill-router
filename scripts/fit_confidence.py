"""Fit the default confidence parameters on built-in synthetic requests only.

Usage: python scripts/fit_confidence.py [--dataset synthetic]
Prints a DEFAULT_CALIBRATION table for skill_router/recall.py. Never fit on evaluation sets.
"""

import argparse
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from skill_router.benchmark import _fixture, _load  # noqa: E402
from skill_router.recall import FEATURES, LIMIT, features, fit  # noqa: E402

# Every eligible Version clears the floor, so the fit sees irrelevant candidates too.
_OPEN = {"minilm": {"bias": 30.0}, "e5": {"bias": 30.0}, "lexical": {"bias": 30.0}}


def rows(router, cases, model):
    names = {i["id"]: i["name"] for i in router.search(limit=500)["items"]}
    out = []
    for case in cases:
        result = router.recall(case["query"], model=model, limit=LIMIT, calibration=_OPEN)
        for item in result["items"]:
            row = features(item["semantic"], item["lexical"])
            out.append((row, int(names[item["id"]] in case["required"])))
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", default="synthetic", choices=("synthetic", "tuning"))
    parser.add_argument("--models", nargs="+", default=["minilm", "e5"])
    args = parser.parse_args()
    cases = _load(args.dataset)
    table = {}
    with tempfile.TemporaryDirectory() as folder:
        router = _fixture(Path(folder), "codex", _load("skills"))
        lexical = [(r, y) for r, y in rows(router, cases, "off")]
        table["lexical"] = fit(lexical, keys=("lexical",))
        for model in args.models:
            data = [(r, y) for r, y in rows(router, cases, model) if r["semantic"] is not None]
            if not data:
                print(f"{model}: no vectors, skipped", file=sys.stderr)
                continue
            table[model] = fit(data, keys=FEATURES)
    print(json.dumps(table, indent=2))


if __name__ == "__main__":
    main()
