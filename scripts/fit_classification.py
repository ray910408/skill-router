"""Fit the classification limits in skill_router/topic_review.py.

Usage: python scripts/fit_classification.py (with the local model artifacts installed)
Categories use tests/fixtures/classification.json only. Effects use the benchmark skills with
skill_router/data/effects.json. Never fit on the holdout fixture or skill_router/data/blind.json.
"""

import json
import sys
import tempfile
from itertools import batched
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from skill_router.embeddings import semantic_search_many  # noqa: E402
from skill_router.topic_review import _DOCUMENTS, _TOPICS  # noqa: E402


def scores(texts: list[str], model: str, cache: Path) -> list[dict]:
    result = []
    for batch in batched(texts, 9, strict=False):
        rankings, status = semantic_search_many(
            list(batch), _DOCUMENTS, {"model": model, "timeout": 60}, cache
        )
        if status["fallback"]:
            raise SystemExit(f"{model}: {status['fallback']}")
        result.extend(dict(ranking) for ranking in rankings)
    return result


def cuts(values) -> list[float]:
    """Zero and thresholds halfway between neighboring observations, including zero."""
    values = sorted({0.0, *values})
    return [0.0] + [(a + b) / 2 for a, b in zip(values, values[1:], strict=False)]


def category_limits(rows: list[tuple[str, float, float, str]]) -> dict:
    def outcome(floor, margin):
        picks = [(top if s >= floor and m >= margin else "", e) for top, s, m, e in rows]
        return sum(p == e for p, e in picks), sum(bool(p) and p != e for p, e in picks)

    # Most correct (an empty label counts), then fewest wrong, then the stricter margin.
    floor, margin = max(
        ((f, m) for f in cuts(r[1] for r in rows) for m in cuts(r[2] for r in rows)),
        key=lambda fm: (outcome(*fm)[0], -outcome(*fm)[1], fm[1], fm[0]),
    )
    # The smallest margin without a wrong assignment keeps the most automatic approvals.
    high = min(
        m
        for m in cuts(r[2] for r in rows)
        if m >= margin and not any(s >= floor and g >= m and t != e for t, s, g, e in rows)
    )
    return {"floor": floor, "margin": margin, "high": high, "categories": outcome(floor, margin)}


def effect_limits(rows: list[tuple[float, str]]) -> dict:
    def outcome(margin):
        picks = [
            (
                None
                if not lead or abs(lead) < margin
                else "read-only"
                if lead > 0
                else "modifying",
                g,
            )
            for lead, g in rows
        ]
        return sum(p == g for p, g in picks), sum(p is not None and p != g for p, g in picks)

    margin = max(cuts(abs(r[0]) for r in rows), key=lambda m: (outcome(m)[0], -outcome(m)[1], m))
    # Read-only without review only where no Modifying skill reaches the lead.
    read_only = min(
        t
        for t in [*cuts(lead for lead, _ in rows if lead > 0), 1.0]
        if t >= margin and all(g == "read-only" for lead, g in rows if lead >= t)
    )
    return {"effect": margin, "read_only": read_only, "effects": outcome(margin)}


def main() -> int:
    calibration = json.loads((ROOT / "tests/fixtures/classification.json").read_bytes())
    skills = json.loads((ROOT / "skill_router/data/skills.json").read_bytes())
    gold = json.loads((ROOT / "skill_router/data/effects.json").read_bytes())
    report = {}
    with tempfile.TemporaryDirectory() as folder:
        for model in ("minilm", "e5"):
            cache = Path(folder) / f"{model}.sqlite"
            texts = [f"{r['name']}: {r['description']}"[:4096] for r in calibration]
            rows = []
            for row, score in zip(calibration, scores(texts, model, cache), strict=True):
                ranked = sorted((v, k) for k, v in score.items() if k in _TOPICS)[::-1]
                (top_score, top), (runner_up, _) = ranked[:2]
                rows.append((top, top_score, top_score - runner_up, row["expected"]))
            texts = [f"{s['name']}: {s['description']}" for s in skills]
            leads = [
                (score["effect:read-only"] - score["effect:modifying"], gold[s["name"]])
                for s, score in zip(skills, scores(texts, model, cache), strict=True)
            ]
            report[model] = {**category_limits(rows), **effect_limits(leads)}
    for model, limits in report.items():
        # (correct, wrong) on the data each limit was fitted on.
        print(model, {k: v if isinstance(v, tuple) else round(v, 4) for k, v in limits.items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
