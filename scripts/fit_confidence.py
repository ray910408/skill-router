"""Fit the default confidence parameters on built-in synthetic requests only.

Usage: python scripts/fit_confidence.py [--dataset synthetic] [--examples FILE]
Prints skill_router/data/confidence.json. Never fit on evaluation sets. With --examples it also
fits `<model>+examples`, used for Versions that have example requests. --weights E,B ... reports
top-three hits and the fitted parameters on the same training requests for each candidate
recall.EXAMPLE_WEIGHT and recall.BODY_WEIGHT.
"""

import argparse
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from skill_router import recall  # noqa: E402
from skill_router.benchmark import _fixture, _load  # noqa: E402
from skill_router.recall import FEATURES, LIMIT, features, fit  # noqa: E402


def rows(router, cases, model):
    names = {i["id"]: i["name"] for i in router.search(limit=500)["items"]}
    if len(names) > LIMIT:
        raise ValueError("training requires the full candidate set")
    # Every candidate receives the same initial logit. Labels only enter the fit.
    table = {"lexical": {"bias": 0.0}, model: {"bias": 0.0}}
    out = []
    for case in cases:
        result = router.recall(case["query"], model=model, limit=LIMIT, calibration=table)
        if result["fallback"] or result["requests"] or result["actual_mode"] != "local":
            raise RuntimeError(f"expected local training data for {model} without fallback")
        for item in result["items"]:
            row = features(item["semantic"], item["lexical"])
            out.append((row, int(names[item["id"]] in case["required"])))
    return out


def hits(router, cases, model):
    """Required skills in the top three, the measure used to choose the body weight."""
    found = 0
    for case in cases:
        result = router.recall(case["query"], model=model, limit=3)
        if result["fallback"]:
            raise RuntimeError(f"expected local inference for {model}")
        found += len({i["name"] for i in result["items"]} & set(case["required"]))
    return found


def with_examples(router, cases, models, examples):
    table = base(router, cases, models)
    router.apply(
        router.preview([{"action": "config", "values": {"examples": examples}}])["operation"]
    )
    for model in models:
        data = [(r, y) for r, y in rows(router, cases, model) if r["semantic"] is not None]
        table[f"{model}+examples"] = fit(data, keys=FEATURES)
    return table


def base(router, cases, models):
    table = {"lexical": fit(rows(router, cases, "off"), keys=("lexical",))}
    for model in models:
        data = [(r, y) for r, y in rows(router, cases, model) if r["semantic"] is not None]
        table[model] = fit(data, keys=FEATURES)
    return table


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", default="synthetic", choices=("synthetic", "tuning"))
    parser.add_argument("--models", nargs="+", default=["minilm", "e5"])
    parser.add_argument("--examples", type=Path, help="JSON object of example requests")
    parser.add_argument("--weights", nargs="+", help="example,body weight pairs to compare")
    args = parser.parse_args()
    cases = _load(args.dataset)
    examples = json.loads(args.examples.read_text(encoding="utf-8")) if args.examples else None
    with tempfile.TemporaryDirectory() as folder:
        # The examples fit adds them after the base fit.
        router = _fixture(Path(folder), "codex", _load("skills"), args.weights and examples)
        if examples and not args.weights:
            return print(json.dumps(with_examples(router, cases, args.models, examples), indent=2))
        for pair in args.weights or []:
            recall.EXAMPLE_WEIGHT, recall.BODY_WEIGHT = map(float, pair.split(","))
            report = {"weights": pair, "required": sum(len(c["required"]) for c in cases)}
            for model in args.models:
                data = [(r, y) for r, y in rows(router, cases, model) if r["semantic"] is not None]
                report[model] = {"top3": hits(router, cases, model), **fit(data, keys=FEATURES)}
            print(json.dumps(report), file=sys.stderr)
        if args.weights:
            return
        print(json.dumps(base(router, cases, args.models), indent=2))


if __name__ == "__main__":
    main()
