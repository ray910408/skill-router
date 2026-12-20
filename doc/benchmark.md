# Offline routing benchmark

The first evaluation used [revision 858053f](https://github.com/ray910408/skill-router/commit/858053f2e691e69a7f88206ed686fa16ffa1c619) with a frozen set of 20 fictional skills and 100 unseen queries. A separate 30-query tuning set reached 30/30 in each mode. None of the three evaluation runs used fallback or external inference. See the [full results and failure IDs](results/initial.json) and [case definitions](cases.md).

## Initial results

| Search | Exact ordered reads | Top-three step recall | False positives | Forbidden selections | Warm routing p50 / p95 | Cold start |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| BM25 and aliases | 72/100 | 85/104 | 5/24 | 9/100 | 16.2 / 22.7 ms | 26 ms |
| Plus MiniLM | 73/100 | 97/104 | 5/24 | 9/100 | 27.1 / 34.8 ms | 1,638 ms |
| Plus E5 | 72/100 | 95/104 | 5/24 | 9/100 | 28.3 / 34.4 ms | 2,120 ms |

With MiniLM, 24 of 40 Traditional Chinese tasks, 32 of 37 English tasks and 17 of 23 mixed-language tasks matched exactly. Among multi-step tasks, 11 of 18 matched. The largest practical risk was selecting an editing workflow for a read-only task. Other errors involved negation, input files mistaken for outputs, and indirect wording.

Both vector runs retained all required skills in the unbounded candidate list for all 76 positive tasks. This is expected for a full vector scan. It does not mean the top results were always correct. The one-case difference in exact matches does not establish that MiniLM is better. Keep the initial MiniLM setting until broader evidence is available.

## Reproduce

Use Python 3.13, the [pinned local models](models.md), and the commands below. Omit `--token-table` if you do not need token estimates. Obtain the [public o200k_base table](https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken) separately. The CLI verifies its SHA-256 against the value published with tiktoken 0.13.0 before loading it.

```powershell
python -m pip install -e ".[semantic,benchmark]"
$env:SKILL_ROUTER_MODELS = (Resolve-Path '.local/models').Path
skill-router benchmark --dataset evaluation --models off minilm e5 --token-table .local/o200k_base.tiktoken
```

The command creates a temporary project and a separate SQLite index. The CLI prints JSON and replaces the latest report next to the selected database, with a `.benchmark.json` suffix. The dashboard reads this file. The test never runs a skill's instructions or sends a task to a live model.

## What the numbers measure

- Exact match compares the full ordered list returned by version-checked reads with the labels. Additional skills count as errors. The top-three metric counts individual required steps. False positives count requests that should have selected no skills.
- Each model starts a fresh inference process and runs one warm-up query before timing individual cases. Cold time includes that warm-up and vector creation. Warm p95 uses nearest rank, with at least 50 samples. Read times are separate. These measurements exclude agent reasoning and actual task execution.
- The reference machine ran Windows AMD64 with Python 3.13.9 and SQLite 3.51.0. The model runtime, weights and tokenizer are recorded in the results and [model guide](models.md).
- A synthetic JSON list of names and descriptions used 804 tokens. The MiniLM run averaged 39.41 tokens for the hook, 78.11 for step metadata and 128.23 for skill text. These components omit the host's own catalog, protocol framing, tool schemas, repeated messages and cache accounting. The catalog may remain present after installation. Do not subtract these values to claim savings.
- Each query uses a new plan ID. Token estimates can vary slightly with these identifiers. The fee field covers router inference only. Local runs made zero billable requests. Real provider costs, host token totals and task success are unmeasured.
