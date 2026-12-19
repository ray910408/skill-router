import json

import pytest

from skill_router.service import Router
from skill_router.store import Conflict

from .test_service import custom, set_values, skill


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


@pytest.mark.parametrize(
    ("task", "expected"),
    [
        ("壓測", ["benchmark"]),
        ("這版更新後有沒有跑得比較慢", ["benchmark"]),
        ("只看網站，列問題就好，先別修", ["qa-only"]),
        ("檢查網站，只回報問題，跑壓測並輸出 PDF", ["qa-only", "benchmark", "pdf"]),
        ("修好網站，test the site and fix the issues", ["qa"]),
        ("$qa-only and benchmark, no PDF", ["qa-only", "benchmark"]),
        ("Press $benchmark then $pdf", ["benchmark", "pdf"]),
        ("幫我解釋「壓測」這個詞，不用執行", []),
        ("What is PDF?", []),
        ("不用 PDF，改用壓測", ["benchmark"]),
        ("draft handwritten messages", ["letter"]),
        ("special", []),
        ("tool-required", []),
        ("never", []),
        ("謝謝", []),
    ],
)
def test_tasks(r, task, expected):
    result = r.route(task)
    assert [s["name"] for s in result["steps"]] == expected
    assert not result["requests"] and result["plan_id"]
    assert "content" not in json.dumps(result)
    assert result["kind"] == (
        "none" if not expected else "direct" if len(expected) == 1 else "staged"
    )


def test_manual_only_and_unavailable_are_distinct(r):
    item = r.search("special")["items"][0]
    plan = r.route("special", explicit=item["id"])
    assert plan["steps"][0]["strategy"] == "explicit"
    with pytest.raises(Conflict):
        r.read_skill(item["id"], item["fingerprint"], plan_id=plan["plan_id"])
    with pytest.raises(ValueError):
        r.route("benchmark", explicit=r.search("never")["items"][0]["id"])


def test_quality_native_and_order_with_scope(tmp_path, monkeypatch):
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
        return r.route("pdf")["steps"][0]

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
    plan = r.preview([{"action": "config", "name": "pdf", "values": {"pin": native["id"]}}])
    r.apply(plan["operation"])
    assert pick()["source"] == "codex"
    assert r.route("pdf", explicit=other["id"])["steps"][0]["source"] == "custom:demo"
    assert pick()["source"] == "codex"
    skill(home / ".codex" / "skills", "pdf", "Create PDF files", "enabled: false\n")
    r.scan()
    with pytest.raises(ValueError, match="configured version"):
        pick()


def test_read_and_change_plan(r):
    plan = r.route("benchmark then PDF")
    key = plan["plan_id"]
    first, second = plan["steps"]
    assert r.route(plan_id=key)["reused"]
    assert r.read_skill(first["id"], first["fingerprint"], plan_id=key)["content"]
    other = Router(r.database, r.project, "claude")
    with pytest.raises(Conflict):
        other.route(plan_id=key)
    new = r.route("不用 PDF，追加 $letter", previous=key)
    assert new["removed"] == [second["id"]]
    assert [s["name"] for s in new["steps"]] == ["benchmark", "letter"]
    with pytest.raises(Conflict):
        r.route(plan_id=key)
    with pytest.raises(Conflict):
        r.read_skill(second["id"], second["fingerprint"], plan_id=new["plan_id"])
    set_values(r, privacy="full")
    with pytest.raises(Conflict):
        r.route(plan_id=new["plan_id"])


def test_revision_and_query_not_persisted(r):
    phrase = "PRIVATE_TASK_9835"
    plan = r.route(phrase + " $pdf")
    assert phrase.encode() not in r.database.read_bytes()
    assert r.route(phrase + " $pdf")["plan_id"] != plan["plan_id"]
    assert r.route(phrase, simulate=True)["plan_id"] is None
    skill(r.project / "source", "pdf", "Create other PDFs")
    r.scan(only_custom=True)
    with pytest.raises(Conflict):
        r.route(plan_id=plan["plan_id"])


def test_fallback_and_custom_cutoff(r, monkeypatch):
    result = r.route("壓測", model="onnx")
    assert result["fallback"] == "invalid_config" and result["steps"][0]["name"] == "benchmark"

    def rank(query, docs, config, cache):
        key = next(k for k, d in docs.items() if d.startswith("letter "))
        return [(key, 0.8)], {"model": "onnx", "space": "demo", "fallback": None}

    monkeypatch.setattr("skill_router.routing.semantic_search", rank)
    assert r.route("陌生詞彙", model="onnx")["steps"] == []
    set_values(r, thresholds={"onnx": 0.75})
    assert r.route("陌生詞彙", model="onnx")["steps"][0]["name"] == "letter"
