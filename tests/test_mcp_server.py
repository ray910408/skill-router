import json
import os
import sqlite3
import sys
from pathlib import Path

import pytest

from skill_router.service import Router
from skill_router.store import Conflict

mcp = pytest.importorskip("mcp")
anyio = pytest.importorskip("anyio")
memory = pytest.importorskip("mcp.shared.memory")
stdio = pytest.importorskip("mcp.client.stdio")

from skill_router.mcp_server import create_server  # noqa: E402

pytestmark = pytest.mark.anyio
_PUBLIC = {"search_skills", "recall_skills", "register_plan", "read_skill"}
_ADMIN = {"inspect_skills", "preview_changes", "apply_changes"}


@pytest.fixture
def anyio_backend():
    return "asyncio"


def configure(router, **values):
    return router.apply(router.preview([{"action": "config", "values": values}])["operation"])


@pytest.fixture
def router(tmp_path):
    root = tmp_path / "預設 來源"
    for name, description, extra in [
        ("benchmark", "Measure performance", ""),
        ("pdf", "Generate PDF", ""),
        ("restricted", "Needs a person", "disable-model-invocation: true\n"),
        ("custom", "Archive /home/private-store/example", ""),
    ]:
        path = root / name / "SKILL.md"
        path.parent.mkdir(parents=True)
        path.write_text(
            f"---\nname: {name}\ndescription: {description}\n{extra}---\nBODY FOR {name}\n",
            encoding="utf-8",
        )
    router = Router(tmp_path / "router.sqlite3", tmp_path)
    configure(
        router,
        model="off",
        sources=[{"key": "custom:fixture", "root": str(root), "compatible": ["codex"]}],
    )
    assert router.scan(only_custom=True)["count"] == 4
    return router


def connect(router, admin=False):
    return memory.create_connected_server_and_client_session(create_server(router, admin=admin))


async def call(session, tool, *, error=None, **args):
    result = await session.call_tool(tool, args)
    assert result.structuredContent is None  # Avoid duplicate prompt content.
    (block,) = result.content
    assert block.type == "text"
    body = json.loads(block.text)
    assert result.isError is bool(error), body
    if error:
        assert body == {"error": error}
    return body


def steps(items, *names):
    by_name = {item["name"]: item for item in items}
    return [{"id": by_name[n]["id"], "fingerprint": by_name[n]["fingerprint"]} for n in names]


async def test_real_sdk_stdio_recall_plan_read_and_revise(router):
    root = Path(__file__).resolve().parents[1]
    params = stdio.StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "skill_router",
            "mcp",
            "--db",
            str(router.database),
            "--project",
            str(router.project),
            "--agent",
            router.agent,
        ],
        cwd=root,
        # The SDK passes only a safe subset of the environment; keep the daemon private.
        env={
            "SKILL_ROUTER_STATE": os.environ["SKILL_ROUTER_STATE"],
            "SKILL_ROUTER_DAEMON": "off",
        },
    )
    query = "measure performance then generate pdf"
    with anyio.fail_after(30):
        async with stdio.stdio_client(params) as streams, mcp.ClientSession(*streams) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            assert {tool.name for tool in tools} == _PUBLIC
            assert all(tool.inputSchema["additionalProperties"] is False for tool in tools)
            recalled = await call(session, "recall_skills", query=query)
            # Lexical-only evidence is capped below the Shortlist threshold, and nothing is stored.
            assert recalled["requests"] == 0 and recalled["shortlist"] == []
            assert {"benchmark", "pdf"} <= {i["name"] for i in recalled["items"]}
            assert not {"candidates", "excluded", "semantic", "plan_id", "path"} & recalled.keys()
            assert all("path" not in item for item in recalled["items"])
            plan = await call(
                session, "register_plan", steps=steps(recalled["items"], "benchmark", "pdf")
            )
            first, second = plan["steps"]
            assert [first["name"], second["name"]] == ["benchmark", "pdf"]
            assert plan["revision"] == recalled["revision"] and "reused" not in plan
            same = await call(session, "register_plan", previous=plan["plan_id"])
            assert same["reused"] and same["plan_id"] == plan["plan_id"]
            assert [s["id"] for s in same["steps"]] == [first["id"], second["id"]]
            body = await call(
                session,
                "read_skill",
                id=first["id"],
                fingerprint=first["fingerprint"],
                plan_id=plan["plan_id"],
            )
            assert "BODY FOR benchmark" in body["content"]
            revised = await call(
                session, "register_plan", previous=plan["plan_id"], remove=[second["id"]]
            )
            assert revised["removed"] == [second["id"]]
            assert [s["name"] for s in revised["steps"]] == ["benchmark"]
            await call(session, "register_plan", previous=plan["plan_id"], error="conflict")
            await call(
                session,
                "read_skill",
                id=second["id"],
                fingerprint=second["fingerprint"],
                plan_id=revised["plan_id"],
                error="conflict",
            )
            added = await call(
                session,
                "register_plan",
                previous=revised["plan_id"],
                add=steps(recalled["items"], "pdf"),
            )
            assert [s["name"] for s in added["steps"]] == ["benchmark", "pdf"]
            gone = await call(session, "register_plan", previous=added["plan_id"], cancel=True)
            assert gone["plan_id"] is None and gone["steps"] == []
            assert set(gone["removed"]) == {first["id"], second["id"]}
            await call(session, "register_plan", previous=added["plan_id"], error="conflict")
            summary = await call(session, "search_skills", query="performance")
            assert summary["items"][0]["id"] == first["id"]


async def test_no_admin_or_permission_overrides_by_default(router):
    with pytest.raises(ValueError):
        create_server(router, admin="false")
    async with connect(router) as session:
        assert not {"route_task"} & {t.name for t in (await session.list_tools()).tools}
        for tool in sorted(_ADMIN):
            await call(session, tool, error="forbidden")
        for field in (
            "admin",
            "explicit",
            "project",
            "agent",
            "allow_external",
            "mode",
            "privacy",
            "manual",
            "role",
            "model",
            "plan_id",
        ):
            await call(
                session,
                "recall_skills",
                query="pdf",
                error="invalid_request",
                **{field: "private-text"},
            )
        await call(session, "recall_skills", error="invalid_request")
        await call(session, "recall_skills", query="", error="invalid_request")
        await call(session, "recall_skills", query="pdf", limit=9, error="invalid_request")
        await call(session, "register_plan", error="invalid_request")
        await call(session, "register_plan", steps=[], error="invalid_request")
        await call(session, "register_plan", remove=["a"], error="invalid_request")
        await call(session, "register_plan", cancel=False, previous="a", error="invalid_request")
        await call(
            session,
            "register_plan",
            steps=[{"id": "a", "fingerprint": "b", "path": "private-text"}],
            error="invalid_request",
        )
        await call(
            session,
            "register_plan",
            steps=[{"id": "a", "fingerprint": "b"}],
            previous="c",
            error="invalid_request",
        )
        await call(session, "search_skills", limit=11, error="invalid_request")
        summary = await call(session, "search_skills")
        assert summary["total"] == 4
        assert "private-store" not in json.dumps(summary)
        assert str(router.project) not in str(summary)
        assert "BODY FOR" not in str(summary)
        restricted = next(item for item in summary["items"] if item["name"] == "restricted")
        assert "not_automatic" in restricted["unavailable"]
        args = {key: restricted[key] for key in ("id", "fingerprint")}
        await call(session, "read_skill", **args, error="conflict")
        await call(session, "register_plan", steps=[args], error="conflict")
        await call(session, "read_skill", **args, manual=True, error="invalid_request")
        await call(session, "read_skill", **args, path="private-text", error="invalid_request")


async def test_recall_without_hook_withholds_metadata_and_never_selects(router):
    async with connect(router) as session:
        recalled = await call(session, "recall_skills", query="measure performance", limit=3)
        assert recalled["items"][0]["name"] == "benchmark" and len(recalled["items"]) <= 3
        assert recalled["actual_mode"] == "local" and recalled["shortlist"] == []
        assert not {"steps", "plan_id", "kind", "excluded", "path"} & recalled.keys()
        # Ineligible versions are never recalled and the unavailable restricted skill stays out.
        assert "restricted" not in {i["name"] for i in recalled["items"]}
        assert "private-store" not in json.dumps(recalled)
        assert str(router.project) not in json.dumps(recalled)
        assert "BODY FOR" not in json.dumps(recalled)
        await call(session, "recall_skills", query="pdf PRIVATE_TASK_987")
        every = await call(session, "recall_skills", query="archive example")
        custom = next(i for i in every["items"] if i["name"] == "custom")
        assert "private-store" not in custom["description"] and "path" not in custom
        with sqlite3.connect(router.database) as db:
            tables = [r[0] for r in db.execute("select name from sqlite_master where type='table'")]
            stored = json.dumps(
                [row for t in tables for row in db.execute(f'select * from "{t}"')], default=str
            )
        assert "PRIVATE_TASK_987" not in stored and "archive example" not in stored


async def test_plans_conflict_across_agents_and_catalog_changes(router):
    items = router.recall("measure performance then generate pdf")["items"]
    async with connect(router) as session:
        plan = await call(session, "register_plan", steps=steps(items, "benchmark", "pdf"))
        other = Router(router.database, router.project, "claude")
        with pytest.raises(Conflict):
            other.plan(previous=plan["plan_id"])
        stale = steps(items, "pdf")
        stale[0]["fingerprint"] = "0" * 64
        await call(session, "register_plan", steps=stale, error="conflict")
        await call(
            session,
            "register_plan",
            steps=steps(items, "pdf", "pdf"),
            error="invalid_request",
        )
        await call(
            session,
            "register_plan",
            previous=plan["plan_id"],
            remove=["not-in-plan"],
            error="invalid_request",
        )
        path = router.project / "預設 來源" / "pdf" / "SKILL.md"
        path.write_text(path.read_text(encoding="utf-8") + "changed", encoding="utf-8")
        router.scan(only_custom=True)
        await call(session, "register_plan", previous=plan["plan_id"], error="conflict")
        await call(
            session,
            "register_plan",
            previous=plan["plan_id"],
            remove=[items[0]["id"]],
            error="conflict",
        )
        await call(session, "register_plan", steps=steps(items, "pdf"), error="conflict")


async def test_version_bound_chunks_and_current_file_checks(router):
    path = router.project / "預設 來源" / "pdf" / "SKILL.md"
    path.write_text(path.read_text(encoding="utf-8") + "一" * 16_000, encoding="utf-8")
    router.scan(only_custom=True)
    async with connect(router) as session:
        (item,) = (await call(session, "search_skills", query="pdf"))["items"]
        args = {k: item[k] for k in ("id", "fingerprint")}
        part1 = await call(session, "read_skill", **args)
        part2 = await call(session, "read_skill", **args, offset=part1["next_offset"])
        assert "next_offset" not in part2
        assert part1["content"] + part2["content"] == path.read_bytes().decode()
        path.write_bytes(path.read_bytes() + b"changed")
        await call(session, "read_skill", **args, error="conflict")
        path.write_text("changed", encoding="utf-8")
        await call(session, "read_skill", **args, error="conflict")


async def test_errors_never_echo_the_service_exception(router, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("private-path-and-arguments")

    monkeypatch.setattr(router, "search", fail)
    async with connect(router) as session:
        await call(session, "search_skills", query="private", error="unavailable")


async def test_admin_can_inspect_semantic_evidence_without_model_configuration(router, monkeypatch):
    def rank(queries, documents, config, cache):
        rows = [(name, 0.96 if i == 0 else 0.1) for i, name in enumerate(documents)]
        return [rows for _ in queries], {
            "model": "minilm",
            "space": "b" * 64,
            "cache_hits": 0,
            "fallback": None,
        }

    monkeypatch.setattr("skill_router.topic_review.semantic_search_many", rank)
    configure(router, model="minilm", classification="semantic")
    router.scan(only_custom=True)
    async with connect(router, True) as session:
        config = await call(session, "inspect_skills", view="settings")
        assert config["values"]["classification"] == "semantic"
        info = await call(session, "inspect_skills", view="pending", query="custom")
        (item,) = info["items"]
        assert not item["category"] and item["pending"]
        # A tied Effect lead leaves the Effect unknown, so smart waits for a reviewer.
        assert item["proposal"] == {
            "reason": "semantic",
            "category": "Development/Testing/QA",
            "tags": ["browser", "test"],
            "effect": None,
            "model": "minilm",
            "similarity": 0.96,
            "margin": 0.86,
        }
        assert item["effect"] is None
        public = await call(session, "search_skills", query="custom")
        assert "proposal" not in public["items"][0] and "private-store" not in str(info)
        await call(
            session,
            "preview_changes",
            revision=info["revision"],
            changes=[{"action": "config", "values": {"classification": "manual"}}],
            error="invalid_request",
        )
        op = await call(
            session,
            "preview_changes",
            revision=info["revision"],
            changes=[{"action": "accept", "id": item["id"]}],
        )
        await call(session, "apply_changes", operation=op["operation"], confirm=True)
        assert router.search("custom")["items"][0]["category"] == item["proposal"]["category"]


async def test_admin_review_and_undo_are_versioned_and_one_shot(router):
    async with connect(router, True) as session:
        assert {t.name for t in (await session.list_tools()).tools} == _PUBLIC | _ADMIN
        pending = await call(session, "inspect_skills", view="pending", query="custom")
        (item,) = pending["items"]
        assert item["pending"] and "proposal" in item
        change = {
            "action": "edit",
            "id": item["id"],
            "category": "Documents/Text",
            "effect": "modifying",
            "add": ["verified"],
        }
        for bad in ({"effect": "maybe"}, {"clear_effect": False}):
            await call(
                session,
                "preview_changes",
                changes=[{**change, **bad}],
                revision=pending["revision"],
                error="invalid_request",
            )
        preview = await call(
            session, "preview_changes", changes=[change], revision=pending["revision"]
        )
        (diff,) = preview["changes"]
        assert not preview["applied"] and diff["after"]["tags"] == ["verified"]
        assert (diff["before"]["effect"], diff["after"]["effect"]) == (None, "modifying")
        operation = preview["operation"]
        await call(
            session, "apply_changes", operation=operation, confirm=False, error="invalid_request"
        )
        assert router.inspect(operation)["applied"] is None
        async with connect(router, True) as other:
            await call(other, "apply_changes", operation=operation, confirm=True, error="forbidden")
        done = await call(session, "apply_changes", operation=operation, confirm=True)
        assert done["applied"] and router.search(tag="verified")["total"] == 1
        detail = await call(session, "inspect_skills", view="catalog", query="custom")
        assert detail["items"][0]["effect"] == "modifying"
        await call(session, "apply_changes", operation=operation, confirm=True, error="forbidden")
        status = await call(session, "inspect_skills", view="operation", operation=operation)
        assert status["result"] == router.config()["revision"]
        undo = await call(session, "preview_changes", undo=operation, revision=done["result"])
        assert undo["undo_of"] == operation
        assert undo["changes"][0]["after"]["effect"] is None
        await call(session, "apply_changes", operation=undo["operation"], confirm=True)
        assert router.search(tag="verified")["total"] == 0
        assert router.search("custom")["items"][0]["effect"] is None


async def test_stale_previews_and_external_operation_ids_rejected(router):
    change = {"action": "config", "values": {"strategy": "quality"}}
    outside = router.preview([change])
    async with connect(router, True) as session:
        status = await call(session, "inspect_skills", view="settings")
        assert "sources" not in str(status) and "model_dir" not in str(status)
        await call(
            session,
            "apply_changes",
            operation=outside["operation"],
            confirm=True,
            error="forbidden",
        )
        safe = await call(session, "preview_changes", changes=[change], revision=status["revision"])
        configure(router, strategy="order")
        await call(
            session, "apply_changes", operation=safe["operation"], confirm=True, error="conflict"
        )
        await call(
            session,
            "preview_changes",
            changes=[change],
            revision=status["revision"],
            error="conflict",
        )
        assert router.config()["values"]["strategy"] == "order"


async def test_unsafe_changes_and_their_inverses_rejected(router):
    bad = [
        {"action": "config", "scope": "global", "values": {"strategy": "order"}},
        {"action": "config", "values": {"privacy": "full"}},
        {"action": "config", "values": {"mode": "jev"}},
        {"action": "config", "values": {"model_dir": str(router.project)}},
        {"action": "config", "values": {"sources": []}},
    ]
    async with connect(router, True) as session:
        for change in bad:
            version = router.config()["revision"]
            await call(
                session,
                "preview_changes",
                changes=[change],
                revision=version,
                error="invalid_request",
            )
            outside = router.preview([change])["operation"]
            await call(session, "apply_changes", operation=outside, confirm=True, error="forbidden")
            router.apply(outside)
            await call(
                session, "inspect_skills", view="operation", operation=outside, error="forbidden"
            )
            await call(
                session,
                "preview_changes",
                undo=outside,
                revision=router.config()["revision"],
                error="forbidden",
            )


async def test_only_project_strategy_can_be_changed_and_safely_reversed(router):
    outside = configure(router, strategy="order")
    async with connect(router, True) as session:
        reverted = await call(
            session, "preview_changes", undo=outside["operation"], revision=outside["result"]
        )
        done = await call(session, "apply_changes", operation=reverted["operation"], confirm=True)
        assert router.config()["values"]["strategy"] == "native"
        preview = await call(
            session,
            "preview_changes",
            changes=[{"action": "config", "values": {"strategy": "quality"}}],
            revision=done["result"],
        )
        await call(session, "apply_changes", operation=preview["operation"], confirm=True)
        assert router.config()["values"]["strategy"] == "quality"


async def test_no_approval_for_unsafe_or_ambiguous_diffs(router):
    (item,) = router.search("benchmark")["items"]
    async with connect(router, True) as session:
        version = router.config()["revision"]
        unsafe = {"action": "edit", "id": item["id"], "add": ["C:/private"]}
        await call(
            session, "preview_changes", changes=[unsafe], revision=version, error="forbidden"
        )
        await call(
            session,
            "preview_changes",
            changes=[unsafe],
            undo="abc",
            revision=version,
            error="invalid_request",
        )
        assert router.config()["revision"] == version


async def test_no_raw_benchmark_data(router):
    router.database.with_suffix(".benchmark.json").write_text(
        json.dumps(
            {
                "runs": [
                    {
                        "cases": 7,
                        "exact": 0.8,
                        "model": "minilm",
                        "failures": [{"secret": "private"}],
                        "mode": "local",
                        "context_tokens": None,
                        "fallback": "C:/private",
                    }
                ],
                "note": "private",
            }
        ),
        encoding="utf-8",
    )
    async with connect(router, True) as session:
        result = await call(session, "inspect_skills", view="benchmark")
        assert result["runs"][0]["cases"] == 7
        assert "private" not in str(result)
