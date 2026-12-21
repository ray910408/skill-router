import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from skill_router import topic_review
from skill_router.classify import TOPICS

SPACE = "a" * 64
TOP, SECOND = TOPICS[:2]
PRIVATE = "unpublished skill description"
ITEMS = {"internal-id": PRIVATE}


def _ranking(score=0.7, runner_up=0.5, read=0.2, modify=0.3):
    effects = [("effect:read-only", read), ("effect:modifying", modify)]
    if isinstance(modify, float) and modify > read:
        effects.reverse()
    return [(TOP.category, score), (SECOND.category, runner_up), *effects] + [
        (topic.category, -0.1) for topic in TOPICS[2:]
    ]


def _result(**overrides):
    return {"model": "minilm", "space": SPACE, "fallback": None, "cache_hits": 0, **overrides}


@pytest.mark.parametrize(
    ("model", "high_score", "low_score", "narrow_runner"),
    [("minilm", 0.6, 0.46, 0.58), ("e5", 0.87, 0.84, 0.8699)],
)
def test_floor_margin_and_suggestion(
    monkeypatch, tmp_path, model, high_score, low_score, narrow_runner
):
    def search(queries, documents, config, cache):
        assert queries == ["accepted", "low score", "small margin"]
        assert set(documents) == {t.category for t in TOPICS} | {
            "effect:read-only",
            "effect:modifying",
        }
        assert all(text not in documents.values() for text in queries)
        return [
            _ranking(high_score, 0.4),
            _ranking(low_score, 0.4),
            _ranking(high_score, narrow_runner),
        ], _result(model=model)

    monkeypatch.setattr(topic_review, "semantic_search_many", search)
    items = {"z": "small margin", "a": "accepted", "b": "low score"}
    suggestions, status = topic_review.propose(
        items, {"model": model, "threshold": 0}, tmp_path / "db"
    )
    assert suggestions["a"] == {
        "category": TOP.category,
        "tags": list(TOP.tags),
        "reason": "semantic",
        "high": True,
        "similarity": high_score,
        "margin": round(high_score - 0.4, 6),
        "model": model,
        "space": SPACE,
        "effect": "modifying",
        "effect_reason": "semantic",
        "effect_high": True,
        "effect_margin": -0.1,
    }
    for key in ("b", "z"):
        assert suggestions[key]["reason"] == "uncertain" and not suggestions[key]["high"]
        assert suggestions[key]["category"] == "" and suggestions[key]["tags"] == []
    assert status == {**_result(model=model), "evaluated": 3, "suggested": 1}


@pytest.mark.parametrize(
    ("model", "runner_up", "read", "modify", "effect", "high"),
    [
        ("minilm", 0.85, 0.2, 0.3, "modifying", False),
        ("minilm", 0.4, 0.3, 0.29, None, False),
        ("minilm", 0.4, 0.3, 0.2, "read-only", False),
        ("minilm", 0.4, 0.35, 0.05, "read-only", True),
        ("minilm", 0.4, 0.2, 0.22, "modifying", True),
        ("e5", 0.4, 0.3, 0.299, None, False),
        ("e5", 0.4, 0.3, 0.295, "read-only", False),
        ("e5", 0.4, 0.3, 0.29, "read-only", True),
    ],
)
def test_effect_margin_and_review_free_read_only_lead(
    monkeypatch, tmp_path, model, runner_up, read, modify, effect, high
):
    def search(queries, documents, config, cache):
        return [_ranking(0.9, runner_up, read, modify)], _result(model=model)

    monkeypatch.setattr(topic_review, "semantic_search_many", search)
    suggestions, _ = topic_review.propose(ITEMS, {"model": model}, tmp_path / "db")
    proposal = suggestions["internal-id"]
    assert proposal["effect"] == effect
    assert proposal["effect_reason"] == ("semantic" if effect else "uncertain")
    assert proposal["effect_margin"] == round(read - modify, 6)
    # A smart policy applies a proposal only when both parts are confident.
    assert (proposal["high"] and proposal["effect_high"]) == high


@pytest.mark.parametrize(
    ("model", "items", "fallback"),
    [
        ("off", ITEMS, None),
        ("minilm", {}, None),
        ("onnx", ITEMS, "uncalibrated_model"),
        ("ollama", ITEMS, "uncalibrated_model"),
        ("unknown", ITEMS, "uncalibrated_model"),
    ],
)
def test_does_not_contact_provider(monkeypatch, tmp_path, model, items, fallback):
    def unexpected(*args):
        pytest.fail("provider called")

    monkeypatch.setattr(topic_review, "semantic_search_many", unexpected)
    cache = tmp_path / "db"
    suggestions, status = topic_review.propose(items, {"model": model}, cache)
    assert suggestions == {}
    assert status == {
        **_result(model=model, fallback=fallback, space=None),
        "evaluated": 0,
        "suggested": 0,
    }
    assert not cache.exists()


def test_missing_local_model(tmp_path):
    cache = tmp_path / "db"
    config = {"model": "minilm", "model_dir": tmp_path / "missing"}
    assert topic_review.propose(ITEMS, config, cache) == (
        {},
        {**_result(space=None, fallback="model_missing"), "evaluated": 0, "suggested": 0},
    )
    assert not cache.exists()


def test_batch_deadline_query_bound_and_initial_cache_hits(monkeypatch, tmp_path):
    now = 100.0
    calls = []

    def search(queries, documents, config, cache):
        nonlocal now
        assert sum(map(len, queries)) <= 65_536
        calls.append((len(queries), config["timeout"]))
        now += 1.25
        return [_ranking() for _ in queries], _result(cache_hits=2 if len(calls) == 1 else 24)

    monkeypatch.setattr(topic_review, "semantic_search_many", search)
    monkeypatch.setattr(topic_review, "monotonic", lambda: now)
    items = {str(i): PRIVATE * 1000 for i in range(13)}
    suggestions, status = topic_review.propose(items, {"timeout": 5}, tmp_path / "db")
    assert calls == [(9, 5.0), (4, 3.75)]
    assert list(suggestions) == sorted(items)
    assert status == {**_result(cache_hits=2), "evaluated": 13, "suggested": 13}


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (([], _result(fallback="timeout")), "timeout"),
        (([_ranking()], _result(model="e5")), "model_changed"),
        (([_ranking()], _result(space="b" * 64)), "space_changed"),
        (([_ranking()], _result(space=PRIVATE)), "invalid_output"),
        (([], _result(fallback=PRIVATE)), "invalid_output"),
        (([], _result()), "invalid_output"),
        (([None], _result()), "invalid_output"),
        (([_ranking(float("nan"))], _result()), "invalid_output"),
        (([_ranking("invalid")], _result()), "invalid_output"),
        (([_ranking(0.5, 0.7)], _result()), "invalid_output"),
        (None, "invalid_output"),
        (RuntimeError(PRIVATE), "inference_error"),
        (TimeoutError(PRIVATE), "timeout"),
    ],
)
def test_failed_second_batch_discards_first(monkeypatch, tmp_path, answer, expected):
    def search(queries, documents, config, cache):
        if len(queries) == 9:
            return [_ranking() for _ in queries], _result(cache_hits=2)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(topic_review, "semantic_search_many", search)
    items = {str(i): PRIVATE for i in range(10)}
    output = topic_review.propose(items, {}, tmp_path / "db")
    assert output == (
        {},
        {**_result(space=None, fallback=expected), "evaluated": 0, "suggested": 0},
    )
    assert PRIVATE not in repr(output)


def test_late_success_is_discarded(monkeypatch, tmp_path):
    now = 100

    def search(queries, documents, config, cache):
        nonlocal now
        now += 6
        return [_ranking()], _result()

    monkeypatch.setattr(topic_review, "semantic_search_many", search)
    monkeypatch.setattr(topic_review, "monotonic", lambda: now)
    assert topic_review.propose(ITEMS, {"timeout": 5}, tmp_path / "db") == (
        {},
        {**_result(space=None, fallback="timeout"), "evaluated": 0, "suggested": 0},
    )


@pytest.mark.skipif(
    os.environ.get("SKILL_ROUTER_MODEL_TESTS") != "1",
    reason="set SKILL_ROUTER_MODEL_TESTS=1 with the official local model artifacts installed",
)
@pytest.mark.parametrize(("model", "correct"), [("minilm", 38), ("e5", 39)])
def test_real_models_reproduce_the_calibration_fit_and_cache_only_prototypes(
    tmp_path, model, correct
):
    fixture = Path(__file__).with_name("fixtures") / "classification.json"
    rows = json.loads(fixture.read_text(encoding="utf-8"))
    items = {row["name"]: f"{row['name']}: {row['description']}" for row in rows}
    cache = tmp_path / "vectors.sqlite"
    config = {"model": model, "timeout": 20}
    suggestions, status = topic_review.propose(items, config, cache)
    assert status["fallback"] is None, status
    assert status["evaluated"] == len(items) and status["cache_hits"] == 0
    # An empty expected label is correct when the model abstains.
    assert sum(suggestions[row["name"]]["category"] == row["expected"] for row in rows) == correct

    repeated, warm = topic_review.propose(items, config, cache)
    assert repeated == suggestions
    assert warm == {**status, "cache_hits": len(topic_review._DOCUMENTS)}
    with closing(sqlite3.connect(cache)) as db:
        recorded = set(db.execute("SELECT space, digest FROM vectors"))
    assert recorded == {
        (status["space"], hashlib.sha256(text.encode()).hexdigest())
        for text in topic_review._DOCUMENTS.values()
    }
    raw_cache = cache.read_bytes()
    assert all(text.encode() not in raw_cache for text in items.values())
