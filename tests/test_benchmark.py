import json
import re

import pytest

from skill_router.benchmark import _counter, _latencies, _load, evaluate, score
from skill_router.classify import normalize
from skill_router.service import Router


def test_labels_and_disjoint_prompts():
    allowed = {i["name"] for i in _load("skills")}
    assert len(allowed) == 20
    prompts, ids = set(), set()
    for which, size in (("tuning", 30), ("evaluation", 100), ("holdout", 60), ("workflows", 60)):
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
    ]
    observed = [
        {"steps": ["B", "A"], "candidates": ["A", "C", "D", "B"]},
        {"steps": ["C"], "candidates": ["C"]},
    ]
    s = score(cases, observed)
    assert s["exact"] == 0 and s["complete_candidates"] == 1
    assert s["recall_at_3"] == 0.5 and s["complete_at_3"] == 0
    assert s["missed_cases"] == 0 and s["forbidden_cases"] == s["false_positives"] == 1
    assert _latencies([1, 2, 3])["p95_ms"] is None
    assert _latencies(list(range(1, 101)))["p95_ms"] == 95


def test_tuning_reads_and_no_personal_writes(tmp_path):
    db = tmp_path / "catalog.sqlite"
    result = evaluate(db, dataset="tuning", models=["off"])
    assert not db.exists()
    router = Router(db, tmp_path)
    assert router.benchmark() == result
    (run,) = result["runs"]
    assert run["cases"] == 30 and run["requests"] == 0
    assert run["exact"] >= 0.95 and not run["false_positives"]
    assert not run["fallback"] and run["context_tokens"] is None
    assert str(tmp_path) not in json.dumps(result)


def test_bad_table_stops_before_running(tmp_path):
    table = tmp_path / "table"
    table.write_bytes(b"wrong")
    with pytest.raises(ValueError):
        _counter(table)
