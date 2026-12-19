import io
import json
import os
import tomllib
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from skill_router.probes import CHECKS, codex


def test_absent_cli(monkeypatch, tmp_path):
    monkeypatch.setattr(codex, "_executable", lambda: None)
    assert codex.run()["checks"] == dict.fromkeys(CHECKS)
    with pytest.raises(FileNotFoundError):
        codex.list_skills(tmp_path)


def test_isolated_environment_and_fixture(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "example-credential")
    monkeypatch.setenv("CODEX_HOME", "wrong-home")
    monkeypatch.setenv("OPENAI_BASE_URL", "wrong-host")
    env = codex._environment(tmp_path)
    assert env["HOME"] == env["USERPROFILE"] == str(tmp_path)
    assert env["CODEX_HOME"] == str(tmp_path / ".codex")
    assert not any("OPENAI" in key for key in env)
    cwd = tmp_path / "測試 project"
    paths = codex._fixture(tmp_path, cwd, 5678)
    config = tomllib.loads((tmp_path / ".codex/config.toml").read_text(encoding="utf-8"))
    assert config["model_provider"] == "fixture"
    assert config["model_providers"]["fixture"]["base_url"] == "http://127.0.0.1:5678/v1"
    assert config["projects"][str(cwd)]["trust_level"] == "trusted"
    assert paths["repo"].parent.name == paths["user"].parent.name
    assert paths["repo"].read_bytes() != paths["user"].read_bytes()


def test_probe_failure_cleans_temp_and_never_echoes_runtime_errors(monkeypatch):
    roots = []

    def fail(root, executable, report):
        roots.append(root)
        report["checks"]["catalog"] = True
        raise RuntimeError("sensitive details")

    monkeypatch.setattr(codex, "_executable", lambda: "codex")
    monkeypatch.setattr(codex, "_probe", fail)
    report = codex.run()
    assert report["checks"]["catalog"] and report["checks"]["cleanup"]
    assert report["checks"]["submit"] is None
    assert report["error"] == "RuntimeError"
    assert "sensitive" not in json.dumps(report)
    assert len(roots) == 1 and not roots[0].exists()


def test_inventory_retains_disabled_and_duplicate_entries(monkeypatch, tmp_path):
    rpc = Mock()
    rows = [
        {"name": "probe", "enabled": False, "scope": "user"},
        {"name": "probe", "enabled": True, "scope": "repo"},
    ]
    data = {"cwd": str(tmp_path), "skills": rows, "errors": []}
    rpc.call.return_value = {"data": [data]}
    monkeypatch.setattr(codex, "_executable", lambda: "codex")
    monkeypatch.setattr(codex, "_server", lambda *_: nullcontext((rpc, {})))
    assert codex.list_skills(tmp_path) == rows
    rpc.call.assert_called_once_with(
        "skills/list", cwds=[str(tmp_path.resolve())], forceReload=True
    )
    with pytest.raises(RuntimeError):
        codex.list_skills(tmp_path / "elsewhere")
    data["errors"].append({"message": "invalid profile"})
    with pytest.raises(RuntimeError):
        codex.list_skills(tmp_path)


def test_rpc_ignores_notifications_and_remote_requests():
    lines = [{"method": "status"}, {"id": 1, "method": "request"}, {"id": 1, "result": 42}]
    process = SimpleNamespace(
        stdin=io.BytesIO(), stdout=io.BytesIO(b"\n".join(json.dumps(x).encode() for x in lines))
    )
    rpc = codex._Rpc(process)
    assert rpc.call("example") == 42
    with pytest.raises(RuntimeError, match="closed"):
        rpc.call("example")


def test_external_hook_rejected_before_turn(tmp_path):
    rpc = Mock()
    rpc.call.return_value = {"data": [{"hooks": [{"sourcePath": str(tmp_path / "external")}]}]}
    with pytest.raises(RuntimeError, match="Unexpected hook"):
        codex._fixture_hook(rpc, tmp_path, tmp_path)


def test_requested_version_must_be_observed_in_skill_body():
    def message(role, text):
        return {"role": role, "content": [{"type": "input_text", "text": text}]}

    inputs = [message("user", "$router-probe " + codex._MARKER), message("developer", "repo")]
    assert codex._evidence(inputs) == {"bodies": [], "context": False}
    inputs += [message("developer", codex._MARKER), message("user", "FIXTURE_BODY_user")]
    assert codex._evidence(inputs) == {"bodies": ["user"], "context": True}


@pytest.mark.host
@pytest.mark.skipif(os.environ.get("SKILL_ROUTER_HOST_TESTS") != "1", reason="opt-in host probe")
def test_codex_loopback():
    if not codex._executable():
        pytest.skip("Codex CLI unavailable")
    report = codex.run()
    assert all(report["checks"].values()), report
    assert report["loaded"]["repo_path"] == ["repo"]
    assert report["loaded"]["user_path"] == ["user"]
