"""Probe Claude Code with disposable skills and a loopback-only Messages fixture."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import CHECKS

_NAME = "sr-p0-twin"
_SOURCES = ("personal", "project", "extra")
_PROMPT = "SR_FIXTURE_PROMPT"
_CONTEXT = "SR_FIXTURE_CONTEXT"
_HOOK = f"""import json, sys
event = json.load(sys.stdin)
if event.get('hook_event_name') == 'UserPromptSubmit' and '{_PROMPT}' in event.get('prompt', ''):
    print(json.dumps({{'hookSpecificOutput': {{
        'hookEventName': 'UserPromptSubmit', 'additionalContext': '{_CONTEXT}'
    }}}}))
"""


def _environment(root: Path, url: str) -> dict[str, str]:
    # Avoid inheriting provider keys, user settings, custom endpoints or cloud profiles.
    allow = (
        "SYSTEMROOT",
        "PATH",
        "WINDIR",
        "COMSPEC",
        "PATHEXT",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
    )
    env = {key: os.environ[key] for key in allow if key in os.environ}
    home = root / "personal"
    env.update(
        HOME=str(home),
        USERPROFILE=str(home),
        APPDATA=str(home),
        LOCALAPPDATA=str(home),
        TMP=str(root),
        TEMP=str(root),
        TMPDIR=str(root),
        XDG_CONFIG_HOME=str(home),
        XDG_CACHE_HOME=str(home / "cache"),
        CLAUDE_CONFIG_DIR=str(home / ".claude"),
        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
        DISABLE_AUTOUPDATER="1",
        DISABLE_TELEMETRY="1",
        ANTHROPIC_BASE_URL=url,
        ANTHROPIC_API_KEY="sk-ant-TEST-FIXTURE",
        NO_PROXY="127.0.0.1,localhost",
        HTTP_PROXY="http://127.0.0.1:1",
        HTTPS_PROXY="http://127.0.0.1:1",
    )
    return env


def _fixtures(root: Path) -> Path:
    for source in _SOURCES:
        skill = root / source / ".claude" / "skills" / _NAME / "SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text(
            f"---\nname: {_NAME}\ndescription: SR_DESC_{source}\n---\nSR_BODY_{source}\n",
            encoding="utf-8",
        )
    hook = root / "event.py"
    hook.write_text(_HOOK, encoding="utf-8")
    handler = {"type": "command", "command": sys.executable, "args": ["-I", str(hook)]}
    config = root / "settings.json"
    config.write_text(
        json.dumps({"hooks": {"UserPromptSubmit": [{"hooks": [handler]}]}}), encoding="utf-8"
    )
    return config


def _observation(payload: dict) -> dict:
    """Retain marker evidence only. Never persist the request, auth or filesystem paths."""
    messages = json.dumps(payload.get("messages", []))
    catalog = json.dumps(payload)
    return {
        "submitted": _PROMPT in messages,
        "context": _CONTEXT in messages,
        "descriptions": [source for source in _SOURCES if f"SR_DESC_{source}" in catalog],
        "bodies": [source for source in _SOURCES if f"SR_BODY_{source}" in messages],
    }


def _stream() -> bytes:
    message = {
        "id": "msg_fixture",
        "type": "message",
        "role": "assistant",
        "model": "claude-sonnet-4-6",
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {"input_tokens": 20, "output_tokens": 1},
    }
    events = [
        ("message_start", {"message": message}),
        ("content_block_start", {"index": 0, "content_block": {"type": "text", "text": ""}}),
        ("content_block_delta", {"index": 0, "delta": {"type": "text_delta", "text": "probe_ok"}}),
        ("content_block_stop", {"index": 0}),
        (
            "message_delta",
            {
                "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                "usage": {"output_tokens": 2},
            },
        ),
        ("message_stop", {}),
    ]
    return "".join(
        f"event: {event}\ndata: {json.dumps({'type': event, **data})}\n\n" for event, data in events
    ).encode()


class _Messages(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.path.partition("?")[0] != "/v1/messages":
            self.send_error(404)
            return
        size = int(self.headers.get("Content-Length", 0))
        if not 0 < size <= 4_000_000:
            self.send_error(413)
            return
        payload = json.loads(self.rfile.read(size))
        self.server.observations.append(_observation(payload))
        response = _stream()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)


def _checks(observed: dict) -> dict:
    plain = observed.get("plain", {})
    catalog = plain.get("descriptions", [])
    return {
        "catalog": set(catalog) == {"personal", "extra"} and not plain.get("bodies"),
        "submit": plain.get("submitted"),
        "additional_context": plain.get("context"),
        "manual": observed.get("manual", {}).get("bodies") == ["personal"],
        "selected_version": observed.get("qualified", {}).get("bodies") == ["extra"],
    }


def _probe(root: Path, executable: str, server: ThreadingHTTPServer, report: dict) -> None:
    config = _fixtures(root)
    env = _environment(root, f"http://127.0.0.1:{server.server_port}")

    def cli(*args: str):
        return subprocess.run(
            [executable, *args],
            cwd=root / "project",
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=25,
            check=True,
        ).stdout.decode("utf-8", errors="replace")

    match = re.match(r"\d+\.\d+\.\d+", cli("--version"))
    report["version"] = match.group() if match else None
    observed = report["observed"]
    for case, prefix in (
        ("plain", ""),
        ("manual", f"/{_NAME} "),
        ("qualified", f"/extra:{_NAME} "),
    ):
        server.observations = []
        cli(
            "-p",
            prefix + _PROMPT,
            "--add-dir",
            str(root / "extra"),
            "--settings",
            str(config),
            "--setting-sources",
            "user,project",
            "--strict-mcp-config",
            "--tools",
            "Skill",
            "--no-session-persistence",
            "--model",
            "claude-sonnet-4-6",
            "--output-format",
            "json",
        )
        evidence = [row for row in server.observations if row["submitted"]]
        if len(evidence) != 1:
            report["error"] = f"{case}_request_count"
            return
        observed[case] = evidence[0]
    report["checks"].update(_checks(observed))


def run() -> dict:
    """Exercise the real CLI, not a live model. Remove the entire isolated profile on exit."""
    report = {
        "version": None,
        "checks": dict.fromkeys(CHECKS),
        "observed": {},
        "transport": "loopback_messages_fixture",
    }
    executable = shutil.which("claude")
    if not executable:
        report["status"] = "not_installed"
        return report
    root = None
    try:
        with tempfile.TemporaryDirectory(prefix="sr-claude-") as folder:
            root = Path(folder)
            with ThreadingHTTPServer(("127.0.0.1", 0), _Messages) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    _probe(root, executable, server, report)
                finally:
                    server.shutdown()
                    thread.join()
    except subprocess.TimeoutExpired:
        report["error"] = "timeout"
    except subprocess.CalledProcessError as exc:
        report["error"] = f"exit_{exc.returncode}"
    except OSError:
        report["error"] = "io_error"
    finally:
        if root is not None:
            report["checks"]["cleanup"] = not root.exists()
    report["status"] = "failed" if "error" in report else "cli_loopback"
    if report["checks"]["additional_context"]:
        report["recommended"] = "hook_and_mcp"
    return report
