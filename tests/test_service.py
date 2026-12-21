import json
from pathlib import Path

import pytest

from skill_router.cli import main
from skill_router.service import Router
from skill_router.store import Conflict
from skill_router.topic_review import propose as model_propose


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


def proposal(category, tags, effect="read-only", high=True):
    return {
        "category": category,
        "tags": tags,
        "reason": "semantic",
        "high": high,
        "model": "minilm",
        "space": "a" * 64,
        "similarity": 0.8,
        "margin": 0.3,
        "effect": effect,
        "effect_reason": "semantic",
        "effect_high": True,
        "effect_margin": 0.3 if effect == "read-only" else -0.3,
    }


BENCHMARK = proposal("Development/Testing/Performance", ["performance", "measurement"])


def fake_propose(answers):
    """Stand in for the local model: suggest a proposal for names in answers only."""

    def propose(items, config, cache):
        found = {
            key: dict(answers[text.partition(":")[0]])
            for key, text in items.items()
            if text.partition(":")[0] in answers
        }
        summary = {"model": config["model"], "space": "a" * 64, "fallback": None}
        return found, {**summary, "evaluated": len(items), "suggested": len(found), "cache_hits": 0}

    return propose


@pytest.fixture
def router(tmp_path, monkeypatch):
    monkeypatch.setattr("skill_router.topic_review.propose", fake_propose({"benchmark": BENCHMARK}))
    root = tmp_path / "技能 目錄"
    skill(root, "benchmark", "Measure performance")
    skill(root, "other", "Test odd phrases", "requires: [calc]\n")
    skill(root, "report", "Manual reports", "disable-model-invocation: true\n")
    r = Router(tmp_path / "catalog.sqlite3", tmp_path)
    set_values(r, sources=[custom(root)])
    assert r.scan(only_custom=True)["count"] == 3
    return r


def test_resolve_custom_root_once_per_request_and_recheck_after_a_move(router, monkeypatch):
    root = Path(router.config()["values"]["sources"][0]["root"])
    resolve = Path.resolve
    calls = []
    destination = resolve(root)

    def tracked(path, *args, **kwargs):
        if path == root:
            calls.append(path)
            return destination
        return resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", tracked)
    assert router.recall("Measure performance", model="off")["items"]
    assert calls == [root]
    destination = root.parent / "moved"
    result = router.recall("Measure performance", model="off")
    assert calls == [root, root]
    assert not result["items"] and len(result["excluded"]) == 3
    assert all("disabled" in item["reasons"] for item in result["excluded"])


def test_body_excerpt_feeds_recall_but_never_leaves_the_catalog(router):
    from skill_router.store import connect, excerpts

    item = router.search("Measure")["items"][0]
    assert "excerpt" not in item
    with connect(router.database) as db:
        assert excerpts(db, router.project)[item["id"]] == "Test content."
    result = router.recall("Measure performance", model="off")
    assert result["items"] and all("excerpt" not in i for i in result["items"])


def test_search_filters_effect_and_user_aliases(router):
    benchmark = router.search("Measure")["items"][0]
    assert benchmark["name"] == "benchmark" and benchmark["effect"] == "read-only"
    assert router.search(category="Development/Testing")["total"] == 1
    assert router.search(limit=1, offset=1)["items"][0]["name"] == "other"
    assert router.search('" AND )--')["total"] == 0
    assert router.search(pending=True)["total"] == 2
    assert router.search("other")["items"][0]["unavailable"] == ["missing_tools"]
    assert router.search("other")["items"][0]["effect"] is None
    # The taxonomy no longer adds aliases. Only the user's aliases setting does.
    assert router.search("壓測")["total"] == 0
    set_values(router, aliases={"benchmark": ["壓測"], "other": ["對照表"]})
    assert router.search("壓測")["items"][0]["name"] == "benchmark"
    assert router.search("對照表")["total"] == 1


def test_shared_index_only_returns_lexical_matches_from_the_current_project(tmp_path):
    from skill_router.service import lexical
    from skill_router.store import connect

    projects = []
    for label in ("first", "second"):
        project = tmp_path / label
        root = project / "library"
        skill(root, label, "Inspect shared records")
        r = Router(tmp_path / "shared.db", project)
        set_values(r, sources=[custom(root)], classification="manual", model="off")
        r.scan(only_custom=True)
        projects.append(r)
    for router in projects:
        [match] = router.search("inspecting")["items"]
        assert match["name"] == router.project.name
        with connect(router.database) as db:
            assert set(lexical(db, router.project, "inspecting", [])) == {match["id"]}
        assert router.recall("inspecting")["items"][0]["id"] == match["id"]


def test_cjk_fragments_and_english_inflections_match(tmp_path):
    root = tmp_path / "skills"
    skill(root, "site-check", "網站測試工具，回報錯誤")
    skill(root, "schema", "Write reversible migrations for tables")
    r = Router(tmp_path / "catalog.sqlite3", tmp_path)
    set_values(r, sources=[custom(root)])
    r.scan(only_custom=True)
    for query in ("網站", "測試", "幫我做網站測試"):
        assert r.search(query)["items"][0]["name"] == "site-check"
    assert r.search("migration")["items"][0]["name"] == "schema"


@pytest.mark.parametrize("old_version", [2, 3])
def test_old_index_is_rebuilt_with_segmented_words(tmp_path, old_version):
    import sqlite3

    root = tmp_path / "skills"
    skill(root, "site-check", "網站測試工具")
    r = Router(tmp_path / "catalog.sqlite3", tmp_path)
    set_values(r, sources=[custom(root)])
    r.scan(only_custom=True)
    item = r.search()["items"][0]
    op = r.preview([{"action": "edit", "id": item["id"], "category": "legacy/notes"}])
    r.apply(op["operation"])
    before = r.config()["revision"]
    db = sqlite3.connect(r.database)
    with db:
        db.execute("DROP TABLE words")
        db.execute("DROP TABLE facets")
        db.execute("CREATE VIRTUAL TABLE words USING fts5(name, description, aliases, labels)")
        db.execute(f"PRAGMA user_version={old_version}")
    db.close()
    assert r.search("幫我做網站測試")["items"][0]["name"] == "site-check"
    assert r.search("notes")["items"][0]["id"] == item["id"]
    assert r.recall("notes", model="off")["items"] == []
    assert r.config()["revision"] == before
    db = sqlite3.connect(r.database)
    assert db.execute("PRAGMA user_version").fetchone()[0] == 4
    db.close()


def test_reviewed_and_inferred_labels_only_affect_catalog_search(router):
    matches = router.search(category="Development/Testing")
    item = matches["items"][0]
    assert router.search("development")["total"] == 1
    assert router.recall("development", model="off")["items"] == []
    before = router.recall("measure performance", model="off")["items"]
    op = router.preview(
        [
            {
                "action": "edit",
                "id": item["id"],
                "category": "Logistics/Dispatch",
                "add": ["tracking", "performance " * 15 + "benchmark"],
            }
        ]
    )
    router.apply(op["operation"])
    assert router.search("tracking")["total"] == 1
    assert router.search("development")["total"] == 0
    assert router.recall("tracking", model="off")["items"] == []
    assert router.recall("measure performance", model="off")["items"] == before
    router.apply(router.preview([], undo=op["operation"])["operation"])
    assert router.search("tracking")["total"] == 0
    assert router.search("development")["total"] == 1
    assert router.recall("measure performance", model="off")["items"] == before


@pytest.fixture
def semantic_scan(router, monkeypatch):
    calls = []
    answer = proposal("Documents/Minutes", ["meeting", "writing"], "modifying", high=False)
    state = {"fallback": None}

    def propose(items, config, cache):
        calls.append(items)
        assert set(config) == {"model", "model_dir", "timeout"}
        assert cache == router.database.with_suffix(".vectors.sqlite")
        answers = {"report": answer, "benchmark": BENCHMARK}
        suggestions = {
            key: dict(answers[value.partition(":")[0]])
            for key, value in items.items()
            if value.partition(":")[0] in answers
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
def test_scan_classifies_every_skill_and_respects_policy(router, semantic_scan, policy):
    calls, answer, _ = semantic_scan
    set_values(router, classification="manual")
    assert "classification" not in router.scan(only_custom=True, reevaluate=True)
    assert not calls
    assert router.search("report")["items"][0]["proposal"]["reason"] == "manual"
    set_values(router, classification="semantic", policies={"custom:demo": policy}, mode="jev")
    result = router.scan(only_custom=True, reevaluate=True)
    assert result["classification"]["suggested"] == 2
    assert len(calls) == 1
    assert sorted(calls[0].values()) == [
        "benchmark: Measure performance",
        "other: Test odd phrases",
        "report: Manual reports",
    ]
    item = router.search("report")["items"][0]
    assert item["proposal"] == answer
    assert item["pending"] == (policy != "auto")
    assert item["category"] == (answer["category"] if policy == "auto" else "")
    assert item["effect"] == ("modifying" if policy == "auto" else None)
    assert item["aliases"] == [] and item["unavailable"] == ["not_automatic"]
    assert router.scan(only_custom=True)["changed"] == 0
    assert router.search("other")["items"][0]["proposal"]["reason"] == "no_model"


def test_accepted_category_survives_model_switch_failure_and_conflicting_update(
    router, semantic_scan
):
    _, answer, state = semantic_scan
    set_values(router, classification="semantic")
    router.scan(only_custom=True)
    item = router.search("report")["items"][0]
    router.apply(router.preview([{"action": "accept", "id": item["id"]}])["operation"])
    assert router.search(category="Documents/Minutes")["total"] == 1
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
    assert item["proposal"]["reason"] == "no_model" and item["effect"] == "modifying"


@pytest.mark.parametrize("change", ["file", "settings"])
def test_semantic_scan_never_publishes_over_newer_changes(router, monkeypatch, change):
    set_values(router, classification="semantic")
    before = router.search()

    def concurrent_change(items, config, cache):
        if change == "file":
            skill(router.project / "技能 目錄", "benchmark", "Changed while ranking")
        else:
            set_values(router, classification="manual")
        return {}, {"evaluated": len(items), "fallback": None}

    monkeypatch.setattr("skill_router.topic_review.propose", concurrent_change)
    with pytest.raises(Conflict):
        router.scan(only_custom=True, rebuild=True)
    assert router.search()["revision"]["catalog"] == before["revision"]["catalog"]
    assert router.search()["items"] == before["items"]


def test_no_semantic_inference_when_model_is_disabled(router, monkeypatch):
    def unexpected(*args):
        pytest.fail("model should be disabled")

    monkeypatch.setattr("skill_router.topic_review.propose", model_propose)
    monkeypatch.setattr("skill_router.topic_review.semantic_search_many", unexpected)
    set_values(router, classification="semantic", model="off")
    summary = router.scan(only_custom=True)["classification"]
    assert summary["model"] == "off" and summary["evaluated"] == 0
    assert not summary["fallback"] and not summary["suggested"]
    # Without a model nothing is suggested; even the earlier category waits for a reviewer.
    items = router.search()["items"]
    assert all(i["pending"] and i["proposal"]["reason"] == "no_model" for i in items)
    assert router.search("benchmark")["items"][0]["category"] == BENCHMARK["category"]
    with pytest.raises(ValueError):
        set_values(router, classification="external")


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


def test_command_round_trip(tmp_path, capsys, monkeypatch):
    qa = proposal("Development/Testing/QA", ["browser", "test"])
    monkeypatch.setattr("skill_router.topic_review.propose", fake_propose({"qa-only": qa}))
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


def test_cli_review_edit_sets_and_clears_effect(router, capsys):
    key = router.search("benchmark")["items"][0]["id"]
    base = ["--db", str(router.database), "--project", str(router.project)]
    assert main(["review", "edit", key, "--set-effect", "read-only", *base]) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["changes"][0]["after"]["effect"] == "read-only"
    router.apply(preview["operation"])
    assert router.search("benchmark")["items"][0]["effect"] == "read-only"
    assert main(["review", "edit", key, "--clear-effect", *base]) == 0
    router.apply(json.loads(capsys.readouterr().out)["operation"])
    assert router.search("benchmark")["items"][0]["effect"] is None
    with pytest.raises(SystemExit):
        main(["review", "accept", key, "--set-effect", "modifying", *base])
