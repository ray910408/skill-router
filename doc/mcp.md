# Connect an agent over MCP

The [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) uses [stdio](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/stdio) to let an agent query the shared local index on demand. The default server always exposes three tools, regardless of catalog size. The host's original skill list stays in place.

## Start a server

Install the optional dependency from the project root. This Windows example assumes you have already indexed a project. Use the same database, project, agent and available tools you used for the scan.

```powershell
python -m pip install -e ".[mcp]"
python -m skill_router adapter --mcp-only --db "D:\demo\catalog.sqlite3" --project "D:\demo" --agent codex
python -m skill_router mcp --db "D:\demo\catalog.sqlite3" --project "D:\demo" --agent codex
```

The `adapter` command prints a configuration snippet and leaves your personal settings untouched. The `mcp` command starts the server directly and waits for an MCP client. Standard output carries only protocol messages.

Usually the host starts the subprocess. Set its `command` to the absolute path of a Python interpreter with Skill Router installed. The following example shows the fields to supply in the host configuration.

```json
{
  "command": "D:\\tools\\router-env\\Scripts\\python.exe",
  "args": [
    "-I", "-m", "skill_router", "mcp",
    "--db", "D:\\demo\\catalog.sqlite3",
    "--project", "D:\\demo",
    "--agent", "codex"
  ]
}
```

The launch configuration fixes the project, agent, available tools and permissions. Use a separate configuration for each project. Tool arguments cannot switch projects, supply arbitrary local paths, relax privacy rules or authorize external requests.

## Route a task

Every tool returns one text block containing compact JSON. Check `isError` before parsing the result.

| Tool | Arguments | Result |
| --- | --- | --- |
| `search_skills` | Supply `query` and optional `source`, `category`, `tag`, `offset` and `limit` filters. | Five results per page by default, up to ten. Each includes an ID, name, source, fingerprint, short description and any reason the skill is unavailable. |
| `route_task` | Use `query` for a new task, `plan_id` alone for a hook plan, or `previous` and a new `query` for a change. | Ordered steps and reasons, plan ID, effective mode, request count and revision. |
| `read_skill` | Supply the step's `id` and `fingerprint`. Include `plan_id` to restrict reads to plan members. | After checking eligibility and version, the server returns the content and original path for resolving resources. Each response contains up to 16,000 characters. |

1. If the hook returned a plan ID, call `route_task({"plan_id":"PLAN"})` with that ID. Identical query text cannot establish that two calls belong to the same submission. If there is no ID, start a plan with `route_task({"query":"Run website QA, report only, then run a benchmark and export a PDF"})`.
2. Follow `steps` in order. If the host already loaded the right version for this step, avoid reading it twice. Otherwise call `read_skill`. When a response contains `next_offset`, reuse the ID, fingerprint and plan ID and pass that value as `offset`. Finish reading before using the skill. Each read revalidates the file.
3. If the task changes, call `route_task({"previous":"PLAN","query":"Skip the PDF"})`. Continue with the new plan ID. The previous plan expires, though text already read may remain in the conversation.

MCP applies the agent's automatic invocation rules. Search shows restrictions on manual-only skills. Invoke them through a manual path permitted by the host. Skill text grants no administrative privileges.

## Review and undo changes

Add `--admin` to the server launch command to enable three additional tools. Reserve this option for trusted clients that need write access. Keep the host's confirmation prompt enabled. The server checks the operation ID and confirmation field, but a boolean cannot authenticate the person approving a change.

| Tool | How to use it |
| --- | --- |
| `inspect_skills` | Set `view` to `catalog`, `pending`, `settings`, `benchmark` or `operation`. The first two accept search and pagination parameters. Supply `operation` when looking up a batch. |
| `preview_changes` | Send the latest `revision` and either 1 to 20 `changes` or a single operation ID as `undo`. The result includes a before-and-after diff and a new `operation` ID. |
| `apply_changes` | After the user approves this preview, send the `operation` ID issued by this same server process and `confirm: true`. Each ID can be submitted here once. |

Supported actions are `accept`, `skip`, `edit` and `config`. The first three affect classification. The last changes how this project chooses between skills with the same name. Use the actual revision and skill ID returned by `inspect_skills` in place of the placeholders in this example.

The settings view reports the classification method. A [semantic proposal](catalog.md#suggest-categories-for-unfamiliar-skills) in the catalog or pending view also includes `model`, `similarity` and `margin`. Use the CLI or dashboard to enable the method. Ordinary `search_skills` responses omit the review data.

To remove the primary category while preserving the skill and its tags, submit `{"action":"edit","id":"example_id","clear_category":true}`. Omit `category` in that edit. An empty category string is invalid.

```json
{
  "revision": {"catalog": 1, "review": 0, "settings": 1},
  "changes": [
    {"action": "edit", "id": "example_id", "category": "Development/Testing", "add": ["report"]},
    {"action": "config", "values": {"strategy": "native"}}
  ]
}
```

- Choose `native`, `quality` or `order`. Use `null` to remove the project override. Management tools cannot change sources, global settings, routing mode, model or privacy.
- Each process retains only its 128 most recent unsubmitted previews. It cannot apply a preview from another process or interface. Another interface can initiate an undo for an applied batch in the same project when every before-and-after value is within its permissions.
- If the connection drops during a write, look up the operation with `inspect_skills` and check `applied` and `result` before taking further action. Avoid resubmitting the request. If it did not complete, read the latest revision and diff, then create a new preview.
- For `conflict`, check the file, eligibility and current revision. `forbidden` indicates insufficient permissions or an out-of-scope operation. `invalid_request` identifies invalid arguments. `unavailable` indicates a service failure. Errors omit raw exception messages.

## Isolated tests

```console
python -m pip install -e ".[dev,mcp]"
python -m pytest -q tests/test_mcp_server.py
```

Tests use synthetic skills and temporary databases. They send a simulated submission to a hook CLI subprocess and then connect an official SDK client to a separate MCP CLI subprocess. They check plan reuse, follow-up requests, version checks and reads across turns. SDK in-memory transport tests cover management privileges, revision conflicts and undo. These tests cannot establish whether a particular host will invoke MCP on its own.
