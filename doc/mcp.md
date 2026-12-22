# Connect an agent over MCP

The [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) uses [stdio](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/stdio) to let an agent query the shared local index on demand. The default server always exposes four tools, regardless of catalog size. With the Assist Role the host's original skill list stays in place. With Replace it is hidden. See [Hooks](hooks.md#replace-the-hosts-catalog).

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
    "--agent", "codex",
    "--role", "assist"
  ]
}
```

The launch configuration fixes the project, agent, available tools and permissions. Use a separate configuration for each project. Tool arguments cannot switch projects, supply arbitrary local paths, relax privacy rules or authorize external requests.

## Recall, plan and read

Every tool returns one text block containing compact JSON. Check `isError` before parsing the result.

| Tool | Arguments | Result |
| --- | --- | --- |
| `search_skills` | Supply `query` and optional `source`, `category`, `tag`, `offset` and `limit` filters. | Five results per page by default, up to ten. Each includes an ID, name, source, fingerprint, short description and any reason the skill is unavailable. |
| `recall_skills` | Supply `query` (up to 8,192 characters) and an optional `limit` of 1 to 8 (default 5). | A ranked list. Each entry has an ID, name, source, fingerprint, description, Effect and confidence. Also `shortlist` (IDs for the server's Role), `revision` and the number of external `requests`. Nothing is selected or ordered. |
| `register_plan` | Supply `steps` (1 to 12 objects with `id` and `fingerprint`) for a new Plan. To revise, supply `previous` with `remove` (Step IDs), `add` (steps) or `cancel`. | The `plan_id`, the resolved steps with their Effects and the `revision`. A revision also returns `removed`. |
| `read_skill` | Supply the Step's `id` and `fingerprint`. Include `plan_id` to restrict reads to Plan members. | After checking eligibility and version, the server returns the content and original path for resolving resources. Each response contains up to 16,000 characters. |

`previous` alone returns the stored Plan with `reused: true`. Use it after the host compacts its context. `previous` cannot be combined with `steps`. A cancel returns no `plan_id`.

`recall_skills` asks the [shared daemon](daemon.md), so the server does not load its own model. If no daemon is running, the server starts one and answers that call with a lexical-only Recall. Each connection counts as one Session, and every tool call counts as activity for the daemon's Idle window.

The router sees only `query`, never the conversation. The tool description asks the Host model to name the work in one short phrase with the context it needs from earlier turns, usually in English because most skill descriptions are, and to call once per kind of work. A follow-up such as "continue" has nothing to match on its own. See [the measurement](benchmark.md#queries-written-by-the-host-model).

The Host model does the choosing. A worked flow:

1. The user asks, "Run website QA, report only, then run a benchmark and export a PDF." The model calls `recall_skills` three times, with queries such as `Test the website and report problems without changing anything`, `Benchmark the website's performance` and `Export the QA and benchmark report as a PDF`.
2. It reads the entries, including their Effects. Because the user said "report only", it picks a Read-only QA Version, then the benchmark Version, then the PDF Version. It calls `register_plan({"steps":[{"id":"ID1","fingerprint":"FP1"},{"id":"ID2","fingerprint":"FP2"},{"id":"ID3","fingerprint":"FP3"}]})` with IDs and fingerprints from the Recall.
3. When it starts each Step, it calls `read_skill({"id":"ID1","fingerprint":"FP1","plan_id":"PLAN"})`. If the response contains `next_offset`, reuse the same arguments and pass that value as `offset`. Finish reading before using the skill. Each read revalidates the file. If the host already loaded the right Version, avoid reading it twice.
4. The user says "Skip the PDF." The model calls `register_plan({"previous":"PLAN","remove":["ID3"]})`. Continue with the new `plan_id`. The previous Plan expires, though text already read may remain in the conversation. To add work, use `add`. To drop everything, use `cancel`.
5. After a context compaction the model calls `register_plan({"previous":"PLAN2"})` to see the Plan again.

The router does not stop the model from choosing a Modifying Version for a read-only request. See [the trade-off](routing.md#the-host-model-decides).

MCP applies the agent's automatic invocation rules. Search shows restrictions on manual-only skills. Invoke them through a manual path permitted by the host. Skill text grants no administrative privileges.

## Review and undo changes

Add `--admin` to the server launch command to enable three additional tools. Reserve this option for trusted clients that need write access. Keep the host's confirmation prompt enabled. The server checks the operation ID and confirmation field, but a boolean cannot authenticate the person approving a change.

| Tool | How to use it |
| --- | --- |
| `inspect_skills` | Set `view` to `catalog`, `pending`, `settings`, `benchmark` or `operation`. The first two accept search and pagination parameters. Supply `operation` when looking up a batch. |
| `preview_changes` | Send the latest `revision` and either 1 to 20 `changes` or a single operation ID as `undo`. The result includes a before-and-after diff and a new `operation` ID. |
| `apply_changes` | After the user approves this preview, send the `operation` ID issued by this same server process and `confirm: true`. Each ID can be submitted here once. |

Supported actions are `accept`, `skip`, `edit` and `config`. The first three affect classification. The last changes how this project chooses between skills with the same name. Use the actual revision and skill ID returned by `inspect_skills` in place of the placeholders in this example.

The settings view reports the classification method. Each item and proposal in the catalog or pending view includes its `effect`. A [semantic proposal](catalog.md#suggest-categories-for-unfamiliar-skills) also includes `model`, `similarity` and `margin`, and a settled Effect its `effect_reason` (`declared`, `tools` or `semantic`, the last with `effect_margin`). An `edit` change accepts `effect` (`read-only` or `modifying`) or `clear_effect: true`. Use the CLI or dashboard to enable the method. Ordinary `search_skills` responses omit the review data.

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

Tests use synthetic skills and temporary databases. They connect an official SDK client to an MCP CLI subprocess. They check recall, Plan registration and revision, version checks and reads across turns. SDK in-memory transport tests cover management privileges, revision conflicts and undo. These tests cannot establish whether a particular host will invoke MCP on its own.
