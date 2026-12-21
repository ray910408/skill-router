import runpy
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "fit_classification.py"
fit = runpy.run_path(str(SCRIPT))


def test_category_limits_maximize_correct_labels_then_avoid_wrong_automatic_ones():
    rows = [
        ("A", 0.9, 0.30, "A"),
        ("B", 0.8, 0.10, "B"),
        ("C", 0.7, 0.04, "D"),
        ("A", 0.6, 0.20, "A"),
        ("B", 0.4, 0.30, ""),
    ]
    limits = fit["category_limits"](rows)
    assert limits["floor"] == 0.5 and limits["categories"] == (4, 0)
    assert limits["margin"] == 0.07
    assert limits["high"] == 0.07


def test_effect_limits_keep_review_free_read_only_above_every_modifying_lead():
    rows = [(0.3, "read-only"), (0.2, "modifying"), (0.1, "read-only"), (-0.05, "modifying")]
    limits = fit["effect_limits"](rows)
    assert limits["effect"] == 0.025 and limits["effects"] == (3, 1)
    assert limits["read_only"] == 0.25
