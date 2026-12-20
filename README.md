# Skill Router

Skill Router finds the right `SKILL.md` files for a task and makes them available to coding agents one step at a time.

## Overview

A large skill library can contain several versions of the same skill, with different instructions and permissions. Skill Router builds a local catalog for each project, selects compatible versions and gives the agent a short plan. The agent can request the full instructions when it reaches each step.

## Features

- Search English and Traditional Chinese queries with keyword matching, aliases and optional local embeddings.
- Choose an agent-native version, pin a source or use verified task feedback.
- Review classifications and undo batches through the CLI, [local dashboard](doc/dashboard.md) or [MCP](doc/mcp.md).
- Connect Codex and Claude Code with [submit hooks](doc/hooks.md), or use on-demand MCP for clients such as Cursor.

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
skill-router route "Run a benchmark and export a PDF" --simulate
skill-router dashboard --port 0
```

The dashboard prints a one-time local URL. A simulation returns a plan based on installed skills and never executes them. See the [isolated example](doc/catalog.md) to try a sample catalog.

## Configuration

`skill-router config` shows effective settings and their origins. Set `SKILL_ROUTER_DB` to change the database path and `SKILL_ROUTER_MODELS` to locate model directories. Routing defaults to local processing. Use `skill-router adapter --agent codex` to print integration settings without changing your profile.

## Architecture

The CLI, dashboard, hooks and MCP share one [routing service](doc/routing.md). It filters candidates by project, agent and permissions, ranks them, then checks each file's fingerprint before serving its contents. Review decisions survive index rebuilds.

## Tech Stack

Python, SQLite FTS5, FastAPI, Jinja2 and the MCP Python SDK. Optional inference backends include ONNX Runtime, local Ollama and TypeSafe Jev.

## Benchmark

Run `skill-router benchmark --models off minilm e5` to compare local routing on 100 synthetic tasks. See [ordered selection accuracy, recall and latency](doc/benchmark.md), [host probes](doc/verification.md) and [request sizes](doc/host-measurements.md). Keep the native catalog enabled until whole-task measurements show a benefit.
