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

The default MCP server offers three tools for search, routing, and reading. Reserve `--admin` for a trusted management session. Generated commands use local routing by default. See the [MCP guide](mcp.md) for the tool contract.

Only enable [external inference](jev.md) if you have permission to send future task data from this project. With explicit authorization, mode and privacy arguments, the adapter assigns external calls to the hook alone when a hook is available. Otherwise it assigns them to MCP. This prevents a failed handoff from automatically billing a second request. To revoke access, replace the generated command with a local one and restart the host session. Changing a dashboard preference does not revoke permissions embedded in a running command.

## Verify the handoff

1. Start a fresh conversation and inspect the host's event or tool history. The hook checks the working directory and the `UserPromptSubmit` event.
2. Submit a task that needs a skill. The hook adds a short suggestion to call `route_task` with a plan ID. The suggestion omits the original query, descriptions, and skill bodies.
3. Check that MCP validates the scope and versions before reusing the decision. Fetch each skill with `read_skill` when its step begins, unless the host already loaded it. Plans expire after 24 hours.

If the host drops the ID, identical text alone cannot prove that two calls refer to the same submission. Query MCP explicitly when needed.

The hook gives its child process 2.5 seconds by default. The generated host configuration allows four seconds. An unrelated event, missing index, timeout, or error leaves the original submission unblocked. A model timeout may trigger keyword fallback first. The hook never automatically resends an external request.

## Run the isolated host checks

Install the development dependencies in the same environment. To opt into the host tests for one PowerShell session, run the following commands.

```powershell
$env:SKILL_ROUTER_HOST_TESTS = '1'
python -m pytest tests/test_hooks.py -m host
```

The tests run installed Codex and Claude Code CLIs in temporary profiles. They send native prompts to a loopback model fixture and import the source tree from temporary scripts. Separate SDK tests exercise the MCP handoff over stdio. These checks leave production desktop settings, Cursor conversations, and live model decisions unverified.

## Disconnect the integration

Remove only the added `skill_router` MCP entry and the corresponding `UserPromptSubmit` command. Restore a backup only after checking that no unrelated edits have occurred since it was made. Start a new conversation to verify removal. Disconnecting the host leaves the local catalog intact.
