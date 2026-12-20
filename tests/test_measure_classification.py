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


def test_policy_metrics_and_corrections_survive_updated_catalog():
    rows = [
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
    report = compare(rows)
    assert report["cases"] == 5
    smart, auto, manual = (report["policies"][name] for name in ("smart", "auto", "manual"))
    assert smart == {
        "automatic": 2,
        "automatic_rate": 0.4,
        "pending": 3,
        "pending_rate": 0.6,
        "unclassified": 0,
        "wrong_automatic": 2,
        "wrong_automatic_rate": 1,
        "corrections_needed": 4,
        "corrections_applied": 4,
        "cleared_categories": 1,
        "corrections_persisted": 4,
        "corrected_reviews_reopened": 4,
        "corrections_remaining_after_rescan": 0,
    }
    assert auto["automatic"] == 3
    assert auto["pending"] == 0
    assert auto["unclassified"] == 2
    assert auto["wrong_automatic_rate"] == pytest.approx(2 / 3)
    assert auto["corrections_needed"] == 3
    assert auto["corrections_applied"] == auto["corrections_persisted"] == 3
    assert auto["cleared_categories"] == 1
    assert auto["corrections_remaining_after_rescan"] == 0
    assert manual["automatic"] == 0
    assert manual["pending_rate"] == 1
    assert manual["wrong_automatic_rate"] is None
    assert manual["corrections_needed"] == manual["corrections_persisted"] == 3
    assert manual["corrections_remaining_after_rescan"] == 0


def test_empty_fixture_leaves_all_rates_unavailable():
    report = compare([])
    assert report["cases"] == 0
    for policy in report["policies"].values():
        assert all(value is None for key, value in policy.items() if key.endswith("_rate"))
        assert all(value == 0 for key, value in policy.items() if not key.endswith("_rate"))


@pytest.mark.parametrize("model", ["minilm", "e5"])
def test_semantic_proposals_stay_separate_from_automatic_assignments(monkeypatch, model):
    expected_category = "Development/Testing/Performance"

    def rank(queries, documents, config, cache):
        assert config["model"] == model
        assert 0 < config["timeout"] <= 20
        ranking = [(expected_category, 0.96)] + [
            (label, 0.75) for label in documents if label != expected_category
        ]
        return [ranking for _ in queries], {
            "model": model,
            "space": "a" * 64,
            "fallback": None,
            "cache_hits": 0,
        }

    monkeypatch.setattr(topic_review, "semantic_search_many", rank)
    rows = [
        {
            "name": "times",
            "description": "Measure elapsed intervals.",
            "expected": expected_category,
        },
        {"name": "studio", "description": "Arrange layouts.", "expected": "Design/Web"},
        {
            "name": "benchmark",
            "description": "Measure times.",
            "expected": expected_category,
        },
    ]

    report = compare(rows, model=model)

    assert report["model"] == model
    for policy, automatic, wrong, corrections in (
        ("smart", 1, 0, 2),
        ("auto", 3, 1, 1),
        ("manual", 0, 0, 3),
    ):
        metrics = report["policies"][policy]
        assert metrics["semantic_evaluated"] == 2
        assert metrics["semantic_proposals"] == 2
        assert metrics["correct_semantic_proposals"] == 1
        assert metrics["wrong_semantic_proposals"] == 1
        assert metrics["automatic"] == automatic
        assert metrics["wrong_automatic"] == wrong
        assert metrics["corrections_applied"] == metrics["corrections_persisted"] == corrections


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
