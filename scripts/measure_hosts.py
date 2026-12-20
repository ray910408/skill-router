"""Measure first-request JSON bytes in real, disposable CLI sessions against loopback."""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path

from skill_router.benchmark import _counter
from skill_router.hooks import adapter
from skill_router.probes import claude, codex
from skill_router.service import Router

TASK = "Benchmark response latency, then export a PDF report. SR_MEASUREMENT."
MODES = ("native", "mcp", "hook_mcp", "compact")
TOOLS = ("route_task", "search_skills", "read_skill")
CASES = ("plain", "manual", "duplicate", "qualified", "repeat")
BASE_CATALOG_SIZE = 20
MAX_CATALOG_SIZE = 500
FICTIONAL_NAME = re.compile(r"\bsr-fictional-[a-z-]+-[0-9]{3}\b")
FICTIONAL_BODY = re.compile(r"\bSR_FICTION_BODY_[0-9]{3}\b")
FICTIONAL_SUBJECTS = (
    ("orchard", "labeling imaginary orchard trees by fruit color and harvest season"),
    ("railway", "arranging carriages in a pretend model railway collection"),
    ("shells", "sorting invented seashell specimens by habitat and stripe pattern"),
    ("festival", "assigning stalls and decorations for a fictional lantern festival"),
    ("kites", "pairing fantasy kite designs with ribbon shapes and wind conditions"),
    ("mosaic", "grouping tiles for an imaginary garden mosaic by glaze and shape"),
)


def catalog(size: int = BASE_CATALOG_SIZE):
    if not BASE_CATALOG_SIZE <= size <= MAX_CATALOG_SIZE:
        raise ValueError("catalog size must be between 20 and 500")
    data = json.loads(
        files("skill_router").joinpath("data", "skills.json").read_text(encoding="utf-8")
    )
    for index in range(size - BASE_CATALOG_SIZE):
        subject, activity = FICTIONAL_SUBJECTS[index % len(FICTIONAL_SUBJECTS)]
        number = f"{index + 1:03d}"
        data.append(
            {
                "name": f"sr-fictional-{subject}-{number}",
                "description": (
                    f"Synthetic exercise {number} for {activity}. "
                    "Use the supplied examples to assign categories, note exceptions, "
                    "and check each choice against the fictional collection."
                ),
                "body": f"# Fictional sorting exercise\n\nSR_FICTION_BODY_{number}\n",
            }
        )
    return data


def observe(raw: bytes, agent: str, benchmark_marker: str, count_tokens=None) -> dict | None:
    """Discard the payload after extracting counts and fixed synthetic markers."""
    body = json.loads(raw)
    messages = json.dumps(body["input" if agent == "codex" else "messages"], ensure_ascii=False)
    if "SR_MEASUREMENT." not in messages:
        return None
    tools = json.dumps(body.get("tools", []))
    twins = (
        [f"FIXTURE_BODY_{key}" for key in ("repo", "user")]
        if agent == "codex"
        else [f"SR_BODY_{key}" for key in ("personal", "project", "extra")]
    )
    instructions = json.dumps(
        body.get("instructions" if agent == "codex" else "system", ""), ensure_ascii=False
    )
    result = {
        "bytes": len(raw),
        "tools": sum(name in tools for name in TOOLS),
        "named_in_prompt": sum(f"skill_router__{name}" in messages for name in TOOLS),
        "hook": "Skill Router suggests " in messages and "plan_id" in messages,
        "catalog_markers": sum(
            name in messages for name in ("mermaid-diagrams", "subtitle-translation", "csv-cleanup")
        ),
        "fictional_names": len(set(FICTIONAL_NAME.findall(messages + instructions))),
        "fictional_bodies": len(set(FICTIONAL_BODY.findall(messages + instructions))),
        "benchmark_body": benchmark_marker in messages,
        "twin_mask": sum(1 << i for i, val in enumerate(twins) if val in messages),
    }
    if count_tokens is not None:
        result["o200k_json_tokens_estimate"] = count_tokens(raw.decode("utf-8"))
    return result


def _codex_stream():
    reply = {
        "type": "message",
        "id": "msg_1",
        "role": "assistant",
        "content": [{"type": "output_text", "text": "ok"}],
    }
    events = (
        {"type": "response.created", "response": {"id": "resp_1"}},
        {"type": "response.output_item.done", "item": reply},
        {"type": "response.completed", "response": {"id": "resp_1", "status": "completed"}},
    )
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


@contextmanager
def _endpoint(agent, marker, count_tokens=None):
    rows = []
    endpoint, stream = (
        ("/v1/responses", _codex_stream())
        if agent == "codex"
        else ("/v1/messages", claude._stream())
    )

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            try:
                size = int(self.headers.get("Content-Length", 0))
                if self.path.partition("?")[0] != endpoint or not 0 < size <= 4_000_000:
                    raise ValueError
                row = observe(self.rfile.read(size), agent, marker, count_tokens)
            except (KeyError, ValueError, TypeError):
                self.send_error(400)
                return
            if row:
                rows.append(row)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(stream)))
            self.end_headers()
            self.wfile.write(stream)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        worker.start()
        try:
            yield server.server_port, rows
        finally:
            server.shutdown()
            worker.join()


def _setup(root, cwd, agent, data):
    folder = (root / ".codex" if agent == "codex" else root / "personal" / ".claude") / "skills"
    for row in data:
        name = row["name"]
        if not re.fullmatch(r"[a-z0-9-]+", name):
            raise ValueError("invalid fixture")
        path = folder / name / "SKILL.md"
        path.parent.mkdir(parents=True)
        path.write_text(
            f"---\nname: {name}\ndescription: {json.dumps(row['description'])}\n---\n{row['body']}",
            encoding="utf-8",
        )
    router = Router(root / "catalog.sqlite3", cwd, agent)
    source = {"key": "custom:fixture", "root": str(folder), "compatible": [agent]}
    preview = router.preview(
        [{"action": "config", "values": {"model": "off", "sources": [source]}}]
    )
    router.apply(preview["operation"])
    if router.scan(only_custom=True)["count"] < len(data):
        raise RuntimeError("incomplete_fixture")
    return adapter(router)


def _hook(rpc, cwd, home, expected):
    (group,) = rpc.call("hooks/list", cwds=[str(cwd)])["data"]
    if expected is None and not group["hooks"]:
        return None
    (hook,) = group["hooks"]
    if (
        Path(hook["sourcePath"]).resolve() != home / "hooks.json"
        or hook["command"] != expected
        or hook["eventName"] != "userPromptSubmit"
    ):
        raise RuntimeError("unexpected_hook")
    return hook


def _ready(rpc, key):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        snapshot = rpc.call("mcpServerStatus/list", threadId=key, serverName="skill_router")
        for row in snapshot["data"]:
            if row["name"] != "skill_router":
                continue
            if row.get("runtimeStatus") == "failed":
                raise RuntimeError("mcp_startup")
            if all(any(tool.endswith(label) for tool in row["tools"]) for label in TOOLS):
                return
        time.sleep(0.1)
    raise TimeoutError


def _codex_turn(rpc, cwd, case, skills, mode):
    thread = rpc.call(
        "thread/start",
        cwd=str(cwd),
        approvalPolicy="never",
        sandbox="read-only",
        ephemeral=True,
        modelProvider="fixture",
    )
    if thread["modelProvider"] != "fixture":
        raise RuntimeError("unexpected_provider")
    prefix = {
        "plain": "",
        "repeat": "",
        "manual": "$benchmark ",
        "duplicate": "$router-probe ",
        "qualified": "$router-probe ",
    }[case]
    inputs = [{"type": "text", "text": prefix + TASK}]
    if case == "qualified":
        inputs.append({"type": "skill", "name": codex._NAME, "path": str(skills["user"])})
    key = thread["thread"]["id"]
    if case != "plain" and mode != "native":
        _ready(rpc, key)
    rpc.call("turn/start", threadId=key, input=inputs)
    msg = rpc.wait(lambda m: m.get("method") == "turn/completed" and m["params"]["threadId"] == key)
    if msg["params"]["turn"]["status"] != "completed":
        raise RuntimeError("incomplete_turn")
    return key


def _codex(root, exe, mode, data, port, rows, report):
    home, cwd = root / ".codex", root / "project"
    env = codex._environment(root)
    skills = codex._fixture(root, cwd, port)
    fragment = _setup(root, cwd, "codex", data)
    hooks = fragment["hook"] if mode in ("hook_mcp", "compact") else {"hooks": {}}
    command = (
        hooks["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"] if hooks["hooks"] else None
    )
    (home / "hooks.json").write_text(json.dumps(hooks), encoding="utf-8")
    config = home / "config.toml"
    if command:
        with codex._server(exe, cwd, env) as (rpc, _):
            hook = _hook(rpc, cwd, home, command)
        with config.open("a", encoding="utf-8") as file:
            file.write(
                f"\n[hooks.state.{json.dumps(hook['key'], ensure_ascii=False)}]\n"
                f"trusted_hash = {json.dumps(hook['currentHash'])}\n"
            )
    with config.open("a", encoding="utf-8") as file:
        if mode != "native":
            file.write("\n" + fragment["mcp"] + "\n")
        if mode == "compact":
            file.write("\n[skills]\ninclude_instructions = false\n")
    with codex._server(exe, cwd, env) as (rpc, info):
        version = re.match(r"skill-router/([0-9.]+)", info["userAgent"])
        report["version"] = version[1] if version else None
        inventory = codex._catalog(rpc, cwd)
        if any(not Path(row["path"]).resolve().is_relative_to(root) for row in inventory):
            raise RuntimeError("unexpected_profile")
        host_hook = _hook(rpc, cwd, home, command)
        if host_hook and host_hook["trustStatus"] != "trusted":
            raise RuntimeError("untrusted_fixture")
        for case in CASES:
            rows.clear()
            thread_id = _codex_turn(rpc, cwd, case, skills, mode)
            if len(rows) != 1:
                raise RuntimeError("unexpected_request_count")
            report["cases"][case] = rows[0]
        # Check the final thread independently of the schema emitted in its request.
        inventory = rpc.call("mcpServerStatus/list", threadId=thread_id, serverName="skill_router")
        report["mcp_tools_after_turn"] = sum(
            any(key.endswith(name) for key in row["tools"])
            for row in inventory["data"]
            if row["name"] == "skill_router"
            for name in TOOLS
        )
        report["mcp_errors"] = sum(bool(row.get("toolsError")) for row in inventory["data"])


def _claude(root, exe, mode, data, port, rows, report):
    cwd = root / "project"
    settings = claude._fixtures(root)
    fragment = _setup(root, cwd, "claude", data)
    env = claude._environment(root, f"http://127.0.0.1:{port}")
    settings.write_text(
        json.dumps(fragment["hook"] if mode == "hook_mcp" else {}), encoding="utf-8"
    )
    options = []
    if mode != "native":
        config = root / "mcp.json"
        config.write_text(json.dumps(fragment["mcp"]), encoding="utf-8")
        options = ["--mcp-config", str(config)]

    def cli(*args):
        return subprocess.run(
            [exe, *args],
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=35,
            check=True,
        ).stdout

    match = re.match(rb"\d+\.\d+\.\d+", cli("--version"))
    report["version"] = match[0].decode() if match else None
    for case, prefix in zip(
        CASES, ("", "/benchmark ", f"/{claude._NAME} ", f"/extra:{claude._NAME} ", ""), strict=True
    ):
        rows.clear()
        cli(
            "-p",
            prefix + TASK,
            "--add-dir",
            str(root / "extra"),
            "--settings",
            str(settings),
            "--setting-sources",
            "user,project",
            "--strict-mcp-config",
            *options,
            "--no-session-persistence",
            "--model",
            "claude-sonnet-4-6",
            "--output-format",
            "json",
        )
        if len(rows) != 1:
            raise RuntimeError("unexpected_request_count")
        report["cases"][case] = rows[0]


def _verified(report):
    """A configured server that failed to start is not a valid MCP comparison."""
    expected_tools = 0 if report["mode"] == "native" else len(TOOLS)
    if report["agent"] == "codex" and (
        report["mcp_tools_after_turn"] != expected_tools or report["mcp_errors"]
    ):
        return False
    expected_hook = report["mode"] in ("hook_mcp", "compact")
    if set(report["cases"]) != set(CASES):
        return False
    for case, row in report["cases"].items():
        listed = max(row["tools"], row["named_in_prompt"])
        # Keep the first cold observation even if tool discovery is still pending.
        cold = case == "plain" and report["agent"] == "codex" and expected_tools > 0
        if row["hook"] != expected_hook or (listed != expected_tools and not cold):
            return False
    return True


def _selection_verified(report):
    twins = {"duplicate": 0, "qualified": 2}
    if report["agent"] == "claude":
        twins = {"duplicate": 1, "qualified": 4}
    return set(report["cases"]) == set(CASES) and all(
        row["benchmark_body"] == (case == "manual")
        and row["twin_mask"] == twins.get(case, 0)
        and not row["fictional_bodies"]
        for case, row in report["cases"].items()
    )


def measure(agent: str, mode: str, catalog_size: int = BASE_CATALOG_SIZE, count_tokens=None):
    if (
        agent not in ("codex", "claude")
        or mode not in MODES
        or (agent == "claude" and mode == "compact")
    ):
        raise ValueError("unsupported measurement")
    data = catalog(catalog_size)
    exe = codex._executable() if agent == "codex" else shutil.which("claude")
    report = {"agent": agent, "mode": mode, "catalog_size": catalog_size, "cases": {}}
    if not exe:
        return {**report, "error": "not_installed"}
    marker = next(row["body"].splitlines()[0] for row in data if row["name"] == "benchmark")
    scratch = Path.cwd() / ".local"
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="sr-host-", dir=scratch) as temp:
        root = Path(temp).resolve()
        with _endpoint(agent, marker, count_tokens) as (port, rows):
            run = _codex if agent == "codex" else _claude
            try:
                run(root, exe, mode, data, port, rows, report)
                report["selection_verified"] = _selection_verified(report)
                if not _verified(report):
                    report["error"] = "integration_not_observed"
                elif not report["selection_verified"]:
                    report["error"] = "selection_not_observed"
            except Exception as exc:
                # Never log host errors, payloads, provider URLs, credentials or temporary paths.
                report["error"] = type(exc).__name__
    report["cleanup"] = not root.exists()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", choices=["codex", "claude"])
    parser.add_argument("--mode", choices=MODES)
    parser.add_argument("--catalog-size", type=int, default=BASE_CATALOG_SIZE)
    parser.add_argument(
        "--token-table",
        type=Path,
        help="verified local o200k_base table for optional serialized JSON token estimates",
    )
    args = parser.parse_args()
    if args.agent == "claude" and args.mode == "compact":
        parser.error("compact is a Codex-only comparison")
    if not BASE_CATALOG_SIZE <= args.catalog_size <= MAX_CATALOG_SIZE:
        parser.error(f"--catalog-size must be between {BASE_CATALOG_SIZE} and {MAX_CATALOG_SIZE}")
    try:
        count_tokens = _counter(args.token_table)
    except (OSError, ValueError, RuntimeError):
        parser.error(
            "--token-table requires the expected local o200k_base file and benchmark extra"
        )
    for agent in [args.agent] if args.agent else ["codex", "claude"]:
        for mode in [args.mode] if args.mode else MODES:
            if agent == "claude" and mode == "compact":
                continue
            try:
                report = measure(agent, mode, args.catalog_size, count_tokens)
            except Exception as exc:
                report = {"agent": agent, "mode": mode, "error": type(exc).__name__}
            print(json.dumps(report, sort_keys=True), flush=True)
            if report.get("error") or not report["cleanup"]:
                return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
