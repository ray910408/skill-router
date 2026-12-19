import json
import logging
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from skill_router import jev


@pytest.fixture(autouse=True)
def no_credentials(monkeypatch):
    def blocked():
        pytest.fail("Unexpected key lookup")

    monkeypatch.setattr(jev, "_api_key", blocked)


def candidate(**changes):
    return {
        "id": "private-id",
        "name": "report-formatter",
        "description": "Create the requested PDF",
        "tags": ["pdf", "custom-private-tag", "document"],
        "snippet": "Keep line endings. Avoid page breaks.",
        "source": "private-source",
        "path": "private-path",
        **changes,
    }


def record(calls, **overrides):
    def client(**kwargs):
        calls.append(kwargs)
        return {name: overrides.get(name, 0.9) for name in kwargs["questions"]}

    return client


@pytest.mark.parametrize("privacy", ["minimal", "redacted", "full"])
def test_projection_by_privacy_and_sensitive_fields(privacy):
    calls = []
    task = (
        "Export PDF for North Hub. api_key=do-not-copy\n"
        "Send to someone@example.test or https://private.test/#do-not-copy\n"
        "Authorization: Bearer do-not-copy\n"
        "Contact +1 (800) 555-1234. 192.168.20.45\n"
        r"File C:\Private Person\do-not-copy"
    )
    row = candidate(
        description="PDF report\npassword='do-not-copy'\n/Users/Private Person/report",
        snippet="Keep line endings. Avoid page breaks.\nCookie: do-not-copy",
    )
    result = jev.decide(task, [row], privacy, client=record(calls))
    assert result["selected"] == [row["id"]]
    assert result["error"] is None
    assert result["requests"] == 1 and result["cost"] is None
    assert result["staged"] is False
    (payload,) = calls
    assert payload["model"] == jev.MODEL and 0 < payload["timeout"] <= 5
    raw = json.dumps(payload)
    for word in (
        "do-not-copy",
        "someone@",
        "example.test",
        "private.test",
        "555",
        "192.168",
        "Private Person",
        "custom-private-tag",
        "private-id",
        "private-path",
        "private-source",
    ):
        assert word not in raw
    profile = payload["questions"]["s0"]["instructions"]["skill"]
    if privacy == "minimal":
        assert profile == {"tags": ["document", "pdf"]}
        assert "North Hub" not in raw
        assert "request" not in payload["state"]
    else:
        assert profile["name"] == row["name"]
        assert "PDF report" in profile["description"]
        assert "North Hub" in payload["state"]["request"]
        assert "tags" not in profile
    assert ("Keep line endings." in raw) == (privacy == "full")
    assert ("snippet" in profile) == (privacy == "full")


def test_minimal_summary_preserves_order_negation_and_read_only():
    calls = []
    result = jev.decide(
        "先檢查網站，只回報，再壓測，不用 PDF",
        [candidate()],
        "minimal",
        client=record(calls, s0=0.01),
    )
    assert result["selected"] == []
    summary = calls[0]["state"]["request_summary"]
    assert summary["intent"] == ["read_only"]
    assert summary["topics"] == [
        {"topic": "Development/Testing/QA", "excluded": False},
        {"topic": "Development/Testing/Performance", "excluded": False},
        {"topic": "Documents/PDF", "excluded": True},
    ]


def test_unknown_tags_never_used_as_evidence_or_forwarded():
    calls = []
    rows = [candidate(tags=["private-topic"]), candidate(id="second")]
    result = jev.decide("export PDF", rows, "minimal", client=record(calls))
    assert result["selected"] == ["second"]
    assert set(calls[0]["questions"]) == {"needs", "staged", "s1"}
    assert "private-topic" not in json.dumps(calls)


def test_full_mode_scrubs_multiline_content_before_truncating():
    raw = "x " * 248 + ' key="first\nsecond"\ntrailing'
    calls = []
    jev.decide("make PDF", [candidate(snippet=raw)], "full", client=record(calls))
    snippet = calls[0]["questions"]["s0"]["instructions"]["skill"]["snippet"]
    assert "first" not in snippet and "second" not in snippet and "trailing" not in snippet
    assert len(snippet) <= 512


@pytest.mark.parametrize(
    "query,row,privacy",
    [
        ("private-task", candidate(), "minimal"),
        ("export PDF", candidate(tags=["confidential"]), "minimal"),
        ("secret: hidden", candidate(), "redacted"),
        ("export PDF", candidate(name="-----BEGIN PRIVATE KEY-----"), "redacted"),
        ("export PDF", candidate(snippet="api_key=\nprivate"), "full"),
    ],
)
def test_projection_failures_stop_before_any_key_lookup(query, row, privacy):
    result = jev.decide(query, [row], privacy)
    assert result["requests"] == 0 and result["error"] == "privacy_blocked"


def test_all_batches_validated_before_call(monkeypatch):
    monkeypatch.setattr(jev, "_MAX_BATCH_SKILLS", 1)
    first, second = candidate(), candidate(id="other", snippet="-----BEGIN PRIVATE KEY-----")
    result = jev.decide("export PDF", [first, second], "full")
    assert result["requests"] == 0 and result["error"] == "privacy_blocked"


@pytest.mark.parametrize(
    "value",
    [
        "sk-fake123",
        "ghp_example123",
        "token=hello",
        "bearer real",
        "金鑰是abc",
        "密碼：foo",
        "ACCESS_KEY_ID=abc",
        "Authorization: Basic abcd",
        "server://user:pw@db.example",
        "person@example.test",
        "p\u200bassword: Abc",
        "eyJabc.def.hyj",
        "verylongstringwithsecretinformation",
        "2001:db8:ffff::15",
    ],
)
def test_sensitive_markers_removed(value):
    assert value not in jev._text("export document " + value)
    assert "[hidden]" in jev._text("export document " + value)


@pytest.mark.parametrize(
    "rows,timeout",
    [
        ([candidate(), candidate()], 5),
        ([candidate(id=None)], 5),
        ([{}], 5),
        ([candidate()], float("inf")),
        ([candidate()], 0),
        ([candidate()], True),
    ],
)
def test_malformed_inputs_do_not_request(rows, timeout):
    result = jev.decide("task", rows, "full", timeout=timeout)
    assert result["error"] == "invalid_input" and not result["requests"]


def test_empty_or_unknown_privacy():
    assert jev.decide("task", [], "full")["selected"] == []
    assert jev.decide("task", [candidate()], "other")["error"] == "invalid_input"


def test_multiple_matches_preserve_order_and_no_vote_forces_selection():
    calls = []
    rows = [candidate(id=k) for k in ("b", "a", "c")]
    result = jev.decide("make pdf", rows, "full", client=record(calls, s0=0.8, s1=0.2, s2=0.99))
    assert result["selected"] == ["b", "c"] and result["staged"]
    assert len(calls) == 1 and set(calls[0]["questions"]) == {"needs", "staged", "s0", "s1", "s2"}
    assert all(item["type"] == "noul" for item in calls[0]["questions"].values())
    rejected = jev.decide("explain PDF", rows, "minimal", client=record([], needs=0.1))
    assert rejected["selected"] == [] and rejected["staged"] is False


def test_batching_does_not_resend_questions_and_honors_byte_limit():
    rows = [
        candidate(id=str(i), description="說明" * 350, snippet="範例" * 256) for i in range(130)
    ]
    calls = []
    result = jev.decide("export PDF", rows, "full", client=record(calls))
    assert result["selected"] == [row["id"] for row in rows]
    assert result["requests"] == len(calls) > 2
    assert all(jev._size(call) <= jev._MAX_BATCH_BYTES for call in calls)
    assert [k for call in calls for k in call["questions"]] == [
        "needs",
        "staged",
        *(f"s{i}" for i in range(130)),
    ]


def test_rejection_stops_before_later_batches(monkeypatch):
    monkeypatch.setattr(jev, "_MAX_BATCH_SKILLS", 1)
    calls = []
    result = jev.decide(
        "pdf", [candidate(), candidate(id="second")], "minimal", client=record(calls, needs=0.01)
    )
    assert result["requests"] == len(calls) == 1
    assert result["selected"] == [] and result["error"] is None


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {"needs": 1},
        {"bad": 0.9},
        {"needs": 1, "staged": 0, "s0": True},
        {"needs": 1, "staged": 0, "s0": float("nan")},
        {"needs": 1, "staged": 0, "s0": -1},
    ],
)
def test_invalid_answers_never_choose_skill(bad):
    result = jev.decide("make PDF", [candidate()], "full", client=lambda **kwargs: bad)
    assert result["selected"] == [] and result["error"] == "invalid_response"


@pytest.mark.parametrize("exc,error", [(TimeoutError, "timeout"), (RuntimeError, "unavailable")])
def test_error_never_retries_and_discards_partial_selection(monkeypatch, exc, error):
    monkeypatch.setattr(jev, "_MAX_BATCH_SKILLS", 1)
    client = Mock(side_effect=[{"needs": 1, "staged": 1, "s0": 1}, exc("sensitive remote message")])
    result = jev.decide("export PDF", [candidate(id=k) for k in "abc"], "full", client=client)
    assert result["requests"] == client.call_count == 2
    assert result["selected"] == [] and result["error"] == error
    assert "sensitive" not in json.dumps(result)


def test_elapsed_timeout_prevents_accepting_a_late_response(monkeypatch):
    clock = Mock(side_effect=[0.0, 0.1, 2.0])
    monkeypatch.setattr(jev, "time", SimpleNamespace(monotonic=clock))
    calls = []
    result = jev.decide("PDF", [candidate()], "minimal", client=record(calls), timeout=1)
    assert calls[0]["timeout"] == pytest.approx(0.9)
    assert result["selected"] == [] and result["error"] == "timeout"


def test_credential_and_optional_dependency_failures(monkeypatch):
    monkeypatch.setitem(sys.modules, "typesafe_sdk", None)
    for key, expected in [
        ("", "missing_key"),
        ("invalid sample", "invalid_key"),
        ("sample-key", "missing_sdk"),
        ("report-formatter", "privacy_blocked"),
    ]:
        monkeypatch.setattr(jev, "_api_key", Mock(return_value=key))
        result = jev.decide("make PDF", [candidate()], "redacted")
        assert result["error"] == expected and result["requests"] == 0


@pytest.mark.parametrize(
    "status,expected",
    [
        (200, None),
        (401, "invalid_key"),
        (408, "timeout"),
        (429, "rate_limited"),
        (504, "timeout"),
        (529, "unavailable"),
        (307, "unavailable"),
        (0, "timeout"),
    ],
)
def test_official_sdk_without_network(monkeypatch, caplog, status, expected):
    pytest.importorskip("typesafe_sdk")
    import httpx2

    calls = []

    def handler(request):
        calls.append(request)
        if not status:
            raise httpx2.ReadTimeout("remote-private")
        if status != 200:
            return httpx2.Response(
                status,
                headers={"Location": "https://not-sent.example"},
                json={"message": "remote-private"},
            )
        body = json.loads(request.content)
        return httpx2.Response(
            200,
            json={
                "model": jev.MODEL,
                "answers": {k: {"type": "noul", "noul": 0.99} for k in body["questions"]},
                "usage": {"input_tokens": 98, "output_tokens": 4},
            },
        )

    original = httpx2.Client

    def intercepted(**kwargs):
        assert kwargs == {"trust_env": False, "follow_redirects": False}
        return original(**kwargs, transport=httpx2.MockTransport(handler))

    monkeypatch.setattr(httpx2, "Client", intercepted)
    monkeypatch.setattr(jev, "_api_key", lambda: "synthetic-placeholder")
    caplog.set_level(logging.DEBUG)
    result = jev.decide("make PDF project-canary", [candidate()], "redacted")
    assert result["requests"] == len(calls) == 1
    assert result["error"] == expected
    assert str(calls[0].url) == "https://api.typesafe.ai/v1/systemone"
    assert "synthetic-placeholder" not in calls[0].content.decode()
    assert "project-canary" in calls[0].content.decode()
    for private in ("remote-private", "synthetic-placeholder", "project-canary"):
        assert private not in json.dumps(result)
        assert private not in caplog.text
    if status == 200:
        assert result["selected"] == ["private-id"]
        assert (result["input_tokens"], result["output_tokens"]) == (98, 4)
    else:
        assert result["selected"] == []
