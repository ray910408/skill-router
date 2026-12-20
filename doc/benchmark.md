# Offline routing benchmark

Separate experiments cover [classification and review](classification.md) and [CLI request sizes](host-measurements.md).

## Workflow stress test

**MiniLM improved from 22/60 to 29/60 exact matches** on the same 60 new requests. These include 40 ordered workflows. The [baseline](results/workflows-before.json) uses [33d54b1](https://github.com/ray910408/skill-router/commit/33d54b18cf46347838fe17b25773d5934e8fe5ae). The [updated results](results/workflows-after.json) use [7a1005f](https://github.com/ray910408/skill-router/commit/7a1005f020631d777947c1892a4efac65aee2c3a), which adds step-level retrieval, changes similarity thresholds and matches actions with objects. The comparison measures the combined change. Both versions used the same skills, labels, model files and runtime, with zero fallbacks and zero external inference requests.

| Search | Ordered reads out of 60 | Multi-step out of 40 | Step recall in first three | Warm p50 in ms | Warm p95 in ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| BM25 and aliases | 22 → 27 | 10 → 14 | 83/110 both | 16.0 → 16.9 | 26.0 → 27.5 |
| Plus MiniLM | 22 → 29 | 10 → 16 | 96/110 both | 34.0 → 36.8 | 51.0 → 52.5 |
| Plus E5 | 22 → 27 | 10 → 14 | 97/110 both | 38.3 → 45.0 | 49.6 → 64.4 |

All six runs selected a forbidden skill on 8/60 tasks and activated a skill for 4/10 requests that needed none. The updated MiniLM result still missed at least one step on 25 requests. Common errors involved indirect wording, canceled work and references to already prepared inputs. The results support reviewing proposed steps before relying on them for complex work. They do not show that the router can replace native discovery.

With MiniLM, estimated hook, step and body text rose from 334.75 to 372.95 tokens per request as more skills were read. These figures exclude host messages and tool schemas. Each version ran once on Windows, baseline first. The small timing differences may reflect machine load.

To reproduce the baseline, use a disposable checkout at the baseline revision. Copy only the later [workflows.json](../skill_router/data/workflows.json) over `skill_router/data/evaluation.json` in that disposable copy and run the evaluation command below from there. The old runner records the set as `evaluation`. In a separate checkout at the updated revision, use `--dataset workflows`. Both reports must have the same `fixture_hash` beginning with `33d0d66c287d`. Subsequent runs of these cases are regression checks.

## Second evaluation

At [revision 33d54b1](https://github.com/ray910408/skill-router/commit/33d54b18cf46347838fe17b25773d5934e8fe5ae), MiniLM selected the complete sequence in **46 of 60 new requests**. The two other backends each matched 44. All runs used the same 20 skills, no provider requests and no fallback. The [raw holdout results](results/holdout.json) include failure IDs and the environment. These are synthetic requests from a separate author using the same catalog. They cannot establish a production success rate.

| Search | Exact ordered reads | Top-three step recall | False positives | Forbidden selections | Warm routing p50 / p95 | Cold start |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| BM25 and aliases | 44/60 | 61/64 | 1/14 | 1/60 | 20.2 / 26.9 ms | 17 ms |
| Plus MiniLM | 46/60 | 63/64 | 1/14 | 1/60 | 31.4 / 40.9 ms | 1,660 ms |
| Plus E5 | 44/60 | 63/64 | 1/14 | 1/60 | 32.0 / 41.2 ms | 2,023 ms |

MiniLM matched 19/24 Traditional Chinese, 16/22 English and 11/14 mixed requests. It got 4/4 explicit requests and 5/6 contrast cases right, but only 4/12 multi-step tasks. The highest-ranked candidates often included a skill that the final decision omitted. The only forbidden selection was a meeting-minutes workflow for a one-sentence rewrite. Keep MiniLM as the provisional model. A two-case difference is weak evidence, and the lexical path has a much lower startup cost.

After reviewing the original errors, we changed read-only defaults, negation and bilingual phrases. At the same revision all three backends matched the original 100 cases in a [regression run](results/regression.json). This run measures known cases. Only the first run of each unseen set provides an estimate for new requests.

## First evaluation

The first evaluation used [revision 858053f](https://github.com/ray910408/skill-router/commit/858053f2e691e69a7f88206ed686fa16ffa1c619) with a frozen set of 20 fictional skills and 100 unseen queries. A separate 30-query tuning set reached 30/30 in each mode. None of the three evaluation runs used fallback or external inference. See the [full results and failure IDs](results/initial.json) and [case definitions](cases.md).

| Search | Exact ordered reads | Top-three step recall | False positives | Forbidden selections | Warm routing p50 / p95 | Cold start |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| BM25 and aliases | 72/100 | 85/104 | 5/24 | 9/100 | 16.2 / 22.7 ms | 26 ms |
| Plus MiniLM | 73/100 | 97/104 | 5/24 | 9/100 | 27.1 / 34.8 ms | 1,638 ms |
| Plus E5 | 72/100 | 95/104 | 5/24 | 9/100 | 28.3 / 34.4 ms | 2,120 ms |

With MiniLM, 24 of 40 Traditional Chinese tasks, 32 of 37 English tasks and 17 of 23 mixed-language tasks matched exactly. Among multi-step tasks, 11 of 18 matched. The largest practical risk was selecting an editing workflow for a read-only task. Other errors involved negation, input files mistaken for outputs, and indirect wording.

Both vector runs retained all required skills in the unbounded candidate list for all 76 positive tasks. This is expected for a full vector scan. It does not mean the top results were always correct. The one-case difference in exact matches does not establish that MiniLM is better. Keep the initial MiniLM setting until broader evidence is available.

## Reproduce

Use the linked revision for each result, Python 3.13, the [pinned local models](models.md), and the commands below. The first revision only supports tuning and evaluation. Omit `--token-table` if you do not need token estimates. Obtain the [public o200k_base table](https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken) separately. The CLI verifies its SHA-256 against the value published with tiktoken 0.13.0 before loading it.

```powershell
python -m pip install -e ".[semantic,benchmark]"
$env:SKILL_ROUTER_MODELS = (Resolve-Path '.local/models').Path
skill-router benchmark --dataset evaluation --db .local/evaluation.sqlite3 --models off minilm e5 --token-table .local/o200k_base.tiktoken
skill-router benchmark --dataset holdout --db .local/holdout.sqlite3 --models off minilm e5 --token-table .local/o200k_base.tiktoken
skill-router benchmark --dataset workflows --db .local/workflows.sqlite3 --models off minilm e5 --token-table .local/o200k_base.tiktoken
```

The command creates a temporary project and a separate SQLite index. The CLI prints JSON and replaces the latest report next to the selected database, with a `.benchmark.json` suffix. The dashboard reads this file. The test never runs a skill's instructions or sends a task to a live model.

## What the numbers measure

- Exact match compares the full ordered list returned by version-checked reads with the labels. Additional skills count as errors. The top-three metric counts individual required steps. False positives count requests that should have selected no skills.
- Each model starts a fresh inference process and runs one warm-up query before timing individual cases. Cold time includes that warm-up and vector creation. Warm p95 uses nearest rank, with at least 50 samples. Read times are separate. These measurements exclude agent reasoning and actual task execution.
- The reference machine ran Windows AMD64 with Python 3.13.9 and SQLite 3.51.0. The model runtime, weights and tokenizer are recorded in the results and [model guide](models.md).
- A synthetic JSON list of names and descriptions used 804 tokens. The initial MiniLM run averaged 39.41 tokens for the hook, 78.11 for step metadata and 128.23 for skill text. These components omit the host's own catalog, protocol framing, tool schemas, repeated messages and cache accounting. The catalog may remain present after installation. Do not subtract these values to claim savings.
- Each query uses a new plan ID. Token estimates can vary slightly with these identifiers. The fee field covers router inference only. Local runs made zero billable requests. Real provider costs, host token totals and task success are unmeasured.
