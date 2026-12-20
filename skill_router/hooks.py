"""Opt-in adapter descriptions and fail-open UserPromptSubmit handling."""

import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path


def _command(parts):
    if os.name == "nt":
        if any(re.search(r"[%&|<>^!$\x00-\x1f]", value) for value in parts):
            raise ValueError("use simple absolute paths for the Codex hook")
        return subprocess.list2cmdline(parts)
    return shlex.join(parts)


def adapter(router, *, mcp_only=False, admin=False):
    """Print merge fragments. Do not edit profiles, register trust, or override other hooks."""
    exe = str(Path(sys.executable).absolute())
    common = [
        "--project",
        str(router.project),
        "--db",
        str(router.database),
        "--agent",
        router.agent,
    ]
    for tool in sorted(router.tools):
        common.extend(["--tool", tool])
    base = ["-I", "-m", "skill_router"]
    external = []
    if router.allow_external:
        external = [
            "--allow-external",
            "--mode",
            router.external_mode,
            "--privacy",
            router.external_privacy,
        ]
    hook_enabled = not mcp_only and router.agent in ("codex", "claude")
    # Give at most one transport permission to bill a new submission.
    mcp_args = [*base, "mcp", *common, *([] if hook_enabled else external)]
    mcp = {"command": exe, "args": [*mcp_args, *(["--admin"] if admin else [])]}
    result = {"agent": router.agent, "mode": "mcp", "mcp": {"mcpServers": {"skill_router": mcp}}}
    if router.agent == "codex":
        result["mcp"] = (
            "[mcp_servers.skill_router]\ncommand = "
            + json.dumps(exe, ensure_ascii=False)
            + "\nargs = "
            + json.dumps(mcp["args"], ensure_ascii=False)
        )
    if hook_enabled:
        args = [*base, "hook", *common, *external]
        handler = {"type": "command", "timeout": 4}
        if router.agent == "claude":
            handler.update(command=exe, args=args)
        else:
            handler.update(command=_command([exe, *args]))
        result.update(mode="hook+mcp", hook={"hooks": {"UserPromptSubmit": [{"hooks": [handler]}]}})
    return result


def response(plan: dict) -> dict:
    if plan["kind"] == "none":
        return {}
    # Do not copy untrusted skill descriptions, names or prompt text into a developer message.
    key = plan["plan_id"]
    if not re.fullmatch(r"[a-f0-9]{32}", key):
        return {}
    context = (
        f"Skill Router suggests {len(plan['steps'])} step(s). "
        f'Call route_task with {{"plan_id":"{key}"}} only. '
        "Use read_skill at the relevant step if not already loaded. "
        "Respect the user's instructions and host permissions."
    )
    return {
        "hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": context}
    }


def run_hook(args, raw: bytes) -> dict:
    """Route in a bounded child. An invalid event, missing index or timeout never blocks submission."""
    if args.agent == "cursor":
        return {"continue": True}
    try:
        if len(raw) > 256 * 1024 or not args.db.is_file() or not 0.1 <= args.deadline <= 30:
            return {}
        event = json.loads(raw)
        if (
            event.get("hook_event_name") != "UserPromptSubmit"
            or Path(event["cwd"]).resolve() != args.project.resolve()
            or not isinstance(event["prompt"], str)
            or not 0 < len(event["prompt"].strip()) <= 8192
        ):
            return {}
        # Use an isolated interpreter with the installed package's parent as import root.
        # Pass the event via stdin, never as a process argument.
        child = [
            sys.executable,
            "-I",
            "-c",
            "import sys;sys.path.insert(0,sys.argv[1]);from skill_router.hooks import _worker;_worker()",
            str(Path(__file__).resolve().parent.parent),
        ]
        payload = json.dumps(
            {
                "prompt": event["prompt"],
                "project": str(args.project.resolve()),
                "db": str(args.db.resolve()),
                "agent": args.agent,
                "tools": args.tool,
                "mode": args.mode,
                "privacy": args.privacy,
                "allow_external": args.allow_external,
                "timeout": max(0.05, args.deadline - 0.45),
            }
        )
        completed = subprocess.run(
            child, input=payload.encode(), capture_output=True, check=True, timeout=args.deadline
        )
        return json.loads(completed.stdout)
    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        OSError,
        RuntimeError,
        subprocess.SubprocessError,
    ):
        return {}


def _worker():
    from .service import Router

    data = json.load(sys.stdin.buffer)
    router = Router(
        Path(data["db"]),
        Path(data["project"]),
        data["agent"],
        data["tools"],
        allow_external=data["allow_external"],
        external_mode=data["mode"],
        external_privacy=data["privacy"],
    )
    plan = router.route(data["prompt"], timeout=data["timeout"])
    print(json.dumps(response(plan)))
