import json
import re
from pathlib import Path

import pytest

from skill_router.benchmark import _counter, _latencies, _load, effect_accuracy, evaluate, score
from skill_router.classify import normalize
from skill_router.service import Router
from skill_router.store import digest


def test_transfer_fixture_is_disjoint_and_frozen():
    path = Path(__file__).parent / "fixtures" / "transfer.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert digest(data) == "d66fc5947b021f5ef8165f91d4e4a72cb661adf8390a5b696c9cb836d1f3a75d"
    skills = {s["name"] for s in data["skills"]}
    assert len(skills) == 24 and skills.isdisjoint(s["name"] for s in _load("skills"))
    cases = data["cases"]
    assert len(cases) == len({c["id"] for c in cases}) == len({c["query"] for c in cases}) == 72
    training = {normalize(c["query"]) for c in _load("synthetic")}
    assert training.isdisjoint(normalize(c["query"]) for c in cases)
    assert {key for c in cases for key in c["required"]} == skills
    for case in cases:
        assert set(case["forbidden"]) <= skills
        assert set(case["required"]).isdisjoint(case["forbidden"])


def test_labels_and_disjoint_prompts():
    allowed = {i["name"] for i in _load("skills")}
    assert len(allowed) == 20
    prompts, ids = set(), set()
    for which, size in (
        ("tuning", 30),
        ("evaluation", 100),
        ("holdout", 60),
        ("workflows", 60),
        ("blind", 80),
    ):
        cases = _load(which)
        assert len(cases) == size
        assert {skill for case in cases for skill in case["required"]} == allowed
        for case in cases:
            assert case["language"] in {"zh-TW", "en", "mixed"}
            assert case["kind"] in {"single", "contrast", "multi", "explicit", "negative", "none"}
            key = re.sub(r"[\W_]", "", normalize(case["query"]))
            assert key and key not in prompts and case["id"] not in ids
            prompts.add(key)
            ids.add(case["id"])
            required = set(case["required"])
            forbidden = set(case["forbidden"])
            assert required <= allowed and forbidden <= allowed
            assert len(required) == len(case["required"]) and required.isdisjoint(forbidden)


def test_denominators_and_order():
    cases = [
        {"id": "A", "required": ["A", "B"], "forbidden": [], "language": "en", "kind": "multi"},
        {"id": "B", "required": [], "forbidden": ["C"], "language": "en", "kind": "none"},
        {"id": "C", "required": [], "forbidden": ["C"], "language": "en", "kind": "negative"},
    ]
    observed = [
        {"ranked": ["A", "C", "D", "B"], "shortlist": ["A"], "confidence": {"A": 0.9, "C": 0.2}},
        {"ranked": ["C"], "shortlist": ["C"], "confidence": {"C": 0.6}},
        {"ranked": ["C"], "shortlist": ["C"], "confidence": {"C": 0.6}},
    ]
    s = score(cases, observed)
    assert s["exact"] is None and s["recall_at_1"] == 0.5 and s["recall_at_3"] == 0.5
    assert s["recall_at_5"] == 1 and s["complete_at_3"] == 0 and s["complete_at_5"] == 1
    assert s["shortlist_recall"] == 0.5 and s["shortlist_complete"] == 0
    assert s["empty_on_none"] == 0 and s["empty_on_negative"] == 0 and s["forbidden_listed"] == 2
    # Only the positive case and the none case fail; exclusions are the host model's call.
    assert [f["id"] for f in s["failures"]] == ["A", "B"]
    assert s["calibration"]["items"] == 4 and 0 < s["calibration"]["brier"] < 1
    legacy = score(
        cases[:1], [{"ranked": ["A", "B"], "shortlist": ["B", "A"], "steps": ["B", "A"]}]
    )
    assert legacy["exact"] == 0 and legacy["complete_at_3"] == 1 and legacy["calibration"] is None
    assert _latencies([1, 2, 3])["p95_ms"] is None
    assert _latencies(list(range(1, 101)))["p95_ms"] == 95


def test_effect_accuracy_needs_every_label():
    gold = {"a": "read-only", "b": "modifying"}
    items = [{"name": "a", "effect": "read-only"}, {"name": "b", "effect": "read-only"}]
    assert effect_accuracy(items, gold) == {"accuracy": 0.5, "items": 2, "errors": ["b"]}
    assert effect_accuracy([{"name": "a"}], gold) is None
    assert set(_load("effects")) == {i["name"] for i in _load("skills")}


def test_tuning_reads_and_no_personal_writes(tmp_path):
    db = tmp_path / "catalog.sqlite"
    result = evaluate(db, dataset="tuning", models=["off"])
    assert not db.exists()
    router = Router(db, tmp_path)
    assert router.benchmark() == result
    (run,) = result["runs"]
    assert run["cases"] == 30 and run["requests"] == 0
    # Lexical only, with no taxonomy aliases (ADR 0001) and no model to suggest categories.
    assert run["exact"] is None and run["recall_at_3"] >= 0.65 and run["recall_at_1"] >= 0.5
    assert (
        run["empty_on_none"] == 1 and run["empty_on_negative"] == 1 and run["forbidden_listed"] == 0
    )
    # Lexical-only confidence is capped below the assist threshold, so nothing is shortlisted.
    assert run["shortlist_recall"] == 0 and run["mean_shortlist"] == 0
    assert not run["fallback"] and run["context_tokens"] is None
    assert str(tmp_path) not in json.dumps(result)


def test_bad_table_stops_before_running(tmp_path):
    table = tmp_path / "table"
    table.write_bytes(b"wrong")
    with pytest.raises(ValueError):
        _counter(table)
