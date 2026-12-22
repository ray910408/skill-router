# Connect an agent with hooks and MCP

Install Skill Router in a trusted, persistent Python environment. Run the scan and generate the configuration fragments from the same environment and project. The generated commands use the absolute path of the current interpreter and Python's isolated mode, `-I`. Install the package first so that those commands can import it outside the checkout.

```console
python -m pip install -e ".[mcp]"
skill-router scan
skill-router adapter --agent codex
skill-router adapter --agent claude
skill-router adapter --agent cursor
```

The adapter prints JSON. It leaves every host configuration file unchanged.

| Agent | MCP configuration | Submission hook |
| --- | --- | --- |
| Codex | Decode the TOML string in `mcp` before merging it into the project's configuration. | Merge the `hook` object into `hooks.json`. Codex may also require explicit trust in its interface. |
| Claude Code | Merge the MCP JSON object into the project's MCP configuration. | Merge the `hooks` field from `hook` into `settings.json`. |
| Cursor | Merge the JSON entry into `mcp.json` for on-demand use. | The adapter emits MCP configuration only. |

Add `--mcp-only` to omit the hook on the other hosts. Back up each target first, preserve existing hooks and servers, and enable only commands you recognize. The snippets bind the current project, agent, database, and declared `--tool` values. Generate a new snippet for a different project and keep each registration within its intended project scope.

The default MCP server offers four tools: search, recall, plan registration and reading. Reserve `--admin` for a trusted management session. Generated commands use local processing by default. See the [MCP guide](mcp.md) for the tool contract.

Only enable [External rerank](jev.md) if you have permission to send future task data from this project. With explicit authorization, mode and privacy arguments, the adapter assigns external calls to the hook alone when a hook is available. Otherwise it assigns them to MCP. This prevents a failed handoff from automatically billing a second request. To revoke access, replace the generated command with a local one and restart the host session. Changing a dashboard preference does not revoke permissions embedded in a running command.

## Optional native client

The Python adapter works on its own. For frequent submissions, build the small Go client from this checkout. It uses only the Go standard library. Put the executable in a trusted, persistent directory, such as the active Python environment. On Windows, with the Python environment active, run in PowerShell

```powershell
$hookClient = Join-Path $env:VIRTUAL_ENV "Scripts\skill-router-hook.exe"
go build -trimpath -ldflags "-s -w" -o $hookClient ./native/hook.go
skill-router adapter --agent codex --native-hook $hookClient
skill-router benchmark --dataset blind --models minilm --hook-samples 50 --native-hook $hookClient
```

On macOS or Linux, with the Python environment active, run in a POSIX shell

```sh
hook_client="$VIRTUAL_ENV/bin/skill-router-hook"
go build -trimpath -ldflags "-s -w" -o "$hook_client" ./native/hook.go
skill-router adapter --agent codex --native-hook "$hook_client"
skill-router benchmark --dataset blind --models minilm --hook-samples 50 --native-hook "$hook_client"
```

Use `--agent claude` for Claude Code. Give `--native-hook` an executable path only when the adapter includes a hook. The MCP command stays in Python.

> **The generated hook stores absolute paths** to the native client, the Python interpreter and the installed package. If you move, rename or delete any of them, for example by recreating the virtual environment or moving the checkout behind an editable install, the host cannot run the hook and shows no Shortlist. Rerun the adapter and replace the hook. [`skill-router status`](#replace-the-hosts-catalog) lists each registered hook with any missing files and then reports `ok` as `false`.

On a warm submission the client checks the installed code version and authenticates the loopback daemon before sending the event fields needed for Recall. The daemon uses the same Python argument parser, workspace checks and response formatter as the regular hook. A missing or stale daemon uses Python for startup. The client never retries a submitted event, even when the connection closes before a reply. A deadline or invalid event returns empty JSON. Like the daemon, the client expands a leading `~` in `SKILL_ROUTER_STATE`. Other forms, such as `~user`, reach the daemon through Python, which is slower but returns the same Shortlist.

The daemon checks the event's working directory against the configured project. For relative paths, it uses the submitting client's working directory. Rebuild the native client if your host sends relative paths. Older clients omit this information, so the daemon ignores their relative events.

The benchmark compares every warm response with direct Recall and counts the events the native client delivered. Its hook result reports `mismatches`, `mismatched_cases` and `native_fallbacks` instead of stopping. Compare timings only when both counts are zero.

## What the hook returns

On each `UserPromptSubmit` event the hook runs a Recall and adds the sanitized Shortlist to the host's context. Each line has the skill name, a short description, its ID, fingerprint, Effect and confidence. Names and descriptions are untrusted metadata, so the hook replaces local paths such as `C:\Users\...` or `/home/...` with `[path]` and truncates long values. Other slashes, such as `SAML / OAuth`, `/review` or a URL path, stay visible. It omits the original prompt and skill bodies. The text also tells the Host model to decide which entries apply, in what order and under the user's constraints, to call `read_skill` when it starts that part, and to call `register_plan` first when it uses several.

What the Shortlist holds depends on the [Role](routing.md#shortlist-by-role).

| Role | Output |
| --- | --- |
| `assist` (default) | Up to 3 Versions at 0.7 confidence or higher. With no match the hook adds nothing. |
| `replace` | Up to 8 Versions at 0.3 confidence or higher. With no match it tells the model to call `search_skills`. |

Pass `--role replace` to `adapter`, `hook` and `mcp` to change it. The adapter bakes the Role into the generated commands.

The hook forwards the host's session ID to the daemon so it can track idle Sessions.

## Daemon and fallback

The hook asks the [shared daemon](daemon.md), which keeps the embedding model loaded. If no daemon is running, the hook starts one and answers that prompt with a lexical-only Recall in a short-lived child process. Lexical-only confidence is capped at 0.5, so Assist stays silent for that prompt and Replace shows only entries from 0.3 up. Later prompts get the full Recall.

Set `SKILL_ROUTER_DAEMON=off` in the hook's environment to skip the daemon. The hook then loads the model in its own child process each time, within its deadline.

## Replace the host's catalog

Replace hides the host's native skill list from the model, so the Shortlist is its only view. The router never edits host settings. It prints the snippets, and you merge them.

```console
skill-router adapter --agent claude --role replace
skill-router adapter --agent codex --role replace
```

The output includes a `hide_native` field.

| Agent | Change |
| --- | --- |
| Claude Code | Add `skillOverrides` to `~/.claude/settings.json`, `.claude/settings.json` or `.claude/settings.local.json`. The adapter lists the exact name of every native skill in the catalog, each set to `user-invocable-only`. Plugin skills are not affected. Manage them with `/plugin`. Rescan and print the snippet again after you add skills. |
| Codex | Add `[skills]` with `include_instructions = false` to `~/.codex/config.toml`, then restart Codex. |
| Cursor | No hook, so keep native discovery. |

Check the result. The command only reads your settings and the daemon state.

```console
skill-router status --agent claude --role replace
skill-router status --agent codex --role replace
```

`ok` is `true` when the host's catalog is hidden. For Claude Code, `native_visible` lists the native skills that are still visible, and plugin skills are reported as not checked. With `--role assist`, `ok` is `true` unless a registered hook is broken. The output also shows whether the daemon is running.

`hooks` lists each `UserPromptSubmit` command for this project and agent in the files the adapter's hook is merged into: `~/.claude/settings.json`, `.claude/settings.json` and `.claude/settings.local.json` for Claude Code, and `~/.codex/hooks.json` for Codex. `CLAUDE_CONFIG_DIR` and `CODEX_HOME` replace the home folders. Each entry names its file, its `client`, `python` or `native`, and the `missing` files among the command, interpreter and package it names. Any missing file sets `ok` to `false` in either Role. An MCP-only setup has an empty list.

Use Assist unless you have measured a benefit from Replace. See [benchmark results](benchmark.md).

## Host limits

The host truncates or drops context that is too long. Claude Code caps `additionalContext` at 10,000 characters. Codex caps it at about 2,500 tokens by default. A Shortlist of 8 entries is well below both, because the hook limits each name to 64 characters and each description to 160.

## Run the isolated host checks

Install the development dependencies in the same environment. To opt into the host tests for one PowerShell session, run the following commands.

```powershell
$env:SKILL_ROUTER_HOST_TESTS = '1'
python -m pytest tests/test_hooks.py -m host
```

The tests run installed Codex and Claude Code CLIs in temporary profiles. They send native prompts to a loopback model fixture and import the source tree from temporary scripts. Separate SDK tests exercise the MCP handoff over stdio. These checks leave production desktop settings, Cursor conversations, and live model decisions unverified.

## Disconnect the integration

Remove only the added `skill_router` MCP entry and the corresponding `UserPromptSubmit` command. Restore a backup only after checking that no unrelated edits have occurred since it was made. Start a new conversation to verify removal. Disconnecting the host leaves the local catalog intact.
