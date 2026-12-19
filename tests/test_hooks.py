import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from skill_router.cli import arguments
from skill_router.hooks import adapter, run_hook
from skill_router.probes import claude, codex
from skill_router.service import Router

from .test_service import custom, set_values, skill


def seed(project, agent):
    root = project / "approved"
    skill(root, "benchmark", "Measure performance")
    skill(root, "router-plain", "Single skill")
    skill(root, "router-probe", "Twin skill")
    router = Router(project / "test.sqlite", project, agent)
    set_values(router, sources=[custom(root)], model="off")
    router.scan(only_custom=True)
    return router


@pytest.mark.parametrize("agent", ["codex", "claude", "cursor"])
def test_adapter_fragments(agent):
    project = Path("範例 path")
    r = Router(project / "a.sqlite", project, agent)
    result = adapter(r)
    mcp = (
        tomllib.loads(result["mcp"])["mcp_servers"]
        if agent == "codex"
        else result["mcp"]["mcpServers"]
    )
    assert mcp["skill_router"]["args"][:4] == ["-I", "-m", "skill_router", "mcp"]
    assert "--admin" not in mcp["skill_router"]["args"]
    assert ("hook" in result) == (agent != "cursor")
    assert not project.joinpath("a.sqlite").exists()
    assert "hook" not in adapter(r, mcp_only=True)


def test_real_cli_hook_and_reuse(tmp_path):
    r = seed(tmp_path, "codex")
    payload = json.dumps(
        {
            "cwd": str(tmp_path),
            "prompt": "PRIVATE_987 $benchmark",
            "hook_event_name": "UserPromptSubmit",
        }
    )
    process = subprocess.run(
        [
            sys.executable,
            "-m",
            "skill_router",
            "hook",
            "--db",
            str(r.database),
            "--project",
            str(tmp_path),
            "--deadline",
            "10",
        ],
        input=payload.encode(),
        capture_output=True,
        timeout=15,
        check=True,
    )
    output = json.loads(process.stdout)
    message = output["hookSpecificOutput"]["additionalContext"]
    assert "PRIVATE_987" not in message and "benchmark" not in message
    key = re.search(r"[0-9a-f]{32}", message)[0]
    result = r.route(plan_id=key)
    assert result["steps"][0]["name"] == "benchmark" and result["reused"]


def test_fail_open_and_mismatched_workspace(tmp_path, monkeypatch):
    r = seed(tmp_path, "claude")
    args = arguments(
        ["hook", "--db", str(r.database), "--agent", "claude", "--project", str(tmp_path)]
    )
    seen = []

    def expire(*cmd, **kwargs):
        seen.append(kwargs["timeout"])
        raise subprocess.TimeoutExpired("secret", 1)

    monkeypatch.setattr("skill_router.hooks.subprocess.run", expire)
    payload = {"cwd": str(tmp_path), "prompt": "benchmark", "hook_event_name": "UserPromptSubmit"}
    for invalid in (
        b"broken",
        b"[]",
        b"x" * 300000,
        json.dumps({**payload, "cwd": str(tmp_path.parent)}).encode(),
        json.dumps({**payload, "hook_event_name": "Stop"}).encode(),
    ):
        assert run_hook(args, invalid) == {}
    assert not seen
    assert run_hook(args, json.dumps(payload).encode()) == {}
    assert seen == [2.5]


@pytest.mark.host
@pytest.mark.skipif(os.environ.get("SKILL_ROUTER_HOST_TESTS") != "1", reason="opt-in host probe")
@pytest.mark.parametrize("agent", ["codex", "claude"])
def test_real_host_passes_router_plan_to_loopback(monkeypatch, agent):
    """Run the actual hook against the fixture host, preserving the probe's native checks."""
    host = codex if agent == "codex" else claude
    original = codex._fixture if agent == "codex" else claude._fixtures
    plans = []

    def setup(root, *args):
        original_result = original(root, *args)
        project = args[0] if agent == "codex" else root / "project"
        router = seed(project, agent)
        hook = project / "fixture_hook.py" if agent == "codex" else root / "event.py"
        # Bootstrap the same CLI from a source checkout without installing into a user profile.
        hook.write_text(
            f"""
import json, sys
from pathlib import Path
sys.path.insert(0,{str(Path(__file__).resolve().parents[1])!r})
from skill_router.cli import arguments
from skill_router.hooks import run_hook
raw=sys.stdin.buffer.read()
Path({str(project / "received")!r}).write_text(json.loads(raw)['prompt'],encoding='utf-8')
args=arguments(['hook','--project',{str(project)!r},'--db',{str(router.database)!r},'--agent','{agent}'])
print(json.dumps(run_hook(args,raw)))
""",
            encoding="utf-8",
        )
        plans.append(router)
        return original_result

    if agent == "codex":
        monkeypatch.setattr(codex, "_fixture", setup)
        monkeypatch.setattr(codex, "_MARKER", "Skill Router suggests")
    else:
        monkeypatch.setattr(claude, "_fixtures", setup)
        monkeypatch.setattr(claude, "_PROMPT", "SR_FIXTURE_PROMPT $benchmark")
        monkeypatch.setattr(claude, "_CONTEXT", "Skill Router suggests")
    result = host.run()
    if result.get("status") == "not_installed":
        pytest.skip(f"missing {agent}")
    assert result["checks"]["additional_context"], result
    assert result["checks"]["selected_version"], result
    assert result["checks"]["cleanup"] and plans
