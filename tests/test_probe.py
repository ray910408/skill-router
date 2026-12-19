import json

import pytest

from skill_router import cli
from skill_router.probes import CHECKS, cursor, probe


def test_cursor_cli_is_not_a_native_load(monkeypatch, capsys):
    monkeypatch.setattr(cursor.shutil, "which", lambda _: "cursor")
    calls = []

    def desktop(command, option, root):
        calls.append((command, option, root))
        return {"--version": "2.6.19\nrevision", "--help": "--add-mcp"}[option]

    monkeypatch.setattr(cursor, "_run_cli", desktop)
    assert cli.main(["probe", "--agent", "cursor"]) == 0
    (report,) = json.loads(capsys.readouterr().out)
    assert report["version"] == "2.6.19"
    assert report["checks"]["mcp_cli_flag"]
    assert report["checks"]["additional_context"] is None
    assert report["checks"]["selected_version"] is None
    assert report["checks"]["fixture"] and report["checks"]["cleanup"]
    assert not calls[0][2].exists()


def test_absent_host(monkeypatch):
    monkeypatch.setattr(cursor.shutil, "which", lambda _: None)
    assert probe("cursor")["checks"] == dict.fromkeys(CHECKS)


def test_no_dynamic_module_from_input():
    with pytest.raises(ValueError):
        probe("outside")


def test_partial_failure_is_reported_without_private_data(monkeypatch, capsys):
    def fail():
        raise RuntimeError("private path")

    monkeypatch.setattr(cursor, "run", fail)
    assert cli.main(["probe", "--agent", "cursor"]) == 1
    output = capsys.readouterr().out
    assert "private path" not in output
    assert json.loads(output)[0]["error"] == "RuntimeError"
