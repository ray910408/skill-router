import json
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "measure_classification.py"
compare = runpy.run_path(str(SCRIPT))["compare"]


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
