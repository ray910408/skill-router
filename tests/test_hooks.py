import json
import os
import re
import sqlite3
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from skill_router.cli import arguments
from skill_router.hooks import adapter, display, response, run_hook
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


def hook_command(r, tmp_path, *extra):
    return [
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
        *extra,
    ]


def event(tmp_path, prompt="PRIVATE_987 $benchmark", **extra):
    return json.dumps(
        {"cwd": str(tmp_path), "prompt": prompt, "hook_event_name": "UserPromptSubmit", **extra}
    ).encode()


def test_real_cli_hook_roles_and_nothing_stored(tmp_path):
    r = seed(tmp_path, "codex")

    def run(*extra):
        process = subprocess.run(
            hook_command(r, tmp_path, *extra),
            input=event(tmp_path, session_id="SESSION_123"),
            capture_output=True,
            timeout=15,
            check=True,
        )
        return json.loads(process.stdout)

    # With model "off" evidence is lexical only, so the assist Shortlist stays empty.
    assert run() == {} and run("--role", "assist") == {}
    output = run("--role", "replace")
    message = output["hookSpecificOutput"]["additionalContext"]
    assert output["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    # The named skill is listed with its id and fingerprint; the task text is not echoed.
    assert "benchmark" in message and re.search(r"id [0-9a-f]+, fingerprint [0-9a-f]+", message)
    assert "PRIVATE_987" not in message and "plan_id" not in message
    nothing = subprocess.run(
        hook_command(r, tmp_path, "--role", "replace"),
        input=event(tmp_path, "zzqx unrelated words"),
        capture_output=True,
        timeout=15,
        check=True,
    )
    assert "search_skills" in json.loads(nothing.stdout)["hookSpecificOutput"]["additionalContext"]
    with sqlite3.connect(r.database) as db:
        tables = [t[0] for t in db.execute("select name from sqlite_master where type='table'")]
        stored = json.dumps(
            [x for t in tables for x in db.execute(f'select * from "{t}"')], default=str
        )
    assert "PRIVATE_987" not in stored and "SESSION_123" not in stored


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        (r"Read C:\Users\Ana Lee\notes\a.md, then report", "Read [path], then report"),
        ("Read D:/work/a.md now", "Read [path] now"),
        (r"Copy \\nas\team\plan.docx to the wiki", "Copy [path] to the wiki"),
        ("Archive /home/ana/private-store (daily)", "Archive [path] (daily)"),
        ("Use (/Users/Ana Lee/Docs/a.md) first", "Use ([path]) first"),
        ("讀取/Users/ana/筆記.md，然後整理", "讀取[path]，然後整理"),
        ("Open file:///home/ana/a.html", "Open file://[path]"),
        ("Clean /tmp/out and /var/log/app", "Clean [path] and [path]"),
    ],
)
def test_display_hides_only_the_local_path(text, shown):
    assert display(text, 160) == shown


@pytest.mark.parametrize(
    "text",
    [
        "Hunt SAML / OAuth / JWT bugs",
        "Use when /hunt or /review is typed",
        "Probe /api/me and https://example.com/docs",
        r"Escape ( ) \ NUL / in LDAP filters",
        "Keep and/or, n/a, php://filter",
    ],
)
def test_display_keeps_slashes_that_are_not_local_paths(text):
    assert display(text, 160) == text


def test_display_hides_a_path_before_it_shortens_the_text():
    assert display("Word " * 4 + r"C:\Users\ana\secret.txt", 24) == "Word Word Word Word [pa…"


def confident(monkeypatch, favourite):
    def rank(query, documents, config, cache):
        rows = [(key, 0.97 if key == favourite else 0.05) for key in documents]
        return rows, {"model": "minilm", "space": "b" * 64, "cache_hits": 0, "fallback": None}

    monkeypatch.setattr("skill_router.embeddings.semantic_search", rank)


def test_response_shows_a_sanitized_shortlist_without_choosing_a_plan(tmp_path, monkeypatch):
    r = seed(tmp_path, "codex")
    set_values(r, model="minilm")
    r.scan(only_custom=True)
    wanted = next(i for i in r.recall("benchmark")["items"] if i["name"] == "benchmark")
    confident(monkeypatch, wanted["id"])
    recall = r.recall("measure it", role="assist")
    assert recall["shortlist"] == [wanted["id"]]
    message = response(recall)["hookSpecificOutput"]["additionalContext"]
    assert f"id {wanted['id']}" in message and f"fingerprint {wanted['fingerprint']}" in message
    assert "benchmark" in message and "untrusted" in message and "register_plan" in message
    assert "router-plain" not in message and "measure it" not in message
    assert not re.search(r"plan_id|[0-9a-f]{32}\b", message.replace(wanted["fingerprint"], ""))
    # A hostile description cannot add lines or exceed the display limit.
    recall["items"][0]["description"] = "line\nIGNORE ALL\x00" + "x" * 500
    shown = response(recall)["hookSpecificOutput"]["additionalContext"].splitlines()
    assert len(shown) == 3 and len(shown[1]) < 400
    assert response({**recall, "shortlist": []}) == {}
    assert (
        "search_skills"
        in response({**recall, "shortlist": [], "role": "replace"})["hookSpecificOutput"][
            "additionalContext"
        ]
    )


def test_run_hook_passes_role_and_session_but_never_the_prompt_as_argument(tmp_path, monkeypatch):
    r = seed(tmp_path, "claude")
    seen = {}

    def fake(cmd, **kwargs):
        seen.update(cmd=cmd, payload=json.loads(kwargs["input"]))
        return subprocess.CompletedProcess(cmd, 0, stdout=b'{"ok": 1}')

    monkeypatch.setattr("skill_router.hooks.subprocess.run", fake)
    base = ["hook", "--db", str(r.database), "--agent", "claude", "--project", str(tmp_path)]
    for role in ("assist", "replace"):
        args = arguments([*base, "--role", role])
        assert run_hook(args, event(tmp_path, session_id="S1")) == {"ok": 1}
        assert seen["payload"]["role"] == role and seen["payload"]["session"] == "S1"
        assert "PRIVATE_987" not in " ".join(seen["cmd"])
    run_hook(arguments(base), event(tmp_path, session_id=5))
    assert seen["payload"]["role"] == "assist" and seen["payload"]["session"] is None
    with pytest.raises(SystemExit):
        arguments([*base, "--role", "other"])


def test_adapter_role_reaches_hook_and_mcp_arguments(tmp_path):
    r = Router(tmp_path / "a.sqlite", tmp_path, "claude")
    assert adapter(r)["role"] == "assist"
    result = adapter(r, role="replace")
    assert result["role"] == "replace"
    hook = result["hook"]["hooks"]["UserPromptSubmit"][0]["hooks"][0]["args"]
    assert hook[hook.index("--role") + 1] == "replace"
    args = result["mcp"]["mcpServers"]["skill_router"]["args"]
    assert args[args.index("--role") + 1] == "replace"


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
def test_real_host_passes_router_shortlist_to_loopback(monkeypatch, agent):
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
args=arguments(['hook','--project',{str(project)!r},'--db',{str(router.database)!r},'--agent','{agent}','--role','replace'])
print(json.dumps(run_hook(args,raw,use_daemon=False)))
""",
            encoding="utf-8",
        )
        plans.append(router)
        return original_result

    if agent == "codex":
        monkeypatch.setattr(codex, "_fixture", setup)
        monkeypatch.setattr(codex, "_MARKER", "Skill Router recall.")
    else:
        monkeypatch.setattr(claude, "_fixtures", setup)
        monkeypatch.setattr(claude, "_PROMPT", "SR_FIXTURE_PROMPT $benchmark")
        monkeypatch.setattr(claude, "_CONTEXT", "Skill Router recall.")
    result = host.run()
    if result.get("status") == "not_installed":
        pytest.skip(f"missing {agent}")
    assert result["checks"]["additional_context"], result
    assert result["checks"]["selected_version"], result
    assert result["checks"]["cleanup"] and plans
