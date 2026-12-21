import threading

import pytest

from skill_router.recall import LEXICAL_CAP, SHORTLIST, combine, fit, rank, shortlist, views
from skill_router.service import Router
from skill_router.store import Conflict

from .test_service import custom, set_values, skill

_SETTINGS = {
    "values": {"pin": "", "strategy": "native", "order": []},
    "origins": {"strategy": "default", "pin": "default"},
}


def item(key, name, source="custom:a", unavailable=(), native=False):
    return {
        "id": key,
        "name": name,
        "source": source,
        "fingerprint": "f" + key,
        "description": name + " description",
        "unavailable": list(unavailable),
        "native": native,
        "agent": "codex",
        "effect": None,
    }


def test_rank_orders_by_confidence_and_caps_lexical_evidence():
    items = [item("a", "alpha"), item("b", "beta"), item("c", "gamma", unavailable=["disabled"])]
    overrides = {"alpha": _SETTINGS, "beta": _SETTINGS, "gamma": _SETTINGS}
    lexical = {"a": 5.0, "b": 1.0, "c": 9.0}
    result = rank(items, lexical, [], overrides, {}, "codex", "off")
    assert [i["id"] for i in result["items"]] == ["a", "b"]
    assert all(i["confidence"] <= LEXICAL_CAP for i in result["items"])
    assert result["excluded"] == [
        {"id": "c", "source": "custom:a", "name": "gamma", "reasons": ["disabled"]}
    ]
    vectors = [("b", 0.9), ("a", 0.2)]
    semantic = rank(items, lexical, vectors, overrides, {}, "codex", "minilm")
    assert semantic["items"][0]["id"] == "b" and semantic["items"][0]["confidence"] > 0.9
    # A model without calibration may reorder, but its cosine cannot raise confidence.
    custom_model = rank(items, {}, vectors, overrides, {}, "codex", "onnx")
    assert [i["id"] for i in custom_model["items"]] == ["b", "a"]
    assert all(i["confidence"] == 0 for i in custom_model["items"])
    calibrated = {"onnx": {"bias": -5, "semantic": 10}}
    allowed = rank(items, {}, vectors, overrides, {}, "codex", "onnx", calibration=calibrated)
    assert [i["id"] for i in allowed["items"]] == ["b", "a"]
    assert shortlist(allowed["items"], "assist") == ["b"]


def test_shortlist_depends_on_role_and_calibration():
    items = [{"id": k, "confidence": c} for k, c in [("a", 0.95), ("b", 0.5), ("c", 0.31)]]
    assert shortlist(items, "assist") == ["a"]
    assert shortlist(items, "replace") == ["a", "b", "c"]
    assert shortlist(items, "assist", {"shortlist": {"assist": 0.4}}) == ["a", "b"]
    many = [{"id": str(n), "confidence": 0.99} for n in range(20)]
    assert len(shortlist(many, "assist")) == SHORTLIST["assist"][1]
    assert len(shortlist(many, "replace")) == SHORTLIST["replace"][1]


def test_fit_separates_relevant_examples():
    rows = [({"semantic": s, "lexical": 0.0}, int(s > 0.5)) for s in (0.1, 0.2, 0.3, 0.6, 0.7, 0.8)]
    rows += [({"semantic": 0.45, "lexical": 0.0}, 1), ({"semantic": 0.55, "lexical": 0.0}, 0)]
    params = fit(rows)
    assert params["semantic"] > 0
    with pytest.raises(ValueError):
        fit([({"semantic": 0.1, "lexical": 0.0}, 0)])


def test_views_embed_examples_aliases_and_at_most_two_body_chunks():
    alpha = {**item("a", "alpha"), "aliases": ["壓測"]}
    beta = {**item("b", "beta"), "aliases": []}
    docs = views(
        [alpha, beta],
        {"alpha": ["load test the API", "壓測"]},
        {"a": "x" * 1200, "b": "short body"},
    )
    many = views([{**beta, "aliases": [f"phrase {n}" for n in range(30)]}], {}, {})
    assert len(many) == 11 and many["b:e9"] == "phrase 9"
    assert docs == {
        "a": "alpha alpha description",
        "a:e0": "load test the API",
        "a:e1": "壓測",
        "a:b0": "x" * 500,
        "a:b1": "x" * 500,
        "b": "beta beta description",
        "b:b0": "short body",
    }


def test_combine_averages_extra_views_so_one_close_example_cannot_dominate():
    ranking = [
        ("a:e0", 0.9),
        ("b", 0.8),
        ("c", 0.6),
        ("a:e1", 0.5),
        ("a:b0", 0.5),
        ("a", 0.4),
        ("b:b0", 0.2),
    ]
    result = combine(ranking, body_weight=0.1, example_weight=0.5)
    assert [key for key, _ in result] == ["b", "c", "a"]
    assert [score for _, score in result] == pytest.approx([0.74, 0.6, 0.545])
    assert combine([]) == []


def test_versions_with_examples_use_their_own_parameters():
    items = [item("a", "alpha"), item("b", "beta")]
    overrides = {"alpha": _SETTINGS, "beta": _SETTINGS}
    table = {"minilm": {"bias": 0.0}, "minilm+examples": {"bias": 5.0}, "lexical": {"bias": 0.0}}
    args = (items, {}, [("a", 0.5), ("b", 0.5)], overrides, {}, "codex", "minilm")
    result = rank(*args, calibration=table, examples={"a"})
    assert {i["id"]: i["confidence"] for i in result["items"]} == {"a": 0.9933, "b": 0.5}
    # A per-catalog calibration without the examples entry applies to every Version.
    result = rank(*args, calibration={"minilm": {"bias": 0.0}}, examples={"a"})
    assert {i["confidence"] for i in result["items"]} == {0.5}


def test_relevant_namesake_beats_strategy_preference():
    native = item("n", "review", source="codex", native=True)
    other = item("o", "review", source="custom:a")
    overrides = {"review": _SETTINGS}
    # Native wins when both are equally relevant.
    both = rank([native, other], {}, [("n", 0.7), ("o", 0.7)], overrides, {}, "codex", "minilm")
    assert [i["id"] for i in both["items"]] == ["n"]
    only = rank([native, other], {}, [("o", 0.8), ("n", 0.1)], overrides, {}, "codex", "minilm")
    assert [i["id"] for i in only["items"]] == ["o"]


@pytest.fixture
def r(tmp_path):
    root = tmp_path / "source"
    for name, description in [
        ("benchmark", "Measure performance"),
        ("pdf", "Create PDF files"),
        ("qa-only", "Check a website and report problems"),
        ("qa", "Repair websites"),
        ("letter", "Draft handwritten messages"),
    ]:
        skill(root, name, description)
    skill(root, "special", "Manual use", "disable-model-invocation: true\n")
    skill(root, "never", "Deactivated", "enabled: false\n")
    skill(root, "tool-required", "Extra", "requires: [other]\n")
    router = Router(tmp_path / "db.sqlite3", tmp_path)
    set_values(router, sources=[custom(root)], model="off")
    router.scan(only_custom=True)
    return router


def names(result, key="items"):
    by_id = {i["id"]: i["name"] for i in result["items"]}
    if key == "items":
        return [i["name"] for i in result["items"]]
    return [by_id[k] for k in result[key]]


def test_recall_ranks_without_choosing_or_storing(r):
    phrase = "PRIVATE_TASK_9835 measure performance"
    result = r.recall(phrase, role="replace")
    assert names(result)[0] == "benchmark" and names(result, "shortlist") == ["benchmark"]
    assert "steps" not in result and "plan_id" not in result
    assert r.recall(phrase)["shortlist"] == []
    assert phrase.encode() not in r.database.read_bytes()
    excluded = {e["name"]: e["reasons"] for e in result["excluded"]}
    assert excluded == {
        "special": ["not_automatic"],
        "never": ["disabled", "not_automatic"],
        "tool-required": ["missing_tools"],
    }
    with pytest.raises(ValueError):
        r.recall("pdf", role="other")
    with pytest.raises(ValueError):
        r.recall("   ")


def test_explicit_manual_skill_and_unavailable(r):
    special = r.search("special")["items"][0]
    result = r.recall("special", explicit=special["id"])
    assert result["items"][0]["strategy"] == "explicit" and result["shortlist"] == [special["id"]]
    with pytest.raises(ValueError):
        r.recall("benchmark", explicit=r.search("never")["items"][0]["id"])


def test_vector_search_runs_beside_lexical_query(r, monkeypatch):
    threads = []

    def search(query, docs, config, cache):
        threads.append(threading.get_ident())
        key = next(k for k, d in docs.items() if d.startswith("letter "))
        return [(key, 0.9)], {"model": "minilm", "space": "x", "fallback": None, "cache_hits": 0}

    monkeypatch.setattr("skill_router.embeddings.semantic_search", search)
    result = r.recall("陌生詞彙", model="minilm")
    assert threads and threads[0] != threading.get_ident()
    assert names(result, "shortlist") == ["letter"]


def test_example_requests_and_body_reach_recall_as_vectors(r, monkeypatch):
    seen = {}

    def search(query, docs, config, cache):
        seen.update(docs)
        target = next(k for k, d in docs.items() if d == "壓力測試一下這個服務").partition(":")[0]
        score = {target: 0.5, target + ":e0": 0.95, target + ":b0": 0.4}
        status = {"model": "minilm", "space": "x", "fallback": None, "cache_hits": 0}
        return sorted(((k, score.get(k, 0.1)) for k in docs), key=lambda x: -x[1]), status

    monkeypatch.setattr("skill_router.embeddings.semantic_search", search)
    set_values(r, examples={"benchmark": ["壓力測試一下這個服務"]}, aliases={"pdf": ["報表檔"]})
    result = r.recall("幫我做一次壓測", model="minilm")
    assert names(result)[0] == "benchmark" and names(result, "shortlist") == ["benchmark"]
    benchmark, pdf = (r.search(n)["items"][0]["id"] for n in ("benchmark", "pdf"))
    assert seen[benchmark + ":b0"] == "Test content." and seen[pdf + ":e0"] == "報表檔"
    assert not any(key.startswith(r.search("special")["items"][0]["id"]) for key in seen)


def test_fallback_keeps_lexical_ranking(r):
    result = r.recall("Measure performance", model="onnx")
    assert result["fallback"] == "invalid_config" and names(result)[0] == "benchmark"


def test_versions_follow_strategy_quality_and_pin(tmp_path, monkeypatch):
    home = tmp_path / "home"
    root = tmp_path / "custom"
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    skill(home / ".codex" / "skills", "pdf", "Create PDF files")
    skill(root, "pdf", "Create PDF files", body="Second")
    r = Router(tmp_path / "data.sqlite", tmp_path)
    set_values(r, sources=[custom(root)], model="off")
    r.scan()

    def pick():
        return r.recall("Create PDF files")["items"][0]

    assert pick()["source"] == "codex"
    set_values(r, strategy="order", order=["custom:demo"])
    other = pick()
    assert other["source"] == "custom:demo"
    set_values(r, strategy="quality")
    native = pick()
    assert native["source"] == "codex"
    for _ in range(3):
        r.feedback(native["id"], native["fingerprint"], False)
        r.feedback(other["id"], other["fingerprint"], True)
    assert pick()["source"] == "custom:demo"
    op = r.preview([{"action": "edit", "id": other["id"], "category": "Reviewed/Archive"}])
    r.apply(op["operation"])
    assert pick()["source"] == "custom:demo"
    op = r.preview([{"action": "config", "name": "pdf", "values": {"pin": native["id"]}}])
    r.apply(op["operation"])
    assert pick()["source"] == "codex"
    assert r.recall("pdf", explicit=other["id"])["items"][0]["source"] == "custom:demo"
    skill(home / ".codex" / "skills", "pdf", "Create PDF files", "enabled: false\n")
    r.scan()
    result = r.recall("Create PDF files")
    assert "pdf" not in names(result)
    assert {"pinned_version_unavailable"} <= {x for e in result["excluded"] for x in e["reasons"]}


def test_plan_registration_and_structured_revisions(r):
    rows = {i["name"]: i for i in r.search(limit=50)["items"]}
    step = {k: rows["benchmark"][k] for k in ("id", "fingerprint")}
    pdf = {k: rows["pdf"][k] for k in ("id", "fingerprint")}
    letter = {k: rows["letter"][k] for k in ("id", "fingerprint")}
    plan = r.plan([step, pdf])
    key = plan["plan_id"]
    assert [s["name"] for s in plan["steps"]] == ["benchmark", "pdf"]
    assert r.plan(previous=key)["reused"]
    assert r.read_skill(step["id"], step["fingerprint"], plan_id=key)["content"]
    with pytest.raises(Conflict):
        Router(r.database, r.project, "claude").plan(previous=key)
    revised = r.plan(previous=key, remove=[pdf["id"]], add=[letter])
    assert revised["removed"] == [pdf["id"]]
    assert [s["name"] for s in revised["steps"]] == ["benchmark", "letter"]
    with pytest.raises(Conflict):
        r.plan(previous=key)
    with pytest.raises(Conflict):
        r.read_skill(pdf["id"], pdf["fingerprint"], plan_id=revised["plan_id"])
    with pytest.raises(ValueError):
        r.plan(previous=revised["plan_id"], remove=["unknown"])
    cancelled = r.plan(previous=revised["plan_id"], cancel=True)
    assert cancelled["plan_id"] is None and cancelled["removed"] == [step["id"], letter["id"]]
    with pytest.raises(Conflict):
        r.plan(previous=revised["plan_id"])


def test_plan_rejects_unavailable_duplicate_or_changed_steps(r):
    rows = {i["name"]: i for i in r.search(limit=50)["items"]}
    step = {k: rows["benchmark"][k] for k in ("id", "fingerprint")}
    with pytest.raises(ValueError):
        r.plan([step, step])
    with pytest.raises(ValueError):
        r.plan([])
    with pytest.raises(Conflict):
        r.plan([{"id": rows["never"]["id"], "fingerprint": rows["never"]["fingerprint"]}])
    with pytest.raises(Conflict):
        r.plan([{"id": step["id"], "fingerprint": "0" * 64}])
    plan = r.plan([step])
    skill(r.project / "source", "benchmark", "Measure other things")
    r.scan(only_custom=True)
    with pytest.raises(Conflict):
        r.plan(previous=plan["plan_id"])
