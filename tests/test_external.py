import json
import tomllib
from pathlib import Path

import pytest

from skill_router import jev
from skill_router.cli import arguments
from skill_router.hooks import adapter
from skill_router.service import Router
from tests.test_service import custom, set_values, skill


@pytest.fixture
def remote(tmp_path, monkeypatch):
    root = tmp_path / "private-directory"
    skill(root, "pdf", "Create a PDF", "", body="Personal instructions.\napi_key=HIDDEN_MARKER")
    skill(root, "benchmark", "Measure latency", body="Take a baseline.\nsecret=HIDDEN_MARKER")
    skill(root, "disabled", "Render a PDF", "enabled: false\n")
    skill(root, "hidden", "Create PDF", "disable-model-invocation: true\n")
    r = Router(tmp_path / "data.sqlite", tmp_path, allow_external=True)
    set_values(r, sources=[custom(root)], model="off")
    r.scan(only_custom=True)
    calls = []

    def client(**kw):
        calls.append(kw)
        return {key: 0.95 for key in kw["questions"]}

    original = jev.decide
    monkeypatch.setattr(
        jev, "decide", lambda *args, **kwargs: original(*args, client=client, **kwargs)
    )
    monkeypatch.setattr(jev, "_api_key", lambda: pytest.fail("unexpected lookup"))
    return r, calls


@pytest.mark.parametrize("mode", ["local", "hybrid", "jev"])
@pytest.mark.parametrize("privacy", ["minimal", "redacted", "full"])
def test_nine_combinations(remote, mode, privacy):
    r, calls = remote
    # A broad topic without a direct name or alias forces hybrid review.
    plan = r.route(
        "compare performance for Orion password=HIDDEN_MARKER", mode=mode, privacy=privacy
    )
    assert plan["mode"] == mode and plan["privacy"] == privacy
    assert plan["requests"] == len(calls) == int(mode != "local")
    assert plan["actual_mode"] == mode
    raw = json.dumps(calls)
    assert not any(
        s in raw
        for s in ["HIDDEN_MARKER", "private-directory", "custom:demo", "disabled", "Render a PDF"]
    )
    if calls:
        assert ("Orion" in raw) == (privacy != "minimal")
        assert "s2" not in calls[0]["questions"]
        assert ("snippet" in raw) == (privacy == "full")
    saved = r.route(plan_id=plan["plan_id"])
    assert saved["reused"] and saved["requests"] == 0 and len(calls) == int(mode != "local")
    assert b"Orion" not in r.database.read_bytes()


def test_never_broaden_or_retry(remote, monkeypatch):
    r, calls = remote
    assert r.route("benchmark", mode="hybrid")["actual_mode"] == "local"
    assert r.route("pdf", mode="jev", simulate=True)["fallback"] == "simulation"
    assert (
        Router(r.database, r.project).route("pdf", mode="jev")["fallback"]
        == "external_not_authorized"
    )
    assert not calls
    original = jev.decide
    assert r.route("benchmark, no PDF", mode="jev", privacy="redacted")["kind"] == "direct"
    assert "s1" not in calls[0]["questions"]
    count = []

    def timeout(*args, **kwargs):
        count.append(kwargs)
        answer = original(*args, **kwargs)
        return {**answer, "error": "timeout", "selected": []}

    monkeypatch.setattr(jev, "decide", timeout)
    result = r.route("benchmark", mode="jev")
    assert result["actual_mode"] == "local" and result["fallback"] == "timeout"
    assert result["steps"][0]["name"] == "benchmark"
    assert r.route(plan_id=result["plan_id"])["fallback"] == "timeout"
    assert len(count) == 1


def test_changed_candidate_blocks_request(remote):
    r, calls = remote
    skill(r.project / "private-directory", "pdf", "Changed")
    result = r.route("pdf", mode="jev", privacy="full")
    assert not calls and result["fallback"] == "candidate_changed"


def test_hook_and_mcp_never_both_authorized():
    r = Router(
        Path(".local/sample.sqlite"),
        Path.cwd(),
        allow_external=True,
        external_mode="jev",
        external_privacy="redacted",
    )
    plan = adapter(r)
    assert "--allow-external" in json.dumps(plan["hook"])
    assert "--allow-external" not in plan["mcp"]
    mcp = tomllib.loads(adapter(r, mcp_only=True)["mcp"])
    assert "--allow-external" in mcp["mcp_servers"]["skill_router"]["args"]
    with pytest.raises(SystemExit):
        arguments(["route", "pdf", "--allow-external"])
