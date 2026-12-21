import hashlib
import json
import re
import runpy
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

from skill_router import topic_review
from skill_router.classify import TOPICS

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "measure_classification.py"
compare = runpy.run_path(str(SCRIPT))["compare"]


def test_holdout_has_one_skill_per_topic_and_language_with_separate_controls(tmp_path):
    fixtures = SCRIPT.parents[1] / "tests" / "fixtures"
    fixture = (fixtures / "classification_holdout.json").read_text(encoding="utf-8")
    evidence = SCRIPT.parents[1] / "doc" / "results" / "classification-holdout.json"
    assert (
        hashlib.sha256(fixture.encode()).hexdigest()
        == json.loads(evidence.read_bytes())["fixture_sha256"]
    )
    data = json.loads(fixture)
    calibration = json.loads((fixtures / "classification.json").read_bytes())
    assert len(data) == 56
    for field in ("name", "description"):
        values = {item[field] for item in data}
        assert len(values) == len(data)
        assert values.isdisjoint(item[field] for item in calibration)
    assert all(set(item) == {"name", "description", "expected"} for item in data)
    for chinese in (False, True):
        labels = Counter(
            item["expected"]
            for item in data
            if bool(re.search(r"[\u3400-\u9fff]", item["description"])) == chinese
        )
        assert labels == {topic.category: 1 for topic in TOPICS} | {"": 6}
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--dataset", "holdout"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        timeout=30,
    )
    report = json.loads(result.stdout)
    assert report["dataset"] == "holdout" and report["cases"] == len(data)
    for stats in report["policies"].values():
        assert stats["automatic"] + stats["pending"] + stats["unclassified"] == len(data)
        assert stats["corrections_remaining_after_rescan"] == 0


ROWS = [
    {"name": "benchmark", "description": "Measure times.", "expected": "Development/Review"},
    {"name": "pdf", "description": "Organize recipe cards.", "expected": ""},
    {
        "name": "times",
        "description": "Compare latency.",
        "expected": "Development/Testing/Performance",
    },
    {"name": "misc", "description": "Sort decorative stones.", "expected": ""},
    {"name": "studio", "description": "Arrange layouts.", "expected": "Design/Web"},
]


@pytest.mark.parametrize(("model", "narrow"), [("minilm", 0.85), ("e5", 0.899)])
def test_policy_metrics_and_corrections_survive_updated_catalog(monkeypatch, model, narrow):
    # (category, top score, runner-up) per skill. Every Effect lead is clearly Modifying.
    answers = {
        "benchmark": ("Development/Testing/Performance", 0.9, 0.5),
        "pdf": ("Documents/PDF", 0.9, 0.5),
        "times": ("Development/Testing/Performance", 0.9, 0.5),
        "misc": ("Planning", 0.3, 0.2),
        "studio": ("Design/Web", 0.9, narrow),
    }

    def rank(queries, documents, config, cache):
        assert config["model"] == model and 0 < config["timeout"] <= 20
        rankings = []
        for query in queries:
            category, score, runner_up = answers[query.partition(":")[0]]
            scores = dict.fromkeys(documents, 0.1)
            other = next(k for k in documents if k not in (category,) and "/" in k)
            scores |= {category: score, other: runner_up}
            scores |= {"effect:read-only": 0.2, "effect:modifying": 0.5}
            rankings.append(sorted(scores.items(), key=lambda row: -row[1]))
        return rankings, {"model": model, "space": "a" * 64, "fallback": None, "cache_hits": 0}

    monkeypatch.setattr(topic_review, "semantic_search_many", rank)
    report = compare(ROWS, model=model)
    assert report["cases"] == 5 and report["model"] == model
    smart, auto, manual = (report["policies"][name] for name in ("smart", "auto", "manual"))
    assert smart == {
        "accuracy": 0.4,
        "proposal_accuracy": 0.6,
        "automatic": 3,
        "automatic_rate": 0.6,
        "pending": 2,
        "pending_rate": 0.4,
        "unclassified": 0,
        "wrong_automatic": 2,
        "wrong_automatic_rate": pytest.approx(2 / 3),
        "corrections_needed": 3,
        "corrections_applied": 3,
        "cleared_categories": 1,
        "corrections_persisted": 3,
        "corrected_reviews_reopened": 3,
        "corrections_remaining_after_rescan": 0,
        "semantic_evaluated": 5,
        "semantic_proposals": 4,
        "correct_semantic_proposals": 2,
        "wrong_semantic_proposals": 2,
    }
    assert (auto["automatic"], auto["pending"], auto["unclassified"]) == (4, 0, 1)
    assert auto["accuracy"] == 0.6 and auto["wrong_automatic_rate"] == 0.5
    assert auto["corrections_needed"] == auto["corrections_persisted"] == 2
    assert auto["cleared_categories"] == 1
    assert auto["corrections_remaining_after_rescan"] == 0
    assert manual["automatic"] == 0 and manual["pending_rate"] == 1
    assert manual["wrong_automatic_rate"] is None and manual["accuracy"] == 0.4
    assert manual["corrections_needed"] == manual["corrections_persisted"] == 3
    assert manual["corrections_remaining_after_rescan"] == 0


def test_without_a_model_every_skill_waits_for_a_reviewer():
    report = compare(ROWS)
    smart, auto, manual = (report["policies"][name] for name in ("smart", "auto", "manual"))
    assert smart["automatic"] == manual["automatic"] == auto["automatic"] == 0
    assert smart["pending"] == manual["pending"] == 5 and auto["unclassified"] == 5
    for policy in (smart, auto, manual):
        assert policy["accuracy"] == policy["proposal_accuracy"] == 0.4
        assert policy["corrections_needed"] == policy["corrections_persisted"] == 3


def test_empty_fixture_leaves_all_rates_unavailable():
    report = compare([])
    assert report["cases"] == 0
    for policy in report["policies"].values():
        rates = {key for key in policy if key.endswith(("_rate", "accuracy"))}
        assert all(policy[key] is None for key in rates)
        assert all(value == 0 for key, value in policy.items() if key not in rates)


def test_semantic_fallback_fails_measurement(monkeypatch):
    def model_unavailable(queries, documents, config, cache):
        return [], {"fallback": "model_missing"}

    monkeypatch.setattr(topic_review, "semantic_search_many", model_unavailable)
    rows = [{"name": "times", "description": "Measure elapsed intervals.", "expected": ""}]

    with pytest.raises(RuntimeError, match=r"Semantic classification \(minilm\).*model_missing"):
        compare(rows, model="minilm")


def test_script_emits_only_aggregate_json_from_any_working_directory(tmp_path):
    result = subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    report = json.loads(result.stdout)
    assert report.keys() == {"cases", "policies"}
    assert report["cases"] == 40
    assert report["policies"].keys() == {"smart", "auto", "manual"}
    for stats in report["policies"].values():
        assert all(value is None or type(value) in (int, float) for value in stats.values())
        assert stats["automatic"] + stats["pending"] + stats["unclassified"] == report["cases"]
        assert stats["corrections_applied"] == stats["corrections_persisted"]
