import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from skill_router.service import Router

mcp = pytest.importorskip("mcp")
anyio = pytest.importorskip("anyio")
memory = pytest.importorskip("mcp.shared.memory")
stdio = pytest.importorskip("mcp.client.stdio")

from skill_router.mcp_server import create_server  # noqa: E402

pytestmark = pytest.mark.anyio
_PUBLIC = {"search_skills", "route_task", "read_skill"}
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


async def test_real_sdk_stdio_with_saved_hook_plan(router):
    root = Path(__file__).resolve().parents[1]
    common = [
        "--db",
        str(router.database),
        "--project",
        str(router.project),
        "--agent",
        router.agent,
    ]
    event = {
        "hook_event_name": "UserPromptSubmit",
        "cwd": str(router.project),
        "prompt": "壓測，再輸出 PDF",
    }
    hook = subprocess.run(
        [sys.executable, "-m", "skill_router", "hook", *common, "--deadline", "10"],
        input=json.dumps(event).encode(),
        capture_output=True,
        cwd=root,
        check=True,
        timeout=15,
    )
    instructions = json.loads(hook.stdout)["hookSpecificOutput"]["additionalContext"]
    (plan_id,) = re.findall(r'"plan_id"\s*:\s*"([a-f0-9]{32})"', instructions)
    params = stdio.StdioServerParameters(
        command=sys.executable,
        args=["-m", "skill_router", "mcp", *common],
        cwd=root,
    )
    with anyio.fail_after(30):
        async with stdio.stdio_client(params) as streams, mcp.ClientSession(*streams) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            assert {tool.name for tool in tools} == _PUBLIC
            assert all(tool.inputSchema["additionalProperties"] is False for tool in tools)
            resumed = await call(session, "route_task", plan_id=plan_id)
            assert resumed["reused"] and resumed["requests"] == 0
            assert [s["name"] for s in resumed["steps"]] == ["benchmark", "pdf"]
            assert not {"candidates", "excluded", "semantic", "path"} & resumed.keys()
            first, second = resumed["steps"]
            body = await call(
                session,
                "read_skill",
                id=first["id"],
                fingerprint=first["fingerprint"],
                plan_id=plan_id,
            )
            assert "BODY FOR benchmark" in body["content"]
            revised = await call(session, "route_task", query="不用 PDF", previous=plan_id)
            assert revised["removed"] == [second["id"]]
            assert [s["name"] for s in revised["steps"]] == ["benchmark"]
            await call(session, "route_task", plan_id=plan_id, error="conflict")
            await call(
                session,
                "read_skill",
                id=second["id"],
                fingerprint=second["fingerprint"],
                plan_id=revised["plan_id"],
                error="conflict",
            )
            summary = await call(session, "search_skills", query="壓測")
            assert summary["items"][0]["id"] == first["id"]


async def test_no_admin_or_permission_overrides_by_default(router):
    with pytest.raises(ValueError):
        create_server(router, admin="false")
    async with connect(router) as session:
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
        ):
            await call(
                session,
                "route_task",
                query="壓測",
                error="invalid_request",
                **{field: "private-text"},
            )
        await call(session, "route_task", plan_id="123", query="new", error="invalid_request")
        await call(session, "route_task", error="invalid_request")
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
        await call(session, "read_skill", **args, manual=True, error="invalid_request")
        await call(session, "read_skill", **args, path="private-text", error="invalid_request")


async def test_route_without_hook_and_withheld_metadata(router):
    async with connect(router) as session:
        task = await call(session, "route_task", query="跑壓測")
        assert task["kind"] == "direct" and not task["reused"]
        assert len(task["steps"]) == 1 and task["steps"][0]["name"] == "benchmark"
        assert task["plan_id"] and task["actual_mode"] == "local"
        assert not {"candidates", "excluded", "path"} & task.keys()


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
        assert item["proposal"] == {
            "reason": "semantic",
            "category": "Development/Testing/QA",
            "tags": ["browser", "test"],
            "model": "minilm",
            "similarity": 0.96,
            "margin": 0.86,
        }
        public = await call(session, "search_skills", query="custom")
        assert "proposal" not in public["items"][0] and "private-store" not in str(info)
        await call(
            session,
            "preview_changes",
            revision=info["revision"],
            changes=[{"action": "config", "values": {"classification": "rules"}}],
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
            "add": ["verified"],
        }
        preview = await call(
            session, "preview_changes", changes=[change], revision=pending["revision"]
        )
        assert not preview["applied"] and preview["changes"][0]["after"]["tags"] == ["verified"]
        operation = preview["operation"]
        await call(
            session, "apply_changes", operation=operation, confirm=False, error="invalid_request"
        )
        assert router.inspect(operation)["applied"] is None
        async with connect(router, True) as other:
            await call(other, "apply_changes", operation=operation, confirm=True, error="forbidden")
        done = await call(session, "apply_changes", operation=operation, confirm=True)
        assert done["applied"] and router.search(tag="verified")["total"] == 1
        await call(session, "apply_changes", operation=operation, confirm=True, error="forbidden")
        status = await call(session, "inspect_skills", view="operation", operation=operation)
        assert status["result"] == router.config()["revision"]
        undo = await call(session, "preview_changes", undo=operation, revision=done["result"])
        assert undo["undo_of"] == operation
        await call(session, "apply_changes", operation=undo["operation"], confirm=True)
        assert router.search(tag="verified")["total"] == 0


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
