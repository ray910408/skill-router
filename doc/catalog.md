# Scan and review a skill catalog

Skill Router requires Python 3.13 or later. You can run `python -m skill_router` from the repository root or use `skill-router` after installation.

The CLI, dashboard, and MCP server share a local SQLite database. The default path is `~/.skill-router/catalog.sqlite3`. Set `SKILL_ROUTER_DB` to choose a different location or pass `--db` for one command. Keep the database in a private directory because it contains skill names, descriptions, and file paths. The CLI writes UTF-8 JSON by default.

## Try a private test catalog

Open PowerShell at the repository root. Use a fresh test directory and database so the example does not overwrite an existing project snapshot. The following commands create one fictional skill and a source that requires manual classification review.

```powershell
$env:SKILL_ROUTER_DB = "$PWD\.local\demo.sqlite3"
$root = "$PWD\.local\demo"
New-Item -ItemType Directory -Path "$root\benchmark" -Force | Out-Null
@'
---
name: benchmark
description: Measure performance
---
Compare the two timings.
'@ | Set-Content "$root\benchmark\SKILL.md" -Encoding utf8

@{
  sources = @(
    @{
      key = 'custom:demo'
      root = $root
      compatible = @('codex', 'claude')
    }
  )
  policies = @{'custom:demo' = 'manual'}
} | ConvertTo-Json -Depth 6 | Set-Content .local\settings.json -Encoding utf8

python -m skill_router config --set '@.local/settings.json'
```

Check the proposed settings. Replace `OP` with the `operation` value from that preview. Apply it and scan only the test source.

```console
python -m skill_router review apply OP
python -m skill_router scan --only-custom
python -m skill_router review list --source custom:demo --json
```

Replace `ID` with the skill identifier from the review list. Inspect the classification preview, then replace `ACCEPT_OP` with the new operation ID.

```console
python -m skill_router review accept ID
python -m skill_router review apply ACCEPT_OP
python -m skill_router search "load test"
```

Each operation takes effect once. If you lose a response, check `python -m skill_router review inspect OP` before taking further action. The database override applies to the current PowerShell session. Use a fresh shell to return to the usual database.

## Review a batch

| Goal | Preview command |
| --- | --- |
| Accept one or more suggestions | `skill-router review accept ID1 ID2` |
| Set a category and adjust tags | `skill-router review edit ID --set-category Development/Testing --add browser --remove api` |
| Keep a skill uncategorized | `skill-router review edit ID --clear-category` |
| Skip a suggestion | `skill-router review skip ID` |
| Mix actions in a JSON array | `skill-router review preview '@batch.json'` |
| Reverse an applied batch | `skill-router review undo OP` |

Check the preview and run `skill-router review apply OP` with the operation ID it returns. Accepting or editing a category records the reviewer's choice. Clearing a category leaves tags and aliases in place and survives a rebuild. A later conflicting suggestion reopens review while keeping the active category. An undo preview has its own ID. A later edit to the same field can block an undo. If the catalog or another revision changes before you apply a preview, reload the current state and preview again.

## Search and ranking

`search` looks up categories and tags as well as skill names, descriptions and user aliases.
`recall` uses the author's name and description fields, your aliases, your example requests
and an excerpt of the skill body. Editing a management label changes catalog search without
adding evidence for a task.

To make a phrase retrieve a skill, add example requests. The Host model writes them:

```console
skill-router examples --prompt --count 5
skill-router examples requests.json
skill-router review apply OP
```

The first command prints instructions and the eligible skills. The Host model replies with a
JSON object such as `{"skill-name": ["request", ...]}`, saved as `requests.json`. The second
command validates it, keeps the examples of other skills and returns a settings preview. Replace
`OP` with its operation ID. A skill can have at most 10 examples of at most 256 characters.
Aliases are embedded as example requests too, after the examples and within the same limit of
10, and still give an exact lexical match.

At scan time the first 1,000 characters of each SKILL.md body (whitespace collapsed) are
stored in the catalog database as an excerpt. Recall embeds up to two 500-character chunks.
Search, Recall, MCP and the dashboard never return the excerpt, and it is never sent to
[Jev](jev.md). Rescan to fill it. The first scan after upgrading rewrites every record once.

Adding examples to a large catalog needs one embedding pass. With 1,024 skills and 5 examples
each (7,168 texts), the first Recall timed out after 60 s and fell back to lexical. The next
finished in 29 s, and later warm Recalls took about 113 ms. After adding examples to a large
catalog, run `skill-router recall "warm up" --timeout 60` until it reports no fallback.

On the first open of an older catalog, schema version 4 rebuilds the two search indexes in
one transaction. It preserves records, reviews, settings, plans and feedback. Use the updated
package for all clients that share this database. Older writers expect the previous index
columns, and older versions would copy the excerpt field into their items.

## Suggest categories for unfamiliar skills

The default `classification` setting is `semantic`. A scan sends the name and description of every skill to the local embedding worker of the project's `model`. It compares them with one short description of each of the 22 built-in categories and with two descriptions of Read-only and Modifying work. No keyword or phrase rule takes part, in any language. Install a [pinned model](models.md) first, then save this example as `classifier.json`.

```json
{"classification":"semantic","model":"minilm","timeout":20}
```

Preview the settings and replace `OP` with the ID of the approved change. Keep the source flags from your earlier scan, such as `--only-custom` for the test catalog.

```console
skill-router config --set "@classifier.json"
skill-router review apply OP
skill-router scan --reevaluate
skill-router review list --json
```

The model and timeout also apply to routing. A scan never asks Jev to classify skills. The vector cache stores only the vectors of the built-in descriptions. Each proposal includes the model, the cosine similarity of the best category, its lead over the second category and the Effect lead (Read-only minus Modifying). None of these numbers is a probability. MiniLM and E5 have separate [thresholds](classification.md). Below them the proposal reason is `uncertain` and the category or Effect stays empty.

| Source policy | Effect of a suggestion |
| --- | --- |
| `smart` | Apply it when the category clears the model's higher lead and the Effect is settled: declared, set by `allowed-tools`, Modifying, or Read-only with a larger lead. Queue everything else. |
| `manual` | Queue every proposal. |
| `auto` | Apply every proposal unless it conflicts with a reviewer's decision. |

Check the scan's `classification` summary for counts and the fallback reason. With `model` set to `off`, a missing model or a custom ONNX or Ollama model, which returns `uncalibrated_model`, the proposal reason is `no_model` and every skill waits for a reviewer. If any batch fails or exceeds the shared timeout, the scan discards all new suggestions. An unchanged skill can keep a prior proposal from the same model. A lost match cannot silently clear an active category or Effect.

Set `classification` to `manual` and rescan to stop making suggestions. This does not switch off embedding search for tasks.

### Effect

Each Version's Effect is `read-only`, `modifying` or unknown. An author's frontmatter `effect: read-only` or `effect: modifying`, at the top level or under `metadata:`, takes precedence and cannot be reviewed. Otherwise a Claude-style `allowed-tools` list settles it when every listed tool is Read, Grep, Glob, LS, WebFetch, WebSearch or NotebookRead (Read-only), or when it lists Write, Edit, MultiEdit or NotebookEdit (Modifying). Any other list, such as Bash alone, leaves the Effect to the embedding proposal. To review an Effect from the CLI, preview a JSON batch such as `[{"action":"edit","id":"ID","effect":"read-only"}]`, or use `"clear_effect":true` to leave it unknown. Recall reports the declared, reviewed or applied Effect in that order.

## Select sources and scope

- **Default scan.** `skill-router scan` reads the current project's and user's Codex, Claude Code, Cursor, and shared `.agents` directories, plus configured custom sources. Each scan replaces the complete snapshot for that project. Missing or unreadable skills drop out of routing. Check `diagnostics` for problems. The router stores manual decisions separately.
- **Live Codex inventory.** `skill-router scan --native-codex` starts the installed Codex app server and uses its `skills/list` response for the project's Codex entries, including reported plugins. Run this only in a trusted project because it uses your current Codex environment. If the request fails, the previous snapshot stays in place. A regular filesystem scan skips the plugin cache.
- **Rebuild and reclassify.** `scan --rebuild` recreates the project's index rows. `scan --reevaluate` revisits existing suggestions with the current policies. By default, a change in policy applies to subsequent skill updates. The `auto` policy applies every proposal, `manual` queues all of them for review, and `smart` applies only confident proposals. Uncalibrated models cannot approve a classification.
- **Custom sources.** Use a key that starts with `custom:` and an absolute path. Sources without declared compatible agents are searchable only. Rescan after a source change. Use `--agent`, `--project`, and repeatable `--tool` flags to describe the execution environment. A search hit can still be ineligible for routing.
- **Settings.** `config --scope global` changes global defaults. The default scope is the current project. Add `--name` to set a version strategy for one skill. Use JSON `null` to clear an override. Lists and dictionaries replace the entire field, so inspect `values` and `origins` in `skill-router config` first. These settings affect only Skill Router.

See the [classification comparison](classification.md) for measured review volume and the effect of rebuilding a catalog. Use the [dashboard guide](dashboard.md) to review a batch in the browser or the [hook guide](hooks.md) to connect an agent.
