"""Offline tests for the aggregate-only, loopback host measurement harness."""

import importlib.util
import json
from pathlib import Path
from unittest.mock import Mock
from urllib.request import ProxyHandler, Request, build_opener

import pytest

# Load by path so an unrelated package named scripts cannot shadow the experiment.
_PATH = Path(__file__).resolve().parents[1] / "scripts" / "measure_hosts.py"
_SPEC = importlib.util.spec_from_file_location("measure_hosts", _PATH)
hosts = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(hosts)


@pytest.mark.parametrize("agent", ["codex", "claude"])
def test_request_counts_without_retaining_content(agent):
    content = "SR_MEASUREMENT. confidential-marker café benchmark-body mermaid-diagrams"
    field = "input" if agent == "codex" else "messages"
    if agent == "claude":
        content += " SR_BODY_extra " + " ".join(
            f"mcp__skill_router__{name}" for name in hosts.TOOLS
        )
    else:
        content += " FIXTURE_BODY_user"
    data = {field: [content], "tools": list(hosts.TOOLS) if agent == "codex" else []}
    raw = json.dumps(data, ensure_ascii=False).encode()
    result = hosts.observe(raw, agent, "benchmark-body")
    assert result["bytes"] == len(raw) > len(raw.decode())
    assert result["benchmark_body"] and result["catalog_markers"] == 1
    assert result["twin_mask"] == (2 if agent == "codex" else 4)
    assert result["tools"] == (3 if agent == "codex" else 0)
    assert result["named_in_prompt"] == (3 if agent == "claude" else 0)
    assert "confidential-marker" not in str(result)
    assert hosts.observe(json.dumps({field: ["auxiliary"]}).encode(), agent, "x") is None


def test_hook_instructions_cannot_fake_tool_discovery():
    payload = {
        "input": [
            "SR_MEASUREMENT. Skill Router suggests 1 step(s). Call route_task with plan_id. Use read_skill."
        ]
    }
    row = hosts.observe(json.dumps(payload).encode(), "codex", "unused")
    assert row["hook"] and not row["tools"] and not row["named_in_prompt"]
    report = {
        "agent": "codex",
        "mode": "hook_mcp",
        "cases": dict.fromkeys(hosts.CASES, row),
        "mcp_errors": 0,
        "mcp_tools_after_turn": 3,
    }
    assert not hosts._verified(report)
    row["tools"] = 3
    assert hosts._verified(report)
    report["cases"]["plain"] = {**row, "tools": 0}
    assert hosts._verified(report)
    report["mcp_errors"] = 1
    assert not hosts._verified(report)


def test_host_readiness_uses_the_actual_server_inventory(monkeypatch):
    rpc = Mock()
    ready = {"name": "skill_router", "tools": dict.fromkeys(hosts.TOOLS)}
    rpc.call.side_effect = [
        {"data": [{"name": "other", "tools": ready["tools"]}]},
        {"data": [ready]},
        {"data": [{"name": "skill_router", "runtimeStatus": "failed"}]},
    ]
    pause = Mock()
    monkeypatch.setattr(hosts.time, "sleep", pause)
    hosts._ready(rpc, "fixture")
    pause.assert_called_once_with(0.1)
    rpc.call.assert_called_with(
        "mcpServerStatus/list", threadId="fixture", serverName="skill_router"
    )
    with pytest.raises(RuntimeError, match="mcp_startup"):
        hosts._ready(rpc, "fixture")


@pytest.mark.parametrize(
    ("agent", "endpoint", "key"),
    [("codex", "/v1/responses", "input"), ("claude", "/v1/messages", "messages")],
)
def test_local_fixture_responds_to_synthetic_requests(agent, endpoint, key):
    with hosts._endpoint(agent, "marker") as (port, rows):
        raw = json.dumps({key: ["SR_MEASUREMENT. sample-only"]}).encode()
        request = Request(f"http://127.0.0.1:{port}{endpoint}", data=raw)
        with build_opener(ProxyHandler({})).open(request, timeout=3) as response:
            assert response.headers["Content-Type"] == "text/event-stream"
            assert b"sample-only" not in response.read()
        assert len(rows) == 1 and rows[0]["bytes"] == len(raw)


def test_fixture_uses_benchmark_description_and_isolated_index(tmp_path):
    data = hosts.catalog()
    assert {r["name"] for r in data} >= {"benchmark", "pdf", "mermaid-diagrams"}
    assert all(set(r) == {"name", "description", "body"} for r in data)
    cwd = tmp_path / "project"
    cwd.mkdir()
    fragment = hosts._setup(tmp_path, cwd, "claude", data)
    assert fragment["mode"] == "hook+mcp"
    assert (tmp_path / "catalog.sqlite3").is_file()
    assert len(list((tmp_path / "personal").rglob("SKILL.md"))) == len(data)


def test_process_failure_is_sanitized_and_cleaned(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(hosts.shutil, "which", lambda _: "fixture")

    def fail(*args):
        raise RuntimeError("private input")

    monkeypatch.setattr(hosts, "_claude", fail)
    result = hosts.measure("claude", "mcp")
    assert result["cleanup"] and result["error"] == "RuntimeError"
    assert "private" not in str(result)
    assert list((tmp_path / ".local").iterdir()) == []
