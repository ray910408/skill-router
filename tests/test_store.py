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


def snapshot(db, project, *sources, **kwargs):
    before = revision(db)
    records = []
    for source in sources:
        rows, errors = scan_source(source)
        assert not errors
        records.extend(rows)
    return publish(db, project, prepare(db, project, records), before, **kwargs)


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
    assert db.execute("SELECT count(*) FROM words WHERE words MATCH 'browser'").fetchone()[0] == 1
    assert fetch(db, project.parent) == []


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
    batch = prepare(db, project, scan_source(auto)[0], reevaluate=True)
    publish(db, project, batch, revision(db))
    assert not fetch(db, project)[0]["pending"]


def test_stale_rebuild_cannot_overwrite_human_edits(library):
    db, project, manual, smart = library
    stale = revision(db)
    old = prepare(db, project, scan_source(smart)[0])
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
