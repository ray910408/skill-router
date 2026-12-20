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
