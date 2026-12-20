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

Check the preview and run `skill-router review apply OP` with the operation ID it returns. Clearing a category leaves tags and aliases in place and survives a rebuild. A later suggestion may reopen the review. An undo preview has its own ID. A later edit to the same field can block an undo. If the catalog or another revision changes before you apply a preview, reload the current state and preview again.

## Select sources and scope

- **Default scan.** `skill-router scan` reads the current project's and user's Codex, Claude Code, Cursor, and shared `.agents` directories, plus configured custom sources. Each scan replaces the complete snapshot for that project. Missing or unreadable skills drop out of routing. Check `diagnostics` for problems. The router stores manual decisions separately.
- **Live Codex inventory.** `skill-router scan --native-codex` starts the installed Codex app server and uses its `skills/list` response for the project's Codex entries, including reported plugins. Run this only in a trusted project because it uses your current Codex environment. If the request fails, the previous snapshot stays in place. A regular filesystem scan skips the plugin cache.
- **Rebuild and reclassify.** `scan --rebuild` recreates the project's index rows. `scan --reevaluate` revisits existing suggestions with the current policies. By default, a change in policy applies to subsequent skill updates. The `auto` policy applies the best available rule, `manual` queues suggestions for review, and `smart` automatically accepts unambiguous known names. Uncalibrated similarity scores cannot approve a classification.
- **Custom sources.** Use a key that starts with `custom:` and an absolute path. Sources without declared compatible agents are searchable only. Rescan after a source change. Use `--agent`, `--project`, and repeatable `--tool` flags to describe the execution environment. A search hit can still be ineligible for routing.
- **Settings.** `config --scope global` changes global defaults. The default scope is the current project. Add `--name` to set a version strategy for one skill. Use JSON `null` to clear an override. Lists and dictionaries replace the entire field, so inspect `values` and `origins` in `skill-router config` first. These settings affect only Skill Router.

See the [classification comparison](classification.md) for measured review volume and the effect of rebuilding a catalog. Use the [dashboard guide](dashboard.md) to review a batch in the browser or the [hook guide](hooks.md) to connect an agent.
