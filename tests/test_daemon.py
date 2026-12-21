import json
import os
import shutil
import socket
import subprocess
import threading
import time
from argparse import Namespace
from contextlib import contextmanager
from pathlib import Path

import pytest

from skill_router import daemon
from skill_router.hooks import adapter, native_command, run_hook
from skill_router.service import Router

from .test_service import custom, set_values, skill


@pytest.fixture
def catalog(tmp_path):
    root = tmp_path / "skills"
    skill(root, "benchmark", "Measure performance")
    skill(root, "pdf", "Create PDF files")
    router = Router(tmp_path / "db.sqlite3", tmp_path)
    set_values(router, sources=[custom(root)], model="off")
    router.scan(only_custom=True)
    return router


@pytest.fixture
def running():
    thread = threading.Thread(target=daemon.main, args=([],), daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not (daemon.home() / "daemon.json").exists():
        assert time.monotonic() < deadline and thread.is_alive()
        time.sleep(0.02)
    yield thread
    try:
        daemon.call({"op": "stop"}, 2)
    except daemon.Unavailable:
        pass
    thread.join(5)
    assert not thread.is_alive()


def request(router, **extra):
    return {
        "db": str(router.database),
        "project": str(router.project),
        "agent": router.agent,
        "tools": [],
        **extra,
    }


def test_daemon_answers_recall_hook_and_status(catalog, running):
    direct = catalog.recall("Measure performance", role="replace")
    served = daemon.call(
        request(catalog, op="recall", query="Measure performance", role="replace"), 5
    )
    assert [i["id"] for i in served["items"]] == [i["id"] for i in direct["items"]]
    hook = daemon.call(request(catalog, op="hook", query="Measure performance", role="replace"), 5)
    assert "benchmark" in hook["hook"]["hookSpecificOutput"]["additionalContext"]
    daemon.call(request(catalog, op="heartbeat", session="mcp-1"), 5)
    status = daemon.call({"op": "status"}, 5)
    # Requests without a host session id share one anonymous Session.
    assert status["sessions"] == 2 and status["in_flight"] == 0
    with pytest.raises(RuntimeError):
        daemon.call(request(catalog, op="recall", query=""), 5)
    daemon.call(request(catalog, op="recall", query="PRIVATE_TASK_4471 measure"), 5)
    assert b"PRIVATE_TASK_4471" not in catalog.database.read_bytes()


def test_wrong_token_and_outdated_daemon_are_unavailable(catalog, running, monkeypatch):
    state = json.loads((daemon.home() / "daemon.json").read_text(encoding="utf-8"))
    with pytest.raises(daemon.Unavailable):
        daemon._exchange({**state, "token": "0" * 64}, {"op": "status"}, 5)
    monkeypatch.setattr(daemon, "version", lambda: "other")
    with pytest.raises(daemon.Unavailable, match="outdated"):
        daemon.call({"op": "status"}, 5)
    running.join(5)
    assert not running.is_alive()


def test_missing_state_is_unavailable():
    with pytest.raises(daemon.Unavailable):
        daemon.call({"op": "status"}, 1)


def test_idle_window_per_session_agent_and_in_flight(catalog):
    now = [0.0]
    server = daemon.Daemon(clock=lambda: now[0], idle_default=1)
    assert not server.idle()
    now[0] = 61
    assert server.idle()
    set_values(catalog, idle_minutes={"codex": 2, "claude": 1})
    server.touch(catalog, "a")
    claude = Router(catalog.database, catalog.project, "claude")
    server.touch(claude, "b")
    now[0] = 61 + 90
    assert not server.idle()  # the codex Session is within its 2-minute window
    now[0] = 61 + 121
    assert server.idle()
    with server.busy():
        assert not server.idle()
    with pytest.raises(ValueError):
        set_values(catalog, idle_minutes={"codex": 0})


def test_hook_uses_daemon_or_starts_it_and_recalls_lexically(
    catalog, private_daemon_state, monkeypatch
):
    monkeypatch.delenv("SKILL_ROUTER_DAEMON")
    args = Namespace(
        agent="codex",
        db=catalog.database,
        project=catalog.project,
        deadline=5.0,
        tool=[],
        mode=None,
        privacy=None,
        role="replace",
        allow_external=False,
    )
    event = {
        "hook_event_name": "UserPromptSubmit",
        "cwd": str(catalog.project),
        "prompt": "Measure performance",
        "session_id": "S1",
    }
    answer = run_hook(args, json.dumps(event).encode())
    assert "benchmark" in answer["hookSpecificOutput"]["additionalContext"]
    assert private_daemon_state and private_daemon_state[0]["session"] == "S1"
    assert "prompt" not in private_daemon_state[0]
    seen = []
    monkeypatch.setattr(
        daemon, "call", lambda req, timeout: seen.append(req) or {"hook": {"from": "daemon"}}
    )
    assert run_hook(args, json.dumps(event).encode()) == {"from": "daemon"}
    assert seen[0]["op"] == "hook" and seen[0]["session"] == "S1"


def test_replace_adapter_and_status_read_host_settings(tmp_path, monkeypatch):
    from skill_router.hooks import adapter, status

    home = tmp_path / "home"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    skill(home / ".claude" / "skills", "notes", "Take notes")
    router = Router(tmp_path / "db.sqlite3", tmp_path, "claude")
    router.scan()
    snippet = adapter(router, role="replace")["hide_native"]
    assert snippet["json"] == {"skillOverrides": {"notes": "user-invocable-only"}}
    before = status(router, "replace")
    assert before["native_visible"] == ["notes"] and not before["ok"]
    local = tmp_path / ".claude" / "settings.local.json"
    local.parent.mkdir()
    local.write_text(json.dumps(snippet["json"]), encoding="utf-8")
    assert status(router, "replace")["ok"] and status(router)["ok"]
    assert local.read_text(encoding="utf-8") == json.dumps(snippet["json"])

    codex = Router(tmp_path / "db.sqlite3", tmp_path, "codex")
    toml = adapter(codex, role="replace")["hide_native"]["toml"]
    assert not status(codex, "replace")["ok"]
    (home / ".codex").mkdir(parents=True, exist_ok=True)
    (home / ".codex" / "config.toml").write_text(toml, encoding="utf-8")
    result = status(codex, "replace")
    assert result["ok"] and result["include_instructions"] is False and result["daemon"] is None


def test_status_flags_registered_hooks_that_name_missing_files(tmp_path, monkeypatch):
    from skill_router.hooks import adapter, status

    home = tmp_path / "home"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    project = tmp_path / "project"
    project.mkdir()
    router = Router(tmp_path / "db.sqlite3", project, "claude")
    # An MCP-only setup registers no hook and stays valid.
    assert status(router)["hooks"] == [] and status(router)["ok"]

    client = tmp_path / "bin" / ("hook.exe" if os.name == "nt" else "hook")
    client.parent.mkdir()
    client.write_bytes(b"")
    client.chmod(0o755)
    (home / ".claude").mkdir(parents=True)
    snippet = adapter(router, native_hook=client)["hook"]
    (home / ".claude" / "settings.json").write_text(json.dumps(snippet), encoding="utf-8")
    [hook] = status(router)["hooks"]
    assert hook["client"] == "native" and hook["missing"] == [] and status(router)["ok"]
    # A user-level hook bound to another project is not this project's hook.
    assert status(Router(tmp_path / "db.sqlite3", tmp_path, "claude"))["hooks"] == []

    moved = str(client.resolve())
    client.unlink()
    result = status(router)
    assert result["hooks"][0]["missing"] == [moved] and not result["ok"]

    codex = Router(tmp_path / "db.sqlite3", project, "codex")
    (home / ".codex").mkdir()
    (home / ".codex" / "hooks.json").write_text(
        json.dumps(adapter(codex)["hook"]), encoding="utf-8"
    )
    [hook] = status(codex)["hooks"]
    assert hook["client"] == "python" and hook["missing"] == [] and status(codex)["ok"]


def test_mcp_recall_and_activity_use_the_daemon(catalog, private_daemon_state, monkeypatch):
    monkeypatch.delenv("SKILL_ROUTER_DAEMON")
    set_values(catalog, model="minilm")
    lexical = daemon.recall(catalog, "Measure performance", role="replace", session="mcp-1")
    assert private_daemon_state[0]["session"] == "mcp-1"
    assert lexical["model"] == "off" and lexical["items"][0]["name"] == "benchmark"
    thread = threading.Thread(target=daemon.main, args=([],), daemon=True)
    thread.start()
    while not (daemon.home() / "daemon.json").exists():
        time.sleep(0.02)
    try:
        set_values(catalog, model="off")
        served = daemon.recall(catalog, "Measure performance", role="replace", session="mcp-1")
        assert served["items"][0]["name"] == "benchmark"
        daemon.activity(catalog, "mcp-2")
        deadline = time.monotonic() + 5
        while daemon.call({"op": "status"}, 2)["sessions"] < 2:
            assert time.monotonic() < deadline
            time.sleep(0.02)
    finally:
        daemon.call({"op": "stop"}, 2)
        thread.join(5)


def test_client_sends_nothing_but_a_nonce_to_an_impostor():
    received = []
    server = socket.create_server(("127.0.0.1", 0))

    def impostor():
        conn, _ = server.accept()
        with conn:
            received.append(conn.recv(65536))
            conn.sendall(b'{"proof": "forged"}\n')
            conn.settimeout(1)
            try:
                received.append(conn.recv(65536))
            except OSError:
                pass

    thread = threading.Thread(target=impostor, daemon=True)
    thread.start()
    state = {"port": server.getsockname()[1], "token": "SECRET_TOKEN", "version": daemon.version()}
    (daemon.home() / "daemon.json").write_text(json.dumps(state), encoding="utf-8")
    with pytest.raises(daemon.Unavailable, match="unverified"):
        daemon.call({"op": "recall", "query": "PRIVATE_TASK"}, 2)
    thread.join(3)
    server.close()
    sent = b"".join(received)
    assert b"nonce" in sent and b"SECRET_TOKEN" not in sent and b"PRIVATE_TASK" not in sent


@pytest.fixture(scope="module")
def native(tmp_path_factory):
    go = shutil.which("go")
    if not go:
        # CI sets this so that a missing compiler cannot silently skip the native contract.
        if os.environ.get("SKILL_ROUTER_REQUIRE_NATIVE") == "1":
            pytest.fail("SKILL_ROUTER_REQUIRE_NATIVE=1 but no Go compiler is on PATH")
        pytest.skip("optional Go compiler unavailable")
    target = tmp_path_factory.mktemp("native") / ("hook.exe" if os.name == "nt" else "hook")
    source = Path(__file__).resolve().parents[1] / "native" / "hook.go"
    subprocess.run(
        [go, "build", "-trimpath", "-o", str(target), str(source)],
        env={**os.environ, "GOTOOLCHAIN": "local", "GOPROXY": "off"},
        timeout=120,
        check=True,
    )
    return target


def invoke(command, event, *, cwd=None):
    raw = event if isinstance(event, bytes) else json.dumps(event).encode()
    result = subprocess.run(
        command, input=raw, capture_output=True, timeout=10, check=True, cwd=cwd
    )
    assert not result.stderr
    return json.loads(result.stdout)


def native_event(project, **extra):
    return {
        "hook_event_name": "UserPromptSubmit",
        "cwd": str(project),
        "prompt": "test query",
        **extra,
    }


@contextmanager
def fake_daemon():
    """Prove the token like the daemon, record one request, then close without a reply."""
    seen = []
    with socket.create_server(("127.0.0.1", 0)) as server:
        server.settimeout(4)
        state = {
            "port": server.getsockname()[1],
            "token": "test-token",
            "version": daemon.version(),
        }
        daemon.home().mkdir(parents=True, exist_ok=True)
        (daemon.home() / "daemon.json").write_text(json.dumps(state), encoding="utf-8")

        def drop():
            try:
                conn, _ = server.accept()
            except TimeoutError:
                return
            with conn:
                conn.settimeout(3)
                nonce = json.loads(daemon._read_line(conn, time.monotonic() + 3))["nonce"]
                proof = daemon._proof(state["token"], nonce)
                conn.sendall(json.dumps({"proof": proof}).encode() + b"\n")
                seen.append(json.loads(daemon._read_line(conn, time.monotonic() + 3)))
            # Any retry will connect here before the client can exit.
            server.settimeout(1)
            try:
                extra, _ = server.accept()
            except TimeoutError:
                return
            extra.close()
            seen.append("retried")

        thread = threading.Thread(target=drop, daemon=True)
        thread.start()
        yield seen
        thread.join(6)
        assert not thread.is_alive()


def native_ops(seen):
    # Python's fallback sends "hook". Only the native client sends "hook_event", and only
    # after its copies of daemon.home() and daemon.version() matched the Python ones.
    return [request if request == "retried" else request.get("op") for request in seen]


def test_native_client_obeys_the_same_contract(native, catalog, running, monkeypatch):
    monkeypatch.delenv("SKILL_ROUTER_DAEMON")
    router = Router(catalog.database, catalog.project, "claude", ["tool one", "tool-two"])
    config = adapter(router, native_hook=native, role="replace")
    spec = config["hook"]["hooks"]["UserPromptSubmit"][0]["hooks"][0]
    command = [spec["command"], *spec["args"]]
    assert command[0] == str(native) and "tool one" in command
    assert config["mcp"] == adapter(router, role="replace")["mcp"]
    event = {
        "hook_event_name": "UserPromptSubmit",
        "prompt": "Measure performance 多語",
        "cwd": str(router.project),
        "session_id": "同一個 session",
    }
    wanted = daemon.call(request(router, op="hook", query=event["prompt"], role="replace"), 5)
    assert invoke(command, event) == wanted["hook"] != {}
    assert invoke(command, {**event, "cwd": str(router.project.parent)}) == {}
    assert invoke(command, {**event, "hook_event_name": "Stop"}) == {}
    assert invoke(command, b"not-json") == {}
    assert invoke(command, b" " * (256 * 1024) + b"{}") == {}
    status = daemon.call({"op": "status"}, 5)
    assert status["native_events"] == 1 and status["sessions"] == 2
    monkeypatch.setenv("SKILL_ROUTER_DAEMON", "off")
    assert invoke(command, event) == wanted["hook"]
    assert daemon.call({"op": "status"}, 5)["native_events"] == 1


def test_native_relative_cwd_belongs_to_the_submitting_client(
    native, catalog, running, monkeypatch
):
    monkeypatch.delenv("SKILL_ROUTER_DAEMON")
    monkeypatch.chdir(catalog.project)
    flags = ["--project", str(catalog.project), "--db", str(catalog.database), "--role", "replace"]
    command = native_command(native, flags)
    event = native_event(".", prompt="Measure performance", client_cwd=str(catalog.project))
    # An event field cannot claim the daemon's cwd on behalf of another client.
    assert invoke(command, event, cwd=catalog.project.parent) == {}
    # Old native clients lack a trustworthy client cwd.
    assert daemon.call({"op": "hook_event", "flags": flags, "event": native_event(".")}, 5) == {
        "hook": {}
    }
    assert daemon.call({"op": "status"}, 5)["native_events"] == 0
    monkeypatch.chdir(catalog.project.parent)
    answer = invoke(command, event, cwd=catalog.project)
    assert "benchmark" in answer["hookSpecificOutput"]["additionalContext"]
    assert daemon.call({"op": "status"}, 5)["native_events"] == 1


def test_native_client_never_replays_after_a_lost_reply(native, catalog, monkeypatch):
    monkeypatch.delenv("SKILL_ROUTER_DAEMON")
    flags = ["--project", str(catalog.project), "--db", str(catalog.database)]
    event = native_event(catalog.project, unrelated="never forward this")
    with fake_daemon() as seen:
        assert invoke(native_command(native, flags), event) == {}
    assert native_ops(seen)[:1] == ["hook_event"], (
        "the native client ignored daemon.json: keep version() in native/hook.go "
        "in sync with daemon.version()"
    )
    assert native_ops(seen) == ["hook_event"]
    assert seen[0]["event"]["prompt"] == "test query" and "unrelated" not in seen[0]["event"]


@pytest.mark.parametrize("setting", ["~/state", "~", None])
def test_native_client_finds_the_state_directory_like_python(
    native, catalog, monkeypatch, tmp_path, setting
):
    monkeypatch.delenv("SKILL_ROUTER_DAEMON")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    if setting is None:
        monkeypatch.delenv("SKILL_ROUTER_STATE")
    else:
        monkeypatch.setenv("SKILL_ROUTER_STATE", setting)
    wanted = {"~/state": home / "state", "~": home, None: home / ".skill-router"}[setting]
    assert daemon.home() == wanted
    flags = ["--project", str(catalog.project), "--db", str(catalog.database)]
    with fake_daemon() as seen:
        assert invoke(native_command(native, flags), native_event(catalog.project)) == {}
    assert native_ops(seen) == ["hook_event"]


def hook_cases(router):
    """One case matches the direct Recall and one is given a stale expected digest."""
    from skill_router.hooks import response
    from skill_router.store import digest

    cases = [
        {"id": "same", "query": "Measure performance"},
        {"id": "changed", "query": "Create PDF files"},
    ]
    same = router.recall(cases[0]["query"], model="off", timeout=20, role="replace")
    # The benchmark sets the model itself, as evaluate() does from the default.
    set_values(router, model=None)
    return cases, [digest(response(same)), "stale"]


def test_hook_benchmark_counts_mismatches_instead_of_aborting(catalog, monkeypatch):
    from skill_router.benchmark import _hook_latency

    monkeypatch.delenv("SKILL_ROUTER_DAEMON")
    cases, expected = hook_cases(catalog)
    result = _hook_latency(catalog, "off", cases, 4, "replace", expected, None)
    assert result["client"] == "python" and result["samples"] == 4
    assert result["mismatches"] == 2 and result["mismatched_cases"] == ["changed"]
    assert result["native_fallbacks"] is None


def test_hook_benchmark_counts_native_fallbacks(native, catalog, monkeypatch):
    from skill_router.benchmark import _hook_latency

    monkeypatch.delenv("SKILL_ROUTER_DAEMON")
    cases, expected = hook_cases(catalog)
    result = _hook_latency(catalog, "off", cases, 4, "replace", expected, native)
    assert result["client"] == "native" and result["samples"] == 4
    assert result["mismatches"] == 2 and result["native_fallbacks"] == 0
