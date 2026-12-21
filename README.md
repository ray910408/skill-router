# Skill Router

Skill Router recalls the `SKILL.md` files that may help with a task and ranks them. The agent's own model chooses which to use and in what order, then reads each one when it starts that step.

## Overview

A large skill library can contain several versions of the same skill, with different instructions and permissions. Skill Router builds a local catalog for each project and ranks the eligible versions for each request, with each version's effect (read-only or modifying) and a confidence. It shows the agent a short list. The agent writes and registers its own plan, and requests the full instructions when it reaches each step.

The router works in one of two roles. With `assist`, the default, the agent keeps its own skill list and the router adds a few high-confidence versions. With `replace`, the agent's list is hidden and the router's short list is its only view. See [Recall](doc/routing.md) and [hooks](doc/hooks.md).

## Features

- Rank English and Traditional Chinese queries with keyword matching, aliases and optional local embeddings, with a [per-catalog confidence calibration](doc/calibration.md).
- Choose an agent-native version, pin a source or use verified task feedback.
- Review classifications and undo batches through the CLI, [local dashboard](doc/dashboard.md) or [MCP](doc/mcp.md).
- Connect Codex and Claude Code with [submit hooks](doc/hooks.md) served by one [shared daemon](doc/daemon.md), or use on-demand [MCP](doc/mcp.md) tools (`search_skills`, `recall_skills`, `register_plan`, `read_skill`) for clients such as Cursor.
- Optionally let an [external model](doc/jev.md) rerank the leading versions, only with explicit authorization per request.

## Installation

Use Python 3.13 or later with SQLite FTS5. Run these commands in an activated virtual environment.

```sh
git clone https://github.com/ray910408/skill-router.git
cd skill-router
python -m pip install -e ".[dashboard,mcp]"
```

For the CLI alone, run `python -m pip install -e .`. [Local models](doc/models.md) and [Jev](doc/jev.md) have separate optional dependencies.

## Usage

Run these commands from the project whose skills you want to index.

```sh
skill-router scan
skill-router search benchmark
skill-router recall "Run a benchmark and export a PDF"
skill-router dashboard --port 0
```

The dashboard prints a one-time local URL. A recall ranks installed skills and never executes them. The agent's model decides which to use and registers its own plan with `skill-router plan` or the `register_plan` MCP tool. See the [isolated example](doc/catalog.md) to try a sample catalog.

## Configuration

`skill-router config` shows effective settings and their origins. Set `SKILL_ROUTER_DB` to change the database path and `SKILL_ROUTER_MODELS` to locate model directories. Recall defaults to local processing. Use `skill-router adapter --agent codex` to print integration settings without changing your profile. Add `--role replace` to print the settings that hide the host's own skill list, and run `skill-router status --role replace` to check them. Set `SKILL_ROUTER_STATE` to change where the [daemon](doc/daemon.md) keeps its state file.

## Architecture

The CLI, dashboard, hooks and MCP share one [recall service](doc/routing.md). It filters versions by project, agent and permissions, ranks them, then checks each file's fingerprint before serving its contents. Hooks and the daemon return the short list, and the agent's model decides what to read. Review decisions survive index rebuilds.

## Tech Stack

Python, SQLite FTS5, FastAPI, Jinja2 and the MCP Python SDK. Optional inference backends include ONNX Runtime, local Ollama and TypeSafe Jev.

## Benchmark

Run `skill-router benchmark --models off minilm e5` to compare local recall on the built-in synthetic tasks. Add `--role replace` to score the Replace short list or `--hook-samples N` to time the hook. See [recall accuracy and latency](doc/benchmark.md), [host probes](doc/verification.md) and [request sizes](doc/host-measurements.md). Keep the `assist` role until whole-task measurements show a benefit from `replace`.
