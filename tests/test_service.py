import json

import pytest

from skill_router.cli import main
from skill_router.service import Router
from skill_router.store import Conflict


def skill(root, name, description, extra="", body="Test content."):
    path = root / name / "SKILL.md"
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(
        f"---\nname: {name}\ndescription: {description}\n{extra}---\n{body}", encoding="utf-8"
    )
    return path


def set_values(router, **values):
    op = router.preview([{"action": "config", "values": values}])
    router.apply(op["operation"])


def custom(root, key="custom:demo"):
    return {"key": key, "root": str(root), "compatible": ["codex", "claude"]}


@pytest.fixture
def router(tmp_path):
    root = tmp_path / "技能 目錄"
    skill(root, "benchmark", "Measure performance")
    skill(root, "other", "Test odd phrases", "requires: [calc]\n")
    skill(root, "report", "Manual reports", "disable-model-invocation: true\n")
    r = Router(tmp_path / "catalog.sqlite3", tmp_path)
    set_values(r, sources=[custom(root)])
    assert r.scan(only_custom=True)["count"] == 3
    return r


def test_bilingual_search_and_limits(router):
    assert router.search("壓測")["items"][0]["name"] == "benchmark"
    assert router.search("Measure")["items"][0]["name"] == "benchmark"
    assert router.search(category="Development/Testing")["total"] == 1
    assert router.search(limit=1, offset=1)["items"][0]["name"] == "other"
    assert router.search('" AND )--')["total"] == 0
    assert router.search(pending=True)["total"] == 2
    assert router.search("other")["items"][0]["unavailable"] == ["missing_tools"]
    set_values(router, aliases={"other": ["對照表"]})
    assert router.search("對照表")["total"] == 1


@pytest.fixture
def semantic_scan(router, monkeypatch):
    calls = []
    answer = {
        "category": "Documents/Minutes",
        "tags": ["meeting", "writing"],
        "aliases": ["meeting notes", "會議紀錄"],
        "reason": "semantic",
        "high": False,
        "model": "minilm",
        "space": "a" * 64,
        "similarity": 0.72,
        "margin": 0.16,
    }
    state = {"fallback": None}

    def propose(items, config, cache):
        calls.append(items)
        assert set(config) == {"model", "model_dir", "timeout"}
        assert cache == router.database.with_suffix(".vectors.sqlite")
        suggestions = {
            key: dict(answer) for key, value in items.items() if value.startswith("report: ")
        }
        if state["fallback"]:
            return {}, {"model": config["model"], "evaluated": 0, "suggested": 0, **state}
        return suggestions, {
            "model": config["model"],
            "evaluated": len(items),
            "suggested": len(suggestions),
            **state,
        }

    monkeypatch.setattr("skill_router.topic_review.propose", propose)
    return calls, answer, state


@pytest.mark.parametrize("policy", ["smart", "auto", "manual"])
def test_scan_classifies_only_unknown_metadata_and_respects_policy(router, semantic_scan, policy):
    calls, answer, _ = semantic_scan
    assert "classification" not in router.scan(only_custom=True)
    assert not calls
    set_values(router, classification="semantic", policies={"custom:demo": policy}, mode="jev")
    result = router.scan(only_custom=True, reevaluate=True)
    assert result["classification"]["suggested"] == 1
    assert len(calls) == 1
    assert sorted(calls[0].values()) == ["other: Test odd phrases", "report: Manual reports"]
    item = router.search("report")["items"][0]
    assert item["proposal"] == answer
    assert item["pending"] == (policy != "auto")
    assert item["category"] == (answer["category"] if policy == "auto" else "")
    assert ("會議紀錄" in item["aliases"]) == (policy == "auto")
    assert item["unavailable"] == ["not_automatic"]
    assert router.scan(only_custom=True)["changed"] == 0
    assert router.search("benchmark")["items"][0]["proposal"]["reason"] == "name"


def test_accepted_category_survives_model_switch_failure_and_conflicting_update(
    router, semantic_scan
):
    _, answer, state = semantic_scan
    set_values(router, classification="semantic")
    router.scan(only_custom=True)
    item = router.search("report")["items"][0]
    router.apply(router.preview([{"action": "accept", "id": item["id"]}])["operation"])
    assert router.search("會議紀錄")["total"] == 1
    state["fallback"] = "timeout"
    result = router.scan(only_custom=True)
    assert result["classification"]["fallback"] == "timeout" and result["changed"] == 0
    assert not router.search("report")["items"][0]["pending"]
    set_values(router, policies={"custom:demo": "auto"}, model="e5")
    state["fallback"] = None
    answer.update(category="Documents/Text", model="e5", space="b" * 64)
    router.scan(only_custom=True, rebuild=True, reevaluate=True)
    updated = router.search("report")["items"][0]
    assert updated["category"] == "Documents/Minutes" and updated["pending"]
    assert updated["proposal"]["model"] == "e5"
    assert updated["proposal"]["category"] == "Documents/Text"


def test_skipped_semantic_proposal_and_revised_content(router, semantic_scan):
    set_values(router, classification="semantic")
    router.scan(only_custom=True)
    item = router.search("report")["items"][0]
    router.apply(router.preview([{"action": "skip", "id": item["id"]}])["operation"])
    router.scan(only_custom=True, rebuild=True, reevaluate=True)
    assert not router.search("report")["items"][0]["pending"]
    skill(router.project / "技能 目錄", "report", "New purpose")
    router.scan(only_custom=True)
    assert router.search("report")["items"][0]["pending"]


def test_auto_keeps_active_label_when_updated_content_has_no_match(router, semantic_scan):
    _, _, state = semantic_scan
    set_values(router, classification="semantic", policies={"custom:demo": "auto"})
    router.scan(only_custom=True, reevaluate=True)
    state["fallback"] = "model_missing"
    skill(router.project / "技能 目錄", "report", "Revised purpose")
    router.scan(only_custom=True)
    item = router.search("report")["items"][0]
    assert item["category"] == "Documents/Minutes" and item["pending"]
    assert item["proposal"]["reason"] == "no_rule"


@pytest.mark.parametrize("change", ["file", "settings"])
def test_semantic_scan_never_publishes_over_newer_changes(router, monkeypatch, change):
    set_values(router, classification="semantic")
    before = router.search()

    def concurrent_change(items, config, cache):
        if change == "file":
            skill(router.project / "技能 目錄", "benchmark", "Changed while ranking")
        else:
            set_values(router, classification="rules")
        return {}, {"evaluated": len(items), "fallback": None}

    monkeypatch.setattr("skill_router.topic_review.propose", concurrent_change)
    with pytest.raises(Conflict):
        router.scan(only_custom=True, rebuild=True)
    assert router.search()["revision"]["catalog"] == before["revision"]["catalog"]
    assert router.search()["items"] == before["items"]


def test_no_semantic_inference_when_model_is_disabled(router, monkeypatch):
    def unexpected(*args):
        pytest.fail("model should be disabled")

    monkeypatch.setattr("skill_router.topic_review.semantic_search_many", unexpected)
    set_values(router, classification="semantic", model="off")
    summary = router.scan(only_custom=True)["classification"]
    assert summary["model"] == "off" and summary["evaluated"] == 0
    assert not summary["fallback"] and not summary["suggested"]
    with pytest.raises(ValueError):
        set_values(router, classification="external")


def test_deferred_task_is_searchable_but_does_not_become_a_category(router, semantic_scan):
    calls, _, _ = semantic_scan
    skill(router.project / "技能 目錄", "report", "Keep a log. PDF reports are handled separately.")
    set_values(router, classification="semantic", policies={"custom:demo": "auto"})
    router.scan(only_custom=True, reevaluate=True)
    assert list(calls[0].values()) == ["other: Test odd phrases"]
    item = router.search("PDF")["items"][0]
    assert not item["category"] and item["proposal"]["reason"] == "excluded"


def test_context_and_policy_recheck(router):
    item = router.search("benchmark")["items"][0]
    args = item["id"], item["fingerprint"]
    assert "content" in router.read_skill(*args)
    other = router.for_context(router.projects()[0], "cursor")
    with pytest.raises(Conflict):
        other.read_skill(*args)
    with pytest.raises(ValueError):
        router.for_context("unknown", "cursor")
    path = router.project / "技能 目錄" / "benchmark" / "agents"
    path.mkdir()
    (path / "openai.yaml").write_text(
        "policy:\n  allow_implicit_invocation: false", encoding="utf-8"
    )
    with pytest.raises(Conflict):
        router.read_skill(*args)
    assert router.read_skill(*args, manual=True)["name"] == "benchmark"
    set_values(router, sources=[])
    with pytest.raises(Conflict):
        router.read_skill(*args, manual=True)


def test_clear_category_keeps_tags_and_survives_rescan(router, capsys):
    item = router.search("benchmark")["items"][0]
    args = ["--db", str(router.database), "--project", str(router.project)]
    assert main(["review", "edit", item["id"], "--clear-category", *args]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["changes"][0]["after"]["category"] == ""
    assert router.search("benchmark")["items"][0]["category"] == item["category"]
    router.apply(plan["operation"])
    router.scan(only_custom=True, rebuild=True, reevaluate=True)
    cleared = router.search("benchmark")["items"][0]
    assert cleared["category"] == "" and cleared["tags"] == item["tags"]
    assert router.search(category="Development/Testing")["total"] == 0
    undo = router.preview([], undo=plan["operation"])
    router.apply(undo["operation"])
    assert router.search("benchmark")["items"][0]["category"] == item["category"]


@pytest.mark.parametrize(
    "fields",
    [
        {"clear_category": 1},
        {"clear_category": False},
        {"clear_category": True, "category": "x"},
        {"category": ""},
    ],
)
def test_clear_category_requires_an_explicit_edit(router, fields):
    item = router.search("benchmark")["items"][0]
    with pytest.raises(ValueError):
        router.preview([{"action": "edit", "id": item["id"], **fields}])


def test_command_round_trip(tmp_path, capsys):
    root = tmp_path / "source"
    skill(root, "qa-only", "Website checks")
    base = ["--project", str(tmp_path), "--db", str(tmp_path / "db.sqlite3")]

    def run(*cmd):
        assert main([*cmd, *base]) == 0
        return json.loads(capsys.readouterr().out)

    config = tmp_path / "settings.json"
    config.write_text(
        json.dumps({"sources": [custom(root)], "policies": {"custom:demo": "manual"}}),
        encoding="utf-8",
    )
    op = run("config", "--set", "@" + str(config))
    assert not run("config")["values"]["sources"]
    run("review", "apply", op["operation"])
    run("scan", "--only-custom")
    (item,) = run("review", "list", "--source", "custom:demo", "--json")["items"]
    preview = run("review", "accept", item["id"])
    assert not preview["applied"]
    run("review", "apply", preview["operation"])
    assert run("search", "qa-only")["items"][0]["category"].endswith("QA")
    undo = run("review", "undo", preview["operation"])
    run("review", "apply", undo["operation"])
    assert run("review", "list")["total"] == 1
    assert (
        main(
            [
                "review",
                "apply",
                preview["operation"],
                "--project",
                str(root),
                "--db",
                str(tmp_path / "db.sqlite3"),
            ]
        )
        == 2
    )
    assert "error" in json.loads(capsys.readouterr().err)
