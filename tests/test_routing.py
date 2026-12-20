import json

import pytest

from skill_router.classify import normalize
from skill_router.intent import signals, unresolved_steps
from skill_router.service import Router
from skill_router.store import Conflict

from .test_service import custom, set_values, skill


@pytest.mark.parametrize(
    ("phrase", "wanted"),
    [
        ("Check this patch for mistakes, then add pytest coverage", ["code-review", "unit-tests"]),
        ("先定義 HTTP 介面，接著排成 Word 手冊", ["api-design", "documents"]),
        ("Draw a Mermaid sequence diagram", ["mermaid-diagrams"]),
        ("畫一張流程圖", ["mermaid-diagrams"]),
        ("交一張照片，請移除角落的日期", ["imagegen"]),
        ("請審查 billing.diff，然後替函式補回歸測試", ["code-review", "unit-tests"]),
        ("Look through rounding.patch and add isolated tests", ["code-review", "unit-tests"]),
        ("比對堆疊來定位問題，然後整理成 Word 維護手冊", ["diagnosing-bugs", "documents"]),
        (
            "Review the HTTP contract, then write reversible SQL",
            ["api-design", "database-migrations"],
        ),
        ("先寫 MySQL 正向及還原腳本，再比較新版的請求延遲", ["database-migrations", "benchmark"]),
        ("測量併發下的每秒能處理筆數，再寫版本公告", ["benchmark", "release-notes"]),
        ("做一張原創橫幅，再打出逐字稿", ["imagegen", "audio-transcription"]),
        (
            "Prepare a verbatim transcript, then draft the minutes",
            ["audio-transcription", "meeting-minutes"],
        ),
        ("逐字打出來，整理決議和負責人", ["audio-transcription", "meeting-minutes"]),
        ("打開舊的逐字稿，請列出確定的事項和接手人", ["meeting-minutes"]),
        ("Take session.flac and produce a verbatim transcript", ["audio-transcription"]),
        ("帶著信件進錄音室", []),
        ("請把 podcast.mp3 移到備份目錄", []),
        ("Rename this file to proposed.patch", []),
        ("請解釋 SQL 的基本概念", []),
        ("Check the spelling of the word return", []),
        ("我的火車延遲了十分鐘", []),
        ("Convert two hours into minutes and seconds", []),
        ("Count how many times this word appears", []),
        ("只把會議記錄裡的這句話改成口語", []),
    ],
)
def test_context_cues_require_a_matching_object(phrase, wanted):
    catalog = [
        {"name": name, "id": name, "aliases": []}
        for name in (
            "code-review",
            "unit-tests",
            "api-design",
            "documents",
            "meeting-minutes",
            "mermaid-diagrams",
            "imagegen",
            "benchmark",
            "audio-transcription",
            "release-notes",
            "database-migrations",
            "diagnosing-bugs",
        )
    ]
    matches, _, _ = signals(normalize(phrase), catalog)
    assert sorted(matches, key=matches.get) == wanted


def test_overlong_sequences_use_direct_evidence_only():
    assert unresolved_steps(" then ".join(["action"] * 9), []) == []
    assert len(unresolved_steps(" then ".join(["action"] * 8), [])) == 8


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
        ("Open the shop in a browser and list problems", ["qa-only"]),
        ("Check the site. Leave the code untouched even if a fix seems easy.", ["qa-only"]),
        ("Inspect the website without edits and export a PDF", ["qa-only", "pdf"]),
        ("Test the site but don't fix anything", ["qa-only"]),
        ("Test the site and tell me how to fix any bugs", ["qa-only"]),
        ("瀏覽器操作購物車，改好並重測", ["qa"]),
        ("檢查網站修正前後的畫面", ["qa-only"]),
        ("測試站有故障紀錄。先跑壓測，接著修程式並在瀏覽器操作結帳", ["benchmark", "qa"]),
        ("檢查網頁，先別動，只給修復建議", ["qa-only"]),
        ("瀏覽器操作註冊流程，發現錯誤請順手修掉", ["qa"]),
        ("Check the site and patch broken controls", ["qa"]),
        ("$qa", ["qa"]),
        ("請用$qa檢查網站", ["qa"]),
        ("$qa check the website", ["qa"]),
        ("$qa-only check the website and suggest fixes", ["qa-only"]),
        ("Check the site then fix the PDF annotations", ["qa-only", "pdf"]),
        ("Inspect the site in a browser and recommend a repair", ["qa-only"]),
        ("Do not run a benchmark. Export a PDF instead.", ["pdf"]),
        ("取消 $qa，改用 $qa-only", ["qa-only"]),
        ("先檢查網站，然後修正 PDF 的頁碼", ["qa-only", "pdf"]),
        ("Check the website and suggest how to repair the form", ["qa-only"]),
        ("Check the website, please don't make any repairs.", ["qa-only"]),
        ("Use $qa but make no changes", []),
        ("只想知道 PDF 和壓測報告的差別", []),
        ("Do not call $benchmark. Make the name uppercase.", []),
        ("I have a question. Explain what a benchmark is.", []),
        ("What is PDF? Then run a benchmark.", ["benchmark"]),
        ("不要跑壓測，改成 PDF", ["pdf"]),
        ("先別做 PDF。接著測試網站，列出問題", ["qa-only"]),
        ("PDF 也不用做了，直接回短訊息", []),
        ("這份 PDF 我會自己做。只跑一次壓測。", ["benchmark"]),
        ("請在表單裡送一筆測試，PDF 的事已取消", []),
        ("Skip the training and the benchmark for now", []),
        ("Skip the letter and create a PDF instead", ["pdf"]),
        ("The benchmark was cancelled. Just confirm.", []),
        ("The letter and the PDF have been canceled.", []),
        ("Record a benchmark. The PDF is no longer needed.", ["benchmark"]),
        ("$qa-only and benchmark, no PDF", ["qa-only", "benchmark"]),
        ("Press $benchmark then $pdf", ["benchmark", "pdf"]),
        ("幫我解釋「壓測」這個詞，不用執行", []),
        ("What is PDF?", []),
        ("不用 PDF，改用壓測", ["benchmark"]),
        ("draft handwritten messages", ["letter"]),
        ("Draft handwritten messages, then export a PDF", ["letter", "pdf"]),
        (
            "Benchmark then draft handwritten messages, finally export a PDF",
            ["benchmark", "letter", "pdf"],
        ),
        ("Run a benchmark, then skip the handwritten messages", ["benchmark"]),
        ("Skip the benchmark, then draft handwritten messages", ["letter"]),
        ("Write a PDF, then add more pages to that PDF", ["pdf"]),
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


def test_repair_requires_intent_before_semantic_or_jev_ranking(r, monkeypatch):
    qa = r.search("qa")["items"][0]["id"]
    assert r.route("Open the shop", explicit=qa)["steps"][0]["name"] == "qa"
    with pytest.raises(ValueError, match="unavailable"):
        r.route("Check the site in read-only mode", explicit=qa)

    def rank(query, docs, config, cache):
        assert qa not in docs
        return [], {"model": "minilm", "space": None, "fallback": None}

    def remote(router, query, config, items, result, pool):
        assert qa not in {s["id"] for s in pool}
        result["requests"] = 1

    monkeypatch.setattr("skill_router.routing.semantic_search", rank)
    monkeypatch.setattr("skill_router.external.review", remote)
    r.allow_external = True
    assert r.route("Check the website", mode="jev")["requests"] == 1
    assert r.route("Any problems with this cart?", mode="jev")["requests"] == 1


def test_unrelated_addition_retains_repair_but_revocation_removes_it(r):
    initial = r.route("test the site and fix issues")
    amended = r.route("also prepare a PDF", previous=initial["plan_id"])
    assert [s["name"] for s in amended["steps"]] == ["qa", "pdf"]
    revoked = r.route("No changes, report only", previous=amended["plan_id"])
    assert revoked["removed"] == [initial["steps"][0]["id"]]


def test_cancel_by_suffix_removes_an_earlier_mention_and_suppresses_remote(r, monkeypatch):
    old = r.route("benchmark and PDF")
    r.allow_external = True

    def inspect(router, query, config, items, result, pool):
        assert not any(step["name"] == "pdf" for step in pool)

    monkeypatch.setattr("skill_router.external.review", inspect)
    plan = r.route("那份 PDF 的內容不用動，PDF 我自己來", previous=old["plan_id"], mode="jev")
    assert [step["name"] for step in plan["steps"]] == ["benchmark"]
    assert plan["removed"] == [old["steps"][1]["id"]]


@pytest.mark.parametrize("query", ["全部取消", "請取消剩下的步驟。", "Cancel all remaining steps!"])
def test_cancel_all_stops_reads_without_another_model_call(r, query, monkeypatch):
    previous = r.route("test the website and fix it, then export a PDF")
    r.allow_external = True
    monkeypatch.setattr(
        "skill_router.external.review", lambda *args: pytest.fail("unexpected call")
    )
    new = r.route(query, previous=previous["plan_id"], mode="jev")
    assert new["kind"] == "none" and not new["requests"]
    assert new["removed"] == [s["id"] for s in previous["steps"]]
    with pytest.raises(Conflict):
        r.route(plan_id=previous["plan_id"])


def test_missing_actions_are_ranked_together_without_repeating_steps(r, monkeypatch):
    calls = []

    def batch(queries, docs, config, cache):
        calls.append(queries)
        lookup = {doc.split()[0]: key for key, doc in docs.items()}
        assert "qa" not in lookup and "never" not in lookup
        return [
            [(lookup["pdf"], 0.99)],
            [(lookup["letter"], 0.52), (lookup["pdf"], 0.2)],
            [(lookup["letter"], 0.75)],
        ], {"model": "minilm", "fallback": None, "cache_hits": 4}

    monkeypatch.setattr("skill_router.routing.semantic_search_many", batch)
    query = "Send a personal note, then create a PDF. Next, send it again."
    result = r.route(query, model="minilm")
    assert calls == [[query, "send a personal note", "send it again"]]
    assert [s["name"] for s in result["steps"]] == ["letter", "pdf"]
    assert result["steps"][0]["reason"] == "semantic"
    assert result["semantic"]["cache_hits"] == 4


def test_step_timeout_preserves_lexical_results(r, monkeypatch):
    def timeout(queries, docs, config, cache):
        return [], {"model": "minilm", "fallback": "timeout", "cache_hits": 0}

    monkeypatch.setattr("skill_router.routing.semantic_search_many", timeout)
    result = r.route("Benchmark, then draft handwritten messages", model="minilm")
    assert result["fallback"] == "timeout"
    assert [s["name"] for s in result["steps"]] == ["benchmark", "letter"]


def test_ambiguous_step_and_non_actions_do_not_force_selection(r, monkeypatch):
    def batch(queries, docs, config, cache):
        assert queries[1:] == ["write something"]
        keys = list(docs)
        return [[], [(keys[0], 0.52), (keys[1], 0.51)]], {"model": "minilm", "fallback": None}

    monkeypatch.setattr("skill_router.routing.semantic_search_many", batch)
    result = r.route("Make a PDF, then write something, finally skip the benchmark", model="minilm")
    assert [s["name"] for s in result["steps"]] == ["pdf"]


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
