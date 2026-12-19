"""Observe installed Cursor desktop CLI capabilities without launching a chat."""

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import CHECKS


def _run_cli(command: str, option: str, root: Path) -> str:
    # Only fixed CLI switches. In particular, do not run 'agent' (may install a CLI)
    # or --add-mcp (writes host settings).
    env = {
        k: os.environ[k] for k in ("PATH", "SystemRoot", "ComSpec", "PATHEXT") if k in os.environ
    }
    env.update(
        dict.fromkeys(("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP"), str(root))
    )
    return subprocess.run(
        [command, option],
        env=env,
        cwd=root,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=10,
        check=True,
    ).stdout


def run() -> dict:
    checks = dict.fromkeys(CHECKS)
    command = shutil.which("cursor.cmd" if os.name == "nt" else "cursor")
    if not command:
        return {"version": None, "checks": checks, "status": "not_installed"}
    with tempfile.TemporaryDirectory(prefix="router-cursor-") as temp:
        root = Path(temp)
        version = re.search(r"(?m)^\d+\.\d+\.\d+", _run_cli(command, "--version", root))
        options = _run_cli(command, "--help", root)
        checks["mcp_cli_flag"] = "--add-mcp" in options
        # Validate only the layout here. Do not count these as observed host reads.
        for scope, marker in [("home", "global"), ("workspace", "project")]:
            path = root / scope / ".cursor" / "skills" / "router-sample" / "SKILL.md"
            path.parent.mkdir(parents=True)
            path.write_text(
                f"---\nname: router-sample\ndescription: Sample {marker}\n---\n{marker}\n",
                encoding="utf-8",
            )
        config = root / "workspace" / ".cursor" / "mcp.json"
        config.write_text(
            json.dumps({"mcpServers": {"router": {"command": "skill-router", "args": ["mcp"]}}}),
            encoding="utf-8",
        )
        checks["fixture"] = len(list(root.glob("*/.cursor/skills/router-sample/SKILL.md"))) == 2
    checks["cleanup"] = not root.exists()
    return {
        "version": version[0] if version else None,
        "status": "desktop_cli_only",
        "checks": checks,
        "recommended": "on_demand_mcp" if checks["mcp_cli_flag"] else "catalog_only",
    }
