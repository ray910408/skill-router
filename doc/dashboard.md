# Local dashboard

Install the dashboard dependencies from the repository root. Scan the project, then start the dashboard with the same project and database.

```console
python -m pip install -e ".[dashboard]"
skill-router scan
skill-router dashboard
```

Open the one-time link printed in the terminal. Keep the link private. Avoid sharing it in messages, screenshots, logs, or commits. The server listens on `127.0.0.1` and uses port `8765` by default. Use `skill-router dashboard --port 0` to choose an available port.

Press `Ctrl+C` in the terminal to stop the server. The CLI and agent routing keep working independently. For an isolated trial, start with the [test catalog](catalog.md#try-a-private-test-catalog) and launch the dashboard in the same shell after its custom-only scan.

## Find and review skills

The interface uses Traditional Chinese. The English descriptions below follow the five pages in navigation order.

| Page | What you can do |
| --- | --- |
| Skill library | Search by name, purpose, or a Chinese alias. Filter by source, category, or tag. A category includes its descendants. Select a skill to inspect its source, eligibility, required tools, and fingerprint. Compare versions that share a name. |
| Pending reviews | Select individual suggestions or the entire page. Expand a suggestion to edit its category and tags. Preview the batch, check the differences, and confirm. You can also skip suggestions. Each page holds 25 items. Changing pages or refreshing clears unsent edits and selections. |
| Routing simulator | Enter a task and compare modes, privacy settings, and models. Inspect candidate rankings, suggested reading order, exclusions, fallback reasons, and the external request count. Simulation stays local and never runs a skill. Selecting Jev exercises the local fallback, so the result cannot establish live Jev quality. |
| Settings | Choose a project or global scope and optionally enter one skill name. Inspect the active setting and the override that supplied it. Project defaults let you change source classification policies and disable existing custom sources. |
| Benchmark | Read the most recent report for the active database. Compare sample counts, exact matches, recall at three, context use, p50, p95, cost, and failures. Missing values appear as unverified. Opening this page only reads the existing report. |

The library fetches a skill's full text only when you request a manual preview. The router checks the identifier, fingerprint, and permissions. It displays the text literally and refuses a changed or restricted version.

In Settings, choose [local semantic suggestions](catalog.md#suggest-categories-for-unfamiliar-skills), the default, or manual classification without suggestions. Confirm the preview and run a CLI scan with your usual source flags. The library and review queue show the model, similarity, lead over the next category and the suggested Effect. Check the source policy before scanning. An `auto` source can apply these suggestions immediately.

Use the CLI to add or re-enable sources, choose model paths, or change a local inference service address. Changing a routing or privacy setting in the browser grants no permission to contact an external service or incur charges.

Use the [model check](models.md#check-the-saved-model) in Settings to run a small local inference against the saved model. Unsaved selections have no effect. A successful check displays the backend and vector dimension. A disabled or unavailable model leaves keyword routing available.

## Navigate by keyboard

Use the top bar to switch between indexed projects and agents or toggle the light and dark themes. Press `Tab` to move focus, `Space` to toggle a checkbox, `Enter` to activate a control, and `Esc` to close a dialog.

## Recover from a conflict or interrupted write

A preview belongs to the current dashboard session, project, and agent. Before applying it, the router checks the catalog, review, and settings revisions. If another client has changed any of them, refresh the page, select the items again, and review a fresh preview. Each batch applies atomically. A lost connection never triggers an automatic write retry.

In the classification editor, check the option to leave the skill uncategorized to clear its primary category. Choose an Effect, or unknown to clear a reviewed one. An Effect declared by the skill author cannot be changed. The preview shows the resulting category, tags and Effect. Clearing the category preserves existing tags unless you edit them too.

Open the change history to inspect recent operations submitted from this tab. You can also enter an operation ID from another client. To reverse an applied review or an allowed settings change, preview the reversal before confirming it. A later edit to the same field blocks the reversal. Use the CLI for operations beyond the dashboard's permissions, including changes to source paths or reactivating a source.

## Local access controls

The initial secret travels in the URL fragment. The page removes it from the address bar and exchanges it once for a local session. Data requests require an HttpOnly cookie, a CSRF token held in the tab, and matching Host and Origin values. Sessions last up to eight hours. If you close the authorized tab or the session expires, restart the dashboard to get a new link.

Scripts, icons, and styles load locally. The server ignores forwarded client addresses. Keep this management interface private and avoid forwarding it to a network or sharing it through a reverse proxy.
