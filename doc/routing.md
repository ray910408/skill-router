# Choose, read and revise a skill plan

Build the index using the [local catalog guide](catalog.md). Use the same `--db`, `--project`, `--agent` and repeated `--tool` arguments as the scan. Defaults are the local database, the current working directory, Codex and no additional tools.

Routing creates a reading plan. It never executes the skills or their supporting scripts.

## Route a task

```console
skill-router route "Check the website without edits, run a load test, then export a PDF" --model off
skill-router route --plan-id PLAN
skill-router read ID FINGERPRINT --plan-id PLAN
skill-router route "Skip the PDF and make a slide deck instead" --previous PLAN
skill-router route "Run a load test" --model minilm --timeout 20 --simulate
```

Replace `PLAN`, `ID` and `FINGERPRINT` with values from the previous response.

1. The first request returns `kind`, `steps`, `plan_id`, retrieved candidates and reasons for exclusions. The plan can be empty if no eligible skill fits.
2. To reuse a plan, pass its ID alone. The saved plan omits the full candidate and exclusion lists. Repeating the original query creates a separate task. A simulation never creates a reusable plan.
3. Read each step when it starts. Use its `id` and `fingerprint`. Resolve relative resources against the original location returned with the text. Stop if the version, dependencies, invocation rules or settings have changed. Treat third-party instructions as untrusted input.
4. Pass `--previous` with a new request to add work or cancel unread steps. The revised plan replaces the old one. Keep the new ID for later reads.

To withdraw a step, name it in the revision, for example “The PDF is no longer needed.” Use “Cancel all remaining steps” to return an empty plan and invalidate the previous ID. Canceling a plan prevents further reads with that ID. It cannot retract instructions already sent to the agent.

Plan IDs expire after 24 hours. Plans omit the original task text and are bound to the project, agent, available tools and data revisions. Updates to settings or the index invalidate existing plans conservatively.

## Select a specific version

Use `search` to find the version and then request it explicitly.

```console
skill-router search "website testing"
skill-router route "Inspect the website" --explicit ID
skill-router read ID FINGERPRINT --manual
```

Only versions that allow manual invocation qualify. If the chosen version is unavailable, the router stops without substituting another version.

To prefer a source, save a configuration like this in `order.json`.

```json
{"strategy":"order","order":["custom:demo","codex"]}
```

Preview the change and inspect the diff. Once you approve it, replace `OP` with the returned operation ID and apply the preview.

```console
skill-router config --set "@order.json"
skill-router review apply OP
```

Settings take precedence in this order, starting with the highest priority.

1. Explicit choice for this request
2. Project override for this skill
3. Project default
4. Global override for this skill
5. Global default

A per-skill setting can pin a version with `{"pin":"ID"}`. To record a verified outcome, use `skill-router feedback ID FINGERPRINT success` or replace `success` with `failure`. The quality strategy compares success rates only when it has at least three observations for each comparable version in the same agent, skill and category. Feedback is tied to the version fingerprint. Missing evidence or ties restore native ordering. Reading a skill never records a successful task.

## How retrieval works

Names, bilingual phrases, user aliases and exclusion rules shape the candidate set. SQLite FTS5 and vector search each rank eligible versions. Reciprocal rank fusion combines the rankings. When several non-overlapping phrases match, their order in the request determines the order of steps.

The router also checks the action associated with an object. For example, “Inspect billing.patch and add isolated regression tests” can select both review and testing. Renaming a patch file alone does not request a review. If a request starts with a description of a staging site and asks for a browser check later, the specific browser action determines that step's position.

For a request with sequence markers such as “then” and “finally”, the router also checks each step that has no direct match. It sends the whole task and those unresolved steps together to the local embedding worker. It can fill a gap from the strongest semantic match or a unique description match with at least two overlapping terms. It skips negated and explanatory segments and keeps each selected skill once, in task order. Sequences longer than eight steps retain direct matching and whole-task retrieval. These checks share one decision and one timeout. They do not call Jev separately for each step.

The router has rules for negation, conflicts, read-only work and explanatory questions. Check the proposed plan when instructions are complex. The built-in categories and phrases are finite. You can extend them with a setting such as `{"aliases":{"skill-name":["common phrase"]}}`.

For the built-in website workflows, inspection defaults to `qa-only`. The editing workflow `qa` requires a repair request or an explicit selection. A read-only instruction takes priority over a repair request. These exclusions apply before vector ranking and before building Jev requests. Adding a separate output to an existing plan preserves a previously requested repair. A new read-only instruction removes it. The rules recognize common wording in English and Traditional Chinese. They cannot enforce the behavior of third-party skills or grant permission to edit a project.

If the [semantic model](models.md) is missing or times out, the router falls back to lexical search and reports the reason in `semantic.fallback`. By default, custom ONNX and Ollama models can influence ranking. To allow similarity alone to select a skill, set an explicit threshold such as `{"thresholds":{"onnx":0.65}}`. This value illustrates the syntax. Calibrate it on your own data. Built-in model thresholds are conservative starting points and do not represent accuracy.

The default MiniLM cutoff is 0.55. Scores from 0.50 also qualify when the best match leads the runner-up by at least 0.10. E5 uses 0.87, or 0.82 with a lead of at least 0.035. A project threshold replaces both rules for that model. These heuristics were selected using synthetic development cases. Scores across models are on different scales.

See [Jev routing and privacy](jev.md) for optional external decisions and the authorization required to send a request.
