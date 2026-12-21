import json
import tomllib
from pathlib import Path

import pytest

from skill_router import jev
from skill_router.cli import arguments
from skill_router.hooks import adapter
from skill_router.service import Router
from tests.test_service import custom, set_values, skill

QUERY = "pdf benchmark for Orion password=HIDDEN_MARKER"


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
    scores = {}

    def client(**kw):
        calls.append(kw)
        return {
            key: scores.get(value["instructions"]["skill"]["name"], 0.95)
            for key, value in kw["questions"].items()
        }

    original = jev.rerank
    monkeypatch.setattr(
        jev, "rerank", lambda *args, **kwargs: original(*args, client=client, **kwargs)
    )
    monkeypatch.setattr(jev, "_api_key", lambda: pytest.fail("unexpected lookup"))
    r.scores = scores
    return r, calls


def names(result):
    return [item["name"] for item in result["items"]]


@pytest.mark.parametrize("mode", ["local", "hybrid", "jev"])
@pytest.mark.parametrize("privacy", ["redacted", "full"])
def test_mode_and_privacy_combinations(remote, mode, privacy):
    r, calls = remote
    # An unfamiliar broad task keeps the top confidence below the hybrid threshold.
    result = r.recall(QUERY, role="replace", mode=mode, privacy=privacy)
    assert result["mode"] == mode and result["privacy"] == privacy
    assert result["requests"] == len(calls) == int(mode != "local")
    assert result["actual_mode"] == mode
    raw = json.dumps(calls)
    assert not any(
        s in raw
        for s in ["HIDDEN_MARKER", "private-directory", "custom:demo", "disabled", "Render a PDF"]
    )
    if calls:
        assert "Orion" in raw
        # Only the two eligible Versions are sent; disabled and manual-only skills never leave.
        assert set(calls[0]["questions"]) == {"s0", "s1"}
        assert ("snippet" in raw) == (privacy == "full")
    assert b"Orion" not in r.database.read_bytes()


def test_rerank_reorders_without_adding_or_removing_versions(remote):
    r, calls = remote
    local = r.recall(QUERY, mode="local")
    assert not calls and sorted(names(local)) == ["benchmark", "pdf"]
    first, second = names(local)
    r.scores.update({first: 0.2, second: 0.9})
    result = r.recall(QUERY, mode="jev", privacy="redacted")
    assert names(result) == [second, first] and len(calls) == 1
    assert {i["id"] for i in result["items"]} == {i["id"] for i in local["items"]}
    assert [(i["external"], i["confidence"]) for i in result["items"]] == [(0.9, 0.9), (0.2, 0.2)]
    assert result["actual_mode"] == "jev" and result["fallback"] is None
    assert result["requests"] == 1 and result["provider"]["error"] is None
    assert "external" not in local["items"][0]


def test_never_broaden_or_retry(remote, monkeypatch):
    r, calls = remote
    # Assist role never lets hybrid mode call out. Local mode never does either.
    assert r.recall("benchmark", mode="hybrid", privacy="redacted")["actual_mode"] == "local"
    assert r.recall("benchmark", mode="local", privacy="redacted")["requests"] == 0
    unauthorized = Router(r.database, r.project).recall("pdf", mode="jev", privacy="redacted")
    assert unauthorized["fallback"] == "external_not_authorized"
    assert unauthorized["actual_mode"] == "local" and unauthorized["requests"] == 0
    assert not calls
    original = jev.rerank
    count = []

    def timeout(*args, **kwargs):
        count.append(kwargs)
        return {**original(*args, **kwargs), "error": "timeout", "scores": {}}

    local = names(r.recall(QUERY, mode="local"))
    monkeypatch.setattr(jev, "rerank", timeout)
    result = r.recall(QUERY, mode="jev", privacy="redacted")
    assert result["actual_mode"] == "local" and result["fallback"] == "timeout"
    assert names(result) == local and "external" not in result["items"][0]
    assert result["provider"]["error"] == "timeout"
    assert len(count) == 1


def test_explicit_selection_never_calls_external(remote):
    r, calls = remote
    item = r.recall("pdf", mode="local")["items"][0]
    result = r.recall("pdf", mode="jev", privacy="redacted", explicit=item["id"])
    assert result["requests"] == 0 and result["actual_mode"] == "local" and not calls


def test_changed_candidate_blocks_request(remote):
    r, calls = remote
    skill(r.project / "private-directory", "pdf", "Changed")
    result = r.recall("pdf", mode="jev", privacy="full")
    assert not calls and result["fallback"] == "candidate_changed"
    assert result["actual_mode"] == "local" and result["requests"] == 0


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
        arguments(["recall", "pdf", "--allow-external"])
