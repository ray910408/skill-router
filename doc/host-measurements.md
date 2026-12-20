# Host request size and skill selection

**Keep the native skill catalog enabled by default.** On this 20-skill fixture, hiding the Codex catalog reduced a request with Hook and MCP by 1,941 bytes. It still exceeded the native request by 1,732 bytes once all three tools were visible. Claude Code's small changes varied between runs. These measurements do not establish a reduction in total task tokens.

## What crossed the model boundary

The installed Windows CLIs submitted synthetic tasks to local HTTP fixtures. Each table entry is the size in **bytes** of one JSON request body carrying the test task. This includes instructions, messages, tool definitions and protocol fields. It excludes HTTP headers and unrelated startup calls. The fixtures returned fixed text, issued no tool calls and performed no inference. Their synthetic usage fields were discarded. Actual input tokens, cache hits, billed cost, routing accuracy and end-to-end task completion remain unmeasured.

| CLI | Profile | First | Repeat | Manual | Duplicate | Qualified |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Codex | `native` | 40,335 | 40,335 | 41,435 | 40,349 | 40,706 |
| Codex | `mcp` | 42,434 | 43,430 | 44,530 | 43,444 | 43,801 |
| Codex | `hook_mcp` | 42,787 | 44,008 | 45,108 | 44,022 | 44,379 |
| Codex | `compact` | 40,846 | 42,067 | 43,167 | 42,081 | 42,438 |
| Claude | `native` | 95,556 | 95,556 | 96,346 | 96,378 | 95,814 |
| Claude | `mcp` | 95,652 | 95,450 | 96,442 | 96,474 | 95,708 |
| Claude | `hook_mcp` | 95,780 | 95,817 | 96,607 | 96,639 | 96,075 |

The table covers 35 submissions across seven isolated profiles on Codex CLI 0.177.3 and Claude Code 2.1.332. Each cell is a single observation. Session metadata, directory lengths and startup timing can change the byte counts. Compare profiles within a host. The two CLIs use different request formats and model settings.

- `native` uses the host's own skills. `mcp` adds the three Skill Router tools. `hook_mcp` also adds the project's UserPromptSubmit hook.
- `compact` starts from `hook_mcp` and sets [`skills.include_instructions = false`](https://learn.chatgpt.com/docs/config-file/config-reference) in the disposable Codex profile. Three unrelated catalog markers disappeared. All three appeared in each other profile.
- First and Repeat use the same plain request to measure latency and export a PDF. The order is First, Manual, Duplicate, Qualified, Repeat. Every submission starts a new conversation. Codex reuses one app-server per profile. Claude Code starts a fresh CLI process for each submission.

## Discovery and version checks

**Codex.** In the recorded run, the first request showed zero of the three router tool names in the tool definitions, even when the hook had already supplied a plan ID. Subsequent threads waited for `mcpServerStatus/list` to confirm discovery before submitting a task. All three names appeared in each of those MCP requests. An earlier startup check exposed all three immediately, so callers should handle both outcomes. A missing first-turn tool list cannot be counted as a context saving.

**Claude Code.** All three qualified MCP names appeared in the messages of every MCP-enabled request. The initial tool definitions contained none of those names. The repeated MCP-only request was 106 bytes smaller than native, while its first request was 96 bytes larger. These differences are too small and inconsistent to justify changing defaults.

Both hosts received the Hook hint in every Hook-enabled case. The harness verified the presence of the hint and skill body markers in outgoing messages. The mock model cannot establish whether a real model would follow the hint.

| Case | Codex | Claude Code |
| --- | --- | --- |
| Plain task and repeat | No benchmark or twin body | No benchmark or twin body |
| Unique manual selection | `$benchmark` loaded its body | `/benchmark` loaded its body |
| Unqualified duplicate | `$router-probe` loaded neither version | `/sr-p0-twin` loaded the personal version |
| Qualified duplicate | Structured skill input with the selected path loaded only the user version | `/extra:sr-p0-twin` loaded only the additional directory's version |

These selection results held across all measured modes, including Codex's compact profile. Neither CLI test exercised installed plugins, the desktop application, real user skills or Cursor. Automatic discovery after hiding the native catalog remains an open question.

## Reproduce

Use a trusted checkout with Python 3.13, the two host CLIs and an installed package. Run from the repository root. The host subprocesses use the current interpreter with `-I`, so a working installation in the active environment is required.

```console
python -m pip install -e ".[dev,mcp]"
python -m pytest -q tests/test_measure_hosts.py
python -I scripts/measure_hosts.py --agent codex
python -I scripts/measure_hosts.py --agent claude
```

The [measurement script](../scripts/measure_hosts.py) loads only [the synthetic skills](../skill_router/data/skills.json) and the existing host probe fixtures for duplicate names. It creates disposable settings, a local index with semantic search off, and loopback endpoints for the Responses and Messages protocols. It uses the model labels `gpt-5.1` and `claude-sonnet-4-6` with dummy responses. Temporary profiles are removed on exit. No provider credentials or active user profiles are required.

The script emits one JSON line per profile with numeric counts, flags, version and cleanup status. The `tools` field counts router name markers in the tool definitions. `named_in_prompt` counts names with the router namespace in messages. For `twin_mask`, Codex uses bit values 1 for project and 2 for user. Claude uses 1 for personal, 2 for project and 4 for the extra directory. Zero means no twin marker.

A failed startup, missing integration or failed cleanup stops the run. A restricted Windows process initially denied the Codex MCP child launch with OS error 5. Those measurements were discarded. The recorded Codex run allowed local child processes while retaining the disposable profile and mock provider. If the runtime cannot launch the stdio server, report that host as unverified.
