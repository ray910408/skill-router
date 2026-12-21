# Recall skills and plan with the Host model

Build the index using the [local catalog guide](catalog.md). Use the same `--db`, `--project`, `--agent` and repeated `--tool` arguments as the scan. Defaults are the local database, the current working directory, Codex and no additional tools.

The router recalls and ranks. It does not choose skills, order them or interpret the user's constraints. The Host model does that, and registers its Plan with the router. The router never executes skills or their supporting scripts. See [ADR 0001](adr/0001-router-recalls-host-model-plans.md) for the reasoning.

## Recall a task

```console
skill-router recall "Check the website without edits, run a load test, then export a PDF"
skill-router recall "Run a load test" --role replace --model off
skill-router recall "Run a load test" --explicit ID
```

A Recall lists the eligible Versions, most relevant first. Each entry has an ID, a fingerprint, its Effect (Read-only or Modifying) and a confidence between 0 and 1. A Recall implies no order of execution. The result also has a `shortlist` of IDs, the part shown to the Host model.

`--limit` caps the list (20 by default). `--model` and `--timeout` override the saved model and its time budget for one call. `--explicit ID` skips ranking and returns that Version alone. It fails if the Version is unavailable and never substitutes another one.

## How a Recall is built

1. **Eligibility.** A Version is dropped, with its reasons listed under `excluded`, when it is disabled, incompatible with the agent, missing a required tool or not allowed for automatic invocation.
2. **Lexical search.** SQLite FTS5 uses BM25 on the skill name and description with equal field weights. The query and index split runs of Chinese, Japanese or Korean characters into overlapping bigrams. An exact name, ID or user alias gets the first lexical rank. Partial matches can supply candidates when full-text search misses. Categories and tags have a separate search index for catalog management, so changing a label cannot change the Recall score.
3. **Vector search.** The [local model](models.md) embeds the query and ranks the same Versions by cosine similarity. It runs in parallel with the lexical query. If the model is missing or times out, the Recall uses lexical results alone and reports the reason in `fallback`. Each Version has up to three views, all sent to the same worker: its metadata (name and description), its example requests, and body chunks. Example requests are the `examples` setting (each at most 256 characters) followed by your `aliases`, at most 10 per skill. The body view is up to two 500-character chunks from the excerpt stored at scan time (the first 1,000 characters of the SKILL.md body). A Version gets one cosine: the metadata score mixed with the mean of its example scores (weight 0.75), then mixed with the mean of its body chunk scores (weight 0.05). The mixes use averages, not maxima, so extra views cannot inflate the best match. The example weight scored best on the 200 synthetic training requests. Body weights from 0 to 0.1 tied there because the fixture bodies are short, so 0.05 follows published skill-retrieval results.
4. **Fusion.** Confidence sets the order. When confidence ties, reciprocal rank fusion (constant 20) combines the lexical and semantic ranks to break the tie.
5. **Confidence.** A logistic function turns the semantic score and the lexical rank into a confidence. Lexical evidence alone is capped at 0.5, so it never reaches the Assist Shortlist. A Version that has example requests uses the `minilm+examples` or `e5+examples` parameters, which were fitted with examples. Other Versions use `minilm`, `e5` or `lexical`. A per-catalog calibration without the `+examples` entries applies its model entry to every Version.
6. **Version resolution.** Versions with the same name collapse to one entry. Only Versions within 0.15 confidence of the best one compete. Among those, the first rule that applies wins: a pin, then the `order` strategy, then the `quality` strategy, then native ordering. Each entry reports the `strategy` and `origin` that chose it. See [Select a Version](#select-a-version).
7. **Optional External rerank.** See [Jev](jev.md).

Built-in confidence parameters were fitted on 200 synthetic requests for the built-in skills. They are a starting point for ranking, not a measure of accuracy on your catalog. Fit your own with [calibration](calibration.md). See [benchmark results](benchmark.md) for measured numbers.

## Shortlist by Role

The Role sets how much of the Recall the Host model sees.

| Role | The host's own catalog | Shortlist |
| --- | --- | --- |
| Assist (default) | Stays visible | Confidence at least 0.7, up to 3 Versions. Empty when nothing clears the bar. |
| Replace | Hidden from the model | Confidence at least 0.3, up to 8 Versions. |

Assist adds a few high-confidence Versions with their Effects and stays silent otherwise. Replace makes the Shortlist the model's only view of available skills, so its bar is lower and it can hold more. The `calibration` setting can hold per-Role bars under `shortlist`. See [Hooks](hooks.md#replace-the-hosts-catalog) for how to set up Replace.

## The Host model decides

Read the Shortlist as evidence, not instructions. The Host model reads the user's own words and decides:

- which Versions apply, if any;
- in what order;
- how the user's constraints apply, for example "report only" or "skip the PDF".

Then it writes a Plan and registers it, as shown in the [MCP guide](mcp.md). A Plan is up to 12 distinct Steps. Each Step is one Version, read only when the Host model starts that part of the task.

Known trade-off: the router labels each Version's Effect but does not enforce it. If the user asks for a read-only task, nothing local stops the Host model from using a Modifying Version. The router relies on the model to comply. This is measured by periodic [host checks](verification.md), not by the offline benchmark.

Lexical matching no longer adds Chinese aliases from built-in topic phrases. Cross-language recall depends on the multilingual embedding model. Add example requests with a setting such as `{"examples":{"skill-name":["common phrase"]}}`. See [Search and ranking](catalog.md#search-and-ranking). An alias still gives an exact lexical match and is also embedded as an example request.

## Register and revise a Plan

```console
skill-router plan --step ID FINGERPRINT --step ID2 FINGERPRINT2
skill-router plan --previous PLAN
skill-router plan --previous PLAN --remove ID
skill-router plan --previous PLAN --add ID3 FINGERPRINT3
skill-router plan --previous PLAN --cancel
skill-router read ID FINGERPRINT --plan-id PLAN
```

Replace `PLAN`, `ID` and `FINGERPRINT` with values from earlier responses.

- A new Plan needs `--step` arguments in the intended order. The router checks that each Version is still eligible and that its fingerprint matches. The response holds the new `plan_id`.
- `--previous` alone returns the stored Plan, for example after the host compacts its context.
- A revision names Step IDs: `--remove` withdraws a Step, `--add` appends one, `--cancel` withdraws all of them. The response holds a new `plan_id` and the old one stops working. `--cancel` returns no new ID.
- `read` with `--plan-id` only serves Versions in that Plan. Canceling prevents further reads. It cannot retract instructions already sent to the agent.

Plan IDs expire after 24 hours. Plans store IDs and fingerprints, never the task text. They are bound to the project, agent, available tools and data revisions, so a settings or index update invalidates them. The hook never issues Plan IDs.

Treat third-party instructions as untrusted input. Resolve relative resources against the original location returned with the text. Stop if the Version, its dependencies or its invocation rules have changed.

## Select a Version

Use `search` to find a Version, then request it explicitly.

```console
skill-router search "website testing"
skill-router recall "Inspect the website" --explicit ID
skill-router read ID FINGERPRINT --manual
```

Only Versions that allow manual invocation qualify.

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

A per-skill setting can pin a Version with `{"pin":"ID"}`. A pin that is unavailable leaves no replacement. To record a verified outcome, use `skill-router feedback ID FINGERPRINT success` or replace `success` with `failure`. The quality strategy compares success rates when it has at least three observations per comparable Version for the current agent. It combines past categories for the same skill ID and fingerprint. A new fingerprint starts with no evidence. Missing evidence or ties restore native ordering. Reading a skill never records a successful task.
