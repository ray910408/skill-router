"""Codex app-server probe with a disposable profile and loopback Responses endpoint."""

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

from . import CHECKS

_COMMAND = "python -I fixture_hook.py"
_NAME = "router-probe"
_SINGLE = "router-plain"
_MARKER = "ROUTER_FIXTURE_PROMPT_CONTEXT"
_FIXTURE_HOOK = f"""import json, pathlib, sys
event = json.load(sys.stdin)
if event["hook_event_name"] == "UserPromptSubmit":
    pathlib.Path("received").write_text(event["prompt"], encoding="utf-8")
    print(json.dumps({{"hookSpecificOutput": {{
        "hookEventName": "UserPromptSubmit",
        "additionalContext": "{_MARKER}"
    }}}}))
"""


def _executable() -> str | None:
    # Use the native Windows executable. Shell wrappers can orphan child processes on timeout.
    path = shutil.which("codex")
    if not path or os.name != "nt" or path.lower().endswith(".exe"):
        return path
    package = Path(path).parent / "node_modules/@openai/codex"
    native = list(package.glob("node_modules/@openai/codex-win32-*/vendor/*/*/codex.exe"))
    return str(native[0]) if len(native) == 1 else None


class _Rpc:
    """Serial calls with a wall-clock limit even when the server streams notifications."""

    def __init__(self, process):
        self.process = process
        self.inbox = queue.Queue()
        self.serial = 0
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        try:
            for line in self.process.stdout:
                self.inbox.put(json.loads(line))
        except (ValueError, OSError):
            pass
        finally:
            self.inbox.put(None)

    def wait(self, matches):
        deadline = time.monotonic() + 15
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                message = self.inbox.get(timeout=remaining)
            except queue.Empty:
                break
            if not isinstance(message, dict):
                raise RuntimeError("Codex closed its stream")
            if matches(message):
                if "error" in message:
                    raise RuntimeError("Codex rejected an RPC")
                return message
        raise TimeoutError("Codex RPC timed out")

    def call(self, method, **params):
        self.serial += 1
        msg = {"method": method, "params": params}
        if method != "initialized":
            msg["id"] = self.serial
        self.process.stdin.write(json.dumps(msg).encode() + b"\n")
        self.process.stdin.flush()
        if "id" in msg:
            reply = self.wait(lambda m: m.get("id") == self.serial and "method" not in m)
            return reply["result"]


@contextmanager
def _server(executable, cwd, env=None):
    with subprocess.Popen(
        [executable, "app-server", "--stdio"],
        cwd=cwd,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as process:
        rpc = _Rpc(process)
        try:
            info = rpc.call(
                "initialize",
                clientInfo={"name": "skill-router", "version": "0.1.0"},
                capabilities={"experimentalApi": True},
            )
            if env and Path(info["codexHome"]).resolve() != Path(env["CODEX_HOME"]).resolve():
                raise RuntimeError("Unexpected profile")
            rpc.call("initialized")
            yield rpc, info
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
            rpc.reader.join(timeout=1)


def _catalog(rpc, cwd):
    data = rpc.call("skills/list", cwds=[str(cwd)], forceReload=True)["data"]
    if len(data) != 1 or Path(data[0]["cwd"]).resolve() != cwd.resolve() or data[0].get("errors"):
        raise RuntimeError("Incomplete Codex inventory")
    return data[0]["skills"]


def list_skills(cwd: Path) -> list[dict]:
    """Explicit live inventory of one workspace, retaining disabled entries and native metadata."""
    if not (executable := _executable()):
        raise FileNotFoundError("Codex unavailable")
    with _server(executable, cwd.resolve()) as (rpc, _):
        return _catalog(rpc, cwd.resolve())


def _environment(root):
    keep = {"SYSTEMROOT", "SYSTEMDRIVE", "COMSPEC", "PATHEXT", "WINDIR"}
    env = {key: val for key, val in os.environ.items() if key.upper() in keep}
    for key in (
        "USERPROFILE",
        "HOME",
        "TMP",
        "TEMP",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMDATA",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_CACHE_HOME",
    ):
        env[key] = str(root)
    env["CODEX_HOME"] = str(root / ".codex")
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        env[key] = "http://127.0.0.1:1"
    env["NO_PROXY"] = "127.0.0.1,localhost"
    return env


def _fixture(root, cwd, port):
    home = root / ".codex"
    cwd.mkdir()
    (cwd / ".git").mkdir()
    skills = {}
    for key, folder, name in (
        ("repo", cwd / ".agents", _NAME),
        ("user", home, _NAME),
        ("single", home, _SINGLE),
    ):
        path = folder / "skills" / name / "SKILL.md"
        path.parent.mkdir(parents=True)
        path.write_text(
            f"---\nname: {name}\ndescription: {key} test skill\n---\nFIXTURE_BODY_{key}\n",
            encoding="utf-8",
        )
        skills[key] = path
    (cwd / "fixture_hook.py").write_text(_FIXTURE_HOOK, encoding="utf-8")
    hook = {"type": "command", "command": _COMMAND, "timeout": 5}
    (home / "hooks.json").write_text(
        json.dumps({"hooks": {"UserPromptSubmit": [{"hooks": [hook]}]}}), encoding="utf-8"
    )
    (home / "config.toml").write_text(
        f"""model_provider = "fixture"
model = "gpt-5.1"
check_for_update_on_startup = false
web_search = "disabled"
cli_auth_credentials_store = "file"
[projects.{json.dumps(str(cwd), ensure_ascii=False)}]
trust_level = "trusted"
[model_providers.fixture]
name = "fixture"
base_url = "http://127.0.0.1:{port}/v1"
wire_api = "responses"
request_max_retries = 0
stream_max_retries = 0
[features]
apps = false
plugins = false
shell_snapshot = false
[analytics]
enabled = false
[feedback]
enabled = false
""",
        encoding="utf-8",
    )
    return skills


def _fixture_hook(rpc, cwd, home):
    (group,) = rpc.call("hooks/list", cwds=[str(cwd)])["data"]
    (hook,) = group["hooks"]
    if (
        Path(hook["sourcePath"]).resolve() != home / "hooks.json"
        or hook["command"] != _COMMAND
        or hook["eventName"] != "userPromptSubmit"
        or not hook["enabled"]
    ):
        raise RuntimeError("Unexpected hook")
    return hook


def _evidence(items):
    def content(role):
        return "\n".join(
            block["text"]
            for item in items
            if item.get("role") == role
            for block in item.get("content", [])
            if block.get("type") == "input_text"
        )

    return {
        "context": _MARKER in content("developer"),
        "bodies": re.findall(r"FIXTURE_BODY_(repo|user|single)\b", content("user")),
    }


@contextmanager
def _responses():
    observed = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            if self.path != "/v1/responses" or not 0 < length <= 2**22:
                self.send_error(400)
                return
            body = json.loads(self.rfile.read(length))
            observed.append(_evidence(body["input"]))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            reply = {
                "type": "message",
                "id": "msg_1",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "ok"}],
            }
            for event in (
                {"type": "response.created", "response": {"id": "resp_1"}},
                {"type": "response.output_item.done", "item": reply},
                {"type": "response.completed", "response": {"id": "resp_1", "status": "completed"}},
            ):
                self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield server.server_port, observed
        finally:
            server.shutdown()
            thread.join()


def _turn(rpc, cwd, name, path=None):
    thread = rpc.call(
        "thread/start",
        cwd=str(cwd),
        approvalPolicy="never",
        sandbox="read-only",
        ephemeral=True,
        modelProvider="fixture",
    )
    if thread["modelProvider"] != "fixture":
        raise RuntimeError("Unexpected provider")
    prompt = "Please use $" + name + "."
    inputs = [{"type": "text", "text": prompt}]
    if path is not None:
        inputs.append({"type": "skill", "name": name, "path": str(path)})
    seen = cwd / "received"
    seen.unlink(missing_ok=True)
    thread_id = thread["thread"]["id"]
    rpc.call("turn/start", threadId=thread_id, input=inputs)
    msg = rpc.wait(
        lambda m: m.get("method") == "turn/completed" and m["params"]["threadId"] == thread_id
    )
    if msg["params"]["turn"]["status"] != "completed":
        raise RuntimeError("Fixture turn failed")
    return seen.exists() and seen.read_text(encoding="utf-8") == prompt


def _probe(root, executable, report):
    home, cwd = root / ".codex", root / "test project"
    env = _environment(root)
    checks = report["checks"]
    with _responses() as (port, observations):
        skills = _fixture(root, cwd, port)
        with _server(executable, cwd, env) as (rpc, info):
            if match := re.match(r"skill-router/([0-9.]+)", info["userAgent"]):
                report["version"] = match[1]
            catalog = _catalog(rpc, cwd)
            if any(not Path(s["path"]).resolve().is_relative_to(root) for s in catalog):
                raise RuntimeError("Unexpected skill source")
            checks["catalog"] = {
                Path(s["path"]) for s in catalog if s["name"] in {_NAME, _SINGLE} and s["enabled"]
            } == set(skills.values())
            hook = _fixture_hook(rpc, cwd, home)
        # Trust only the exact fixture hook in its disposable profile.
        with (home / "config.toml").open("a", encoding="utf-8") as config:
            config.write(
                f"\n[hooks.state.{json.dumps(hook['key'], ensure_ascii=False)}]\n"
                f"trusted_hash = {json.dumps(hook['currentHash'])}\n"
            )
        with _server(executable, cwd, env) as (rpc, _):
            if _fixture_hook(rpc, cwd, home)["trustStatus"] != "trusted":
                raise RuntimeError("Fixture hook not trusted")
            prompts = [_turn(rpc, cwd, _SINGLE), _turn(rpc, cwd, _NAME)]
            prompts.extend(_turn(rpc, cwd, _NAME, skills[k]) for k in ("repo", "user"))
        if len(observations) != 4:
            raise RuntimeError("Unexpected response count")
        single, duplicate, repo, user = (x["bodies"] for x in observations)
        checks.update(
            submit=all(prompts),
            additional_context=all(x["context"] for x in observations),
            manual=single == ["single"],
            selected_version=repo == ["repo"] and user == ["user"],
        )
        report["loaded"] = {
            "unique_name": single,
            "duplicate_name": duplicate,
            "repo_path": repo,
            "user_path": user,
        }


def run() -> dict:
    """Measure actual pre-model input without starting a paid or authenticated session."""
    report = {"version": None, "checks": dict.fromkeys(CHECKS), "method": "app-server + loopback"}
    if not (executable := _executable()):
        return {**report, "status": "not_installed"}
    with TemporaryDirectory(prefix="router-codex-") as directory:
        root = Path(directory).resolve()
        try:
            _probe(root, executable, report)
        except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as exc:
            report["error"] = type(exc).__name__
    report["checks"]["cleanup"] = not root.exists()
    report["status"] = "observed" if "error" not in report else "incomplete"
    return report
