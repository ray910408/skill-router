"""Offline checks for the isolated Claude host probe."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from skill_router.probes import claude


def test_not_installed_preserves_unknown_checks(monkeypatch):
    monkeypatch.setattr(claude.shutil, "which", lambda name: None)
    report = claude.run()
    assert report["version"] is None
    assert report["status"] == "not_installed"
    assert set(report["checks"].values()) == {None}


def test_disposable_environment_does_not_inherit_credentials(tmp_path, monkeypatch):
    for key in (
        "AWS_PROFILE",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_BASE_URL",
    ):
        monkeypatch.setenv(key, "sensitive-fixture")
    env = claude._environment(tmp_path, "http://127.0.0.1:5000")
    assert "sensitive-fixture" not in env.values()
    assert env["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:5000"
    assert env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"
    assert Path(env["CLAUDE_CONFIG_DIR"]).is_relative_to(tmp_path)
    assert env["HOME"] == env["USERPROFILE"]


def test_fixture_hook_is_specific_to_prompt_submit(tmp_path):
    config = json.loads(claude._fixtures(tmp_path).read_text(encoding="utf-8"))
    hook = config["hooks"]["UserPromptSubmit"][0]["hooks"][0]

    def call(event):
        return subprocess.run(
            [hook["command"], *hook["args"]],
            input=json.dumps({"hook_event_name": event, "prompt": claude._PROMPT}),
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout

    assert not call("Stop")
    output = json.loads(call("UserPromptSubmit"))
    assert output["hookSpecificOutput"]["additionalContext"] == claude._CONTEXT


def test_marker_observation_distinguishes_description_from_read():
    observed = claude._observation(
        {
            "system": "SR_DESC_personal SR_DESC_extra SR_BODY_extra",
            "messages": [{"content": f"{claude._PROMPT} {claude._CONTEXT} private-value"}],
            "metadata": {"user_id": "private-value"},
        }
    )
    assert "private-value" not in json.dumps(observed)
    assert observed["descriptions"] == ["personal", "extra"]
    assert observed["bodies"] == []
    data = {
        "plain": observed,
        "manual": {"bodies": ["personal"]},
        "qualified": {"bodies": ["extra"]},
    }
    assert all(claude._checks(data).values())
    data["qualified"]["bodies"].append("personal")
    assert not claude._checks(data)["selected_version"]
    observed["bodies"].append("project")
    assert not claude._checks(data)["catalog"]


def test_timeout_removes_fixture_and_keeps_paths_out_of_report(monkeypatch):
    monkeypatch.setattr(claude.shutil, "which", lambda name: sys.executable)
    calls = []

    def fail(*args, **kwargs):
        calls.append(kwargs["cwd"])
        assert kwargs["cwd"].is_dir()
        raise subprocess.TimeoutExpired("secret-path", 1)

    monkeypatch.setattr(claude.subprocess, "run", fail)
    result = claude.run()
    assert len(calls) == 1
    assert not calls[0].exists()
    assert result["error"] == "timeout"
    assert result["checks"]["cleanup"] is True
    assert result["checks"]["manual"] is None
    assert "secret-path" not in json.dumps(result)


@pytest.mark.host
@pytest.mark.skipif(
    os.environ.get("SKILL_ROUTER_HOST_TESTS") != "1", reason="requires opt-in host probes"
)
def test_installed_claude_receives_hook_and_expands_qualified_skill():
    result = claude.run()
    if result.get("status") == "not_installed":
        pytest.skip("Claude Code not installed")
    assert result["version"]
    assert all(result["checks"].values()), result
    assert result["observed"]["plain"]["bodies"] == []
    assert result["observed"]["manual"]["bodies"] == ["personal"]
    assert result["observed"]["qualified"]["bodies"] == ["extra"]
