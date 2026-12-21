import json
import sqlite3

import pytest

from skill_router.changes import apply, inspect_operation, preview
from skill_router.settings import effective
from skill_router.sources import Source, scan_source
from skill_router.store import Conflict, connect, fetch, prepare, publish, read_checked, revision


def seed(root, name="qa-only", description="Check a website"):
    file = root / name / "SKILL.md"
    file.parent.mkdir(exist_ok=True, parents=True)
    file.write_text(f"---\nname: {name}\ndescription: {description}\n---\nBody", encoding="utf-8")
    return file


PROPOSAL = {
    "category": "Development/Testing/QA",
    "tags": ["browser", "test"],
    "reason": "semantic",
    "high": True,
    "similarity": 0.8,
    "margin": 0.3,
    "model": "minilm",
    "space": "a" * 64,
    "effect": "read-only",
    "effect_reason": "semantic",
    "effect_high": True,
    "effect_margin": 0.3,
}


def suggest(texts, **overrides):
    return {key: {**PROPOSAL, **overrides} for key in texts}, {"model": "minilm", "fallback": None}


def snapshot(db, project, *sources, supplement=suggest, **kwargs):
    before = revision(db)
    records = []
    for source in sources:
        rows, errors = scan_source(source)
        assert not errors
        records.extend(rows)
    batch = prepare(db, project, records, supplement=supplement)
    return publish(db, project, batch, before, **kwargs)


@pytest.fixture
def library(tmp_path):
    project = tmp_path / "專案 A"
    root = project / "skills"
    seed(root)
    manual = Source("hand", root, policy="manual")
    smart = Source("smart", root)
    with connect(tmp_path / "catalog.db") as db:
        snapshot(db, project, manual, smart)
        yield db, project, manual, smart


def test_independent_policy_and_rebuild(library):
    db, project, manual, smart = library
    entries = {s["source"]: s for s in fetch(db, project)}
    a, b = entries["hand"], entries["smart"]
    assert a["pending"] and not a["category"]
    assert not b["pending"] and b["category"].endswith("QA")
    assert a["id"] != b["id"] and a["fingerprint"] == b["fingerprint"]
    assert "Body" in read_checked(a)
    assert snapshot(db, project, manual, smart)["changed"] == 0
    assert snapshot(db, project, manual, smart, rebuild=True)["changed"] == 2
    assert db.execute("SELECT count(*) FROM facets WHERE facets MATCH 'browser'").fetchone()[0] == 1
    assert db.execute("SELECT count(*) FROM words WHERE words MATCH 'browser'").fetchone()[0] == 0
    assert fetch(db, project.parent) == []


def test_removed_skill_cannot_leave_label_matches_for_a_reused_rowid(library):
    db, project, manual, _ = library
    assert snapshot(db, project)["removed"] == 2
    assert db.execute("SELECT count(*) FROM facets").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM words").fetchone()[0] == 0
    replacement = Source("replacement", manual.root, policy="manual")
    snapshot(db, project, replacement)
    assert db.execute("SELECT count(*) FROM facets").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM words").fetchone()[0] == 1


def test_interrupted_index_upgrade_restores_the_previous_index(tmp_path, monkeypatch):
    from skill_router import store

    project = tmp_path / "project"
    root = project / "skills"
    seed(root)
    path = tmp_path / "catalog.db"
    with connect(path) as db, db:
        snapshot(db, project, Source("smart", root))
        db.execute("DROP TABLE words")
        db.execute("DROP TABLE facets")
        db.execute("CREATE VIRTUAL TABLE words USING fts5(name,description,aliases,labels)")
        db.execute("INSERT INTO words(name,labels) VALUES('sample','previous')")
        db.execute("PRAGMA user_version=3")

    def interrupt(*args):
        raise RuntimeError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(store, "index_facets", interrupt)
        with pytest.raises(RuntimeError, match="interrupted"), connect(path):
            pytest.fail("upgrade succeeded unexpectedly")
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 3
        assert db.execute("SELECT labels FROM words").fetchall() == [("previous",)]
    db.close()
    with connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 4
        assert db.execute("SELECT count(*) FROM words").fetchone()[0] == 1


def test_legacy_feedback_combines_only_the_same_agent_and_fingerprint(library):
    from skill_router.decisions import _quality

    db, project, *_ = library
    item = fetch(db, project)[0]
    key, fp = item["id"], item["fingerprint"]
    with db:
        db.executemany(
            "INSERT INTO outcomes VALUES(?,?,?,?,?,?)",
            [
                (key, fp, "codex", "Previous", 1, 2),
                (key, fp, "codex", "", 1, 1),
                (key, fp, "claude", "Previous", 0, 3),
                (key, "different", "codex", "Previous", 0, 3),
            ],
        )
    assert _quality(db, "codex", [item]) == {key: 2 / 3}
    assert _quality(db, "claude", [item]) == {key: 0}


def test_pending_previews_do_not_mutate_and_repeat_is_idempotent(library):
    db, project, manual, smart = library
    key = next(s["id"] for s in fetch(db, project) if s["pending"])
    before = revision(db)
    plan = preview(db, project, [{"action": "accept", "id": key}], expected=before)
    assert revision(db) == before
    assert not plan["applied"]
    with pytest.raises(ValueError):
        apply(db, project.parent, plan["operation"])
    result = apply(db, project, plan["operation"])
    assert (
        result
        == apply(db, project, plan["operation"])
        == inspect_operation(db, project, plan["operation"])
    )
    assert result["result"]["review"] == 1
    assert all(s["category"].endswith("QA") for s in fetch(db, project))


def test_skip_is_specific_to_content_and_preserved_on_policy_switch(library):
    db, project, manual, smart = library
    key = next(s["id"] for s in fetch(db, project) if s["pending"])
    op = preview(db, project, [{"action": "skip", "id": key}])
    apply(db, project, op["operation"])
    snapshot(db, project, manual, smart, rebuild=True)
    assert not any(s["pending"] for s in fetch(db, project))
    seed(manual.root, description="Different task")
    snapshot(db, project, manual)
    assert fetch(db, project)[0]["pending"]
    auto = Source("hand", manual.root, policy="auto")
    snapshot(db, project, auto)
    assert fetch(db, project)[0]["pending"]
    batch = prepare(db, project, scan_source(auto)[0], reevaluate=True, supplement=suggest)
    publish(db, project, batch, revision(db))
    assert not fetch(db, project)[0]["pending"]


def test_stale_rebuild_cannot_overwrite_human_edits(library):
    db, project, manual, smart = library
    stale = revision(db)
    old = prepare(db, project, scan_source(smart)[0], supplement=suggest)
    key = next(s["id"] for s in fetch(db, project) if not s["pending"])
    plan = preview(
        db,
        project,
        [{"action": "edit", "id": key, "category": "User", "add": ["mine"], "remove": ["browser"]}],
    )
    with connect(project.parent / "catalog.db") as other:
        apply(other, project, plan["operation"])
    with pytest.raises(Conflict):
        publish(db, project, old, stale)
    original = fetch(db, project)[0]
    seed(manual.root, description="new use")
    with pytest.raises(Conflict):
        read_checked(original)
    snapshot(db, project)
    snapshot(db, project, smart, rebuild=True)
    (item,) = fetch(db, project)
    assert item["pending"] and item["category"] == "User"
    assert "mine" in item["tags"] and "browser" not in item["tags"]


def test_invalid_or_stale_batch_never_partly_applies(library):
    db, project, manual, smart = library
    a, b = fetch(db, project)
    edit = {"id": a["id"], "action": "edit", "category": "mine"}
    with pytest.raises(ValueError):
        preview(db, project, [edit, {"action": "accept", "id": "absent"}])
    assert revision(db)["review"] == 0
    op = preview(db, project, [edit, {**edit, "id": b["id"]}])
    apply(
        db,
        project,
        preview(db, project, [{"action": "config", "values": {"privacy": "full"}}])["operation"],
    )
    with pytest.raises(Conflict):
        apply(db, project, op["operation"])
    assert not any(s["category"] == "mine" for s in fetch(db, project))


def test_config_precedence_and_undo_preserves_unrelated_changes(library):
    db, project, *_ = library

    def change(**kwargs):
        plan = preview(db, project, [{"action": "config", **kwargs}])
        return apply(db, project, plan["operation"])["operation"]

    change(scope="global", values={"strategy": "order"})
    change(scope="global", name="qa", values={"strategy": "native"})
    assert effective(db, project, "qa")["values"]["strategy"] == "native"
    op = change(values={"strategy": "quality"})
    change(values={"mode": "hybrid"})
    assert effective(db, project, "qa")["origins"]["strategy"] == "project"
    change(name="qa", values={"strategy": "order"})
    assert effective(db, project, "qa")["origins"]["strategy"] == "project:skill"
    undo = preview(db, project, [], undo=op)
    apply(db, project, undo["operation"])
    assert effective(db, project)["values"]["strategy"] == "order"
    assert effective(db, project)["values"]["mode"] == "hybrid"
    with pytest.raises(Conflict):
        preview(db, project, [], undo=op)


@pytest.mark.parametrize(
    "values",
    [
        {"privacy": "public"},
        {"secret": "abc"},
        {"timeout": False},
        {"sources": [{"key": "custom:x", "root": "../"}]},
        {"aliases": {"pdf": ["bad", 1]}},
    ],
)
def test_reject_invalid_settings(library, values):
    db, project, *_ = library
    with pytest.raises(ValueError):
        preview(db, project, [{"action": "config", "values": values}])


def test_mid_batch_failure_rolls_back_settings_and_review(library):
    db, project, *_ = library
    item = next(s for s in fetch(db, project) if s["pending"])
    snapshot_before = revision(db)
    op = preview(
        db,
        project,
        [
            {"action": "config", "values": {"model": "off"}},
            {"action": "accept", "id": item["id"]},
        ],
    )
    db.execute(
        "CREATE TEMP TRIGGER interrupt BEFORE UPDATE ON decisions "
        "BEGIN SELECT RAISE(ABORT, 'test'); END"
    )
    with pytest.raises(sqlite3.IntegrityError):
        apply(db, project, op["operation"])
    assert effective(db, project)["values"]["model"] == "minilm"
    assert revision(db) == snapshot_before
    assert inspect_operation(db, project, op["operation"])["applied"] is None


def test_undo_review_keeps_subsequent_tag_change(library):
    db, project, *_ = library
    item = next(s for s in fetch(db, project) if not s["pending"])

    def edit(**fields):
        op = preview(db, project, [{"action": "edit", "id": item["id"], **fields}])
        return apply(db, project, op["operation"])["operation"]

    original = edit(category="first")
    edit(add=["extra"])
    apply(db, project, preview(db, project, [], undo=original)["operation"])
    actual = next(s for s in fetch(db, project) if s["id"] == item["id"])
    assert actual["category"] == item["category"] and "extra" in actual["tags"]


def test_changed_file_invalidates_preview_without_rescan(library):
    db, project, manual, _ = library
    item = next(s for s in fetch(db, project) if s["pending"])
    op = preview(db, project, [{"action": "accept", "id": item["id"]}])
    seed(manual.root, description="purpose changed")
    with pytest.raises(Conflict):
        apply(db, project, op["operation"])


def effect_library(tmp_path, extra=""):
    project = tmp_path / "project"
    root = project / "skills"
    file = seed(root, description="Check a website")
    if extra:
        text = file.read_text(encoding="utf-8")
        file.write_text(text.replace("---\nBody", extra + "---\nBody"), encoding="utf-8")
    return project, Source("smart", root)


def only(db, project):
    (item,) = fetch(db, project)
    return item


def test_declared_effect_wins_and_is_not_reviewable(tmp_path):
    project, smart = effect_library(tmp_path, "metadata:\n  effect: read-only\n")
    with connect(tmp_path / "catalog.db") as db:
        snapshot(db, project, smart, supplement=lambda t: suggest(t, effect="modifying"))
        item = only(db, project)
        assert item["declared_effect"] == "read-only" and item["effect"] == "read-only"
        assert item["proposal"]["effect_reason"] == "declared" and not item["pending"]
        for change in ({"effect": "modifying"}, {"clear_effect": True}):
            with pytest.raises(ValueError, match="declared"):
                preview(db, project, [{"action": "edit", "id": item["id"], **change}])


def test_allowed_tools_settle_the_effect_without_review(tmp_path):
    project, smart = effect_library(tmp_path, "allowed-tools: Read, Grep, Glob\n")
    uncertain = {"effect": None, "effect_reason": "uncertain", "effect_high": False}
    with connect(tmp_path / "catalog.db") as db:
        snapshot(db, project, smart, supplement=lambda t: suggest(t, **uncertain))
        item = only(db, project)
        assert item["allowed_tools"] == ["Read", "Grep", "Glob"] and item["effect"] == "read-only"
        assert item["proposal"]["effect_reason"] == "tools" and not item["pending"]
        assert "effect_margin" not in item["proposal"]


def test_embedding_effect_stays_pending_under_smart_until_accepted(tmp_path):
    project, smart = effect_library(tmp_path)
    with connect(tmp_path / "catalog.db") as db:
        snapshot(db, project, smart, supplement=lambda t: suggest(t, effect_high=False))
        item = only(db, project)
        assert item["pending"] and item["effect"] is None and item["category"] == ""
        assert item["proposal"]["effect"] == "read-only"
        plan = preview(db, project, [{"action": "accept", "id": item["id"]}])
        assert plan["changes"][0]["after"]["effect"] == "read-only"
        apply(db, project, plan["operation"])
        assert only(db, project)["effect"] == "read-only"


def test_manual_effect_edit_clear_and_undo(tmp_path):
    project, smart = effect_library(tmp_path)
    with connect(tmp_path / "catalog.db") as db:
        snapshot(db, project, smart)
        item = only(db, project)
        assert item["effect"] == "read-only" and not item["pending"]
        with pytest.raises(ValueError):
            preview(db, project, [{"action": "edit", "id": item["id"], "effect": "unknown"}])
        with pytest.raises(ValueError):
            change = {"action": "edit", "id": item["id"], "effect": "modifying"}
            preview(db, project, [{**change, "clear_effect": True}])
        plan = preview(db, project, [{"action": "edit", "id": item["id"], "effect": "modifying"}])
        (diff,) = plan["changes"]
        assert (diff["before"]["effect"], diff["after"]["effect"]) == ("read-only", "modifying")
        edited = apply(db, project, plan["operation"])["operation"]
        assert only(db, project)["effect"] == "modifying"
        clear = {"action": "edit", "id": item["id"], "clear_effect": True}
        cleared = apply(db, project, preview(db, project, [clear])["operation"])["operation"]
        assert only(db, project)["effect"] is None
        snapshot(db, project, smart, rebuild=True)
        assert only(db, project)["effect"] is None
        with pytest.raises(Conflict):
            preview(db, project, [], undo=edited)
        apply(db, project, preview(db, project, [], undo=cleared)["operation"])
        assert only(db, project)["effect"] == "modifying"
        undo = preview(db, project, [], undo=edited)
        assert undo["changes"][0]["after"]["effect"] == "read-only"
        apply(db, project, undo["operation"])
        assert only(db, project)["effect"] == "read-only"


def test_decision_saved_without_effect_loads_and_rescan_recomputes(tmp_path):
    project, smart = effect_library(tmp_path)
    with connect(tmp_path / "catalog.db") as db:
        snapshot(db, project, smart, supplement=None)
        item = only(db, project)
        old = {
            "signature": "0" * 64,
            "pending": False,
            "category": "User",
            "automatic": {"category": "Development/Testing/QA", "tags": ["browser"]},
            "proposal": {"category": "x", "tags": [], "aliases": ["a"], "reason": "name"},
        }
        with db:
            db.execute("UPDATE decisions SET data=? WHERE id=?", (json.dumps(old), item["id"]))
        loaded = only(db, project)
        assert loaded["effect"] is None and loaded["category"] == "User"
        assert loaded["aliases"] == [] and loaded["tags"] == ["browser"]
        snapshot(db, project, smart)
        rescanned = only(db, project)
        assert rescanned["proposal"]["effect"] == "read-only" and rescanned["pending"]
        assert rescanned["category"] == "User" and rescanned["effect"] is None
