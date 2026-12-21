# Classification policy comparison

Skill categories and Effects come from local embeddings and structured metadata. No keyword, phrase or regular-expression rule reads a name or description, in any language ([ADR 0001](adr/0001-router-recalls-host-model-plans.md)). A scan embeds `name: description` (up to 4,096 characters) of every skill and compares it with one short English description of each of the 22 categories in [`classify.py`](../skill_router/classify.py), and with two descriptions of Read-only and Modifying work.

- **Category.** The best category is proposed when its cosine similarity reaches the model's floor and its lead over the second category reaches the margin. Otherwise the reason is `uncertain` and the category stays empty. A lead at or above the higher `high` margin makes the category confident.
- **Effect.** An author's `effect` frontmatter wins and cannot be reviewed. A Claude-style `allowed-tools` list made only of read tools gives Read-only, and one that includes Write, Edit, MultiEdit or NotebookEdit gives Modifying. Otherwise the lead of the Read-only description over the Modifying description must reach the Effect margin in either direction. A Modifying proposal is confident. A Read-only proposal is confident only above the larger `read_only` lead, because a wrong Read-only label could mislead the Host model.
- **Policies.** `auto` applies every proposal. `smart` applies one only when both its category and its Effect are confident and queues the rest. `manual` queues everything. With `model` set to `off`, a missing model or a custom model, nothing is proposed (`no_model`) and every skill waits for a reviewer.

## Fit the limits

```powershell
$env:SKILL_ROUTER_MODELS = (Resolve-Path '.local/models').Path
python scripts/fit_classification.py
```

[The fit script](../scripts/fit_classification.py) tries thresholds halfway between neighboring observations. Category limits use only the [40 calibration skills](../tests/fixtures/classification.json): the floor and margin maximize correct labels (an empty label is correct for a skill outside the taxonomy), then minimize wrong ones, and `high` is the smallest margin with no wrong assignment. Effect limits use only the 20 benchmark skills in [`skills.json`](../skill_router/data/skills.json) with the gold labels in [`effects.json`](../skill_router/data/effects.json). Neither the [holdout fixture](../tests/fixtures/classification_holdout.json) nor `blind.json` was used.

| Model | Floor | Margin | High | Effect margin | Read-only lead |
| --- | ---: | ---: | ---: | ---: | ---: |
| MiniLM | 0.4653 | 0.0291 | 0.0826 | 0.0165 | 0.2457 |
| E5 | 0.8502 | 0.0003 | 0.0023 | 0.0024 | 0.0078 |

## Reproduce

```powershell
python scripts/measure_classification.py --model minilm
python scripts/measure_classification.py --dataset holdout --model e5
python -m pytest -q tests/test_measure_classification.py
```

Each policy starts with a separate disposable project, skill directory and SQLite catalog. The script fails if a requested model falls back. `accuracy` is the share of skills whose active category matches the label after the initial scan, `proposal_accuracy` the share whose proposal matches it.

## Results

Measured with Python 3.13 on Windows. "Before" is the rule classifier this change removed. Its rules were revised after the holdout's first evaluation, so its holdout numbers are not an unseen-data measurement; that first evaluation is kept in [the original results](results/classification-holdout.json).

| Dataset | Model | Before: `auto` accuracy | After: `auto` accuracy | After: wrong `auto` | After: `smart` applied | After: wrong `smart` |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Calibration (40) | off | 97.5% | 15.0% | 0/0 | 0 | 0 |
| Calibration (40) | MiniLM | 100% | 95.0% | 1/33 | 24 | 0 |
| Calibration (40) | E5 | 97.5% | 97.5% | 1/34 | 27 | 0 |
| Holdout (56) | off | 100% | 21.4% | 0/0 | 0 | 0 |
| Holdout (56) | MiniLM | 100% | 75.0% | 7/39 | 13 | 0 |
| Holdout (56) | E5 | 98.2% | 64.3% | 5/31 | 25 | 5 |

Without a model every proposal is empty, so accuracy equals the share of skills outside the taxonomy. On the holdout, MiniLM's confident proposals stayed correct, while E5's very small calibrated lead let five wrong categories through under `smart`. Every manual correction persisted across a rebuild in all runs.

On the 20 benchmark skills, the scan's Effect under `smart` matched the gold label for 16 with MiniLM and 19 with E5. The rest stayed unknown and pending, and no wrong Effect was applied. Under `auto`, MiniLM labeled `qa` and `unit-tests` Read-only and E5 labeled `qa` Read-only. The Effect limits were fitted on these same 20 skills, so these are in-sample numbers.

The labels model a reviewer with perfect knowledge of the intended category. Tags, human review time, accuracy on natural catalogs and host behavior remain unmeasured.
