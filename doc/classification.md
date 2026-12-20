# Classification policy comparison

The original calibration on 40 synthetic skills used [the first semantic classifier](https://github.com/ray910408/skill-router/commit/9ab66840a0f3e7c07c6d99045ee4ddbcc50001cb). With rules alone, `smart` assigned 20 categories and queued 20 reviews. `auto` assigned 26 categories and left 14 skills unclassified. `manual` queued all 40 skills. Every applied manual category survived a file update and rebuild. All corrected skills returned to the review queue after the update.

## Reproduce

Run from the repository root with Python 3.13 and the project's PyYAML dependency installed.

```powershell
python scripts/measure_classification.py
python -m pytest -q tests/test_measure_classification.py
```

The script reads the checked-in synthetic labels and prints aggregate JSON. Each policy starts with a separate disposable project, skill directory and SQLite catalog. The default run uses only custom-source discovery and the local lexical classifier. The temporary directories are removed after each comparison. [Fixtures](../tests/fixtures/classification.json) · [Measurement script](../scripts/measure_classification.py)

## Results

Measured with Python 3.13.9 on Windows. Assignment and pending percentages use all 40 cases as the denominator.

| Policy | Automatic | Pending | Unclassified outside review | Wrong automatic assignments | Corrections needed | Applied | Persisted | Reopened | Remaining |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `smart` | 20 (50%) | 20 (50%) | 0 | 0/20 (0%) | 14 | 14 | 14 | 14 | 0 |
| `auto` | 26 (65%) | 0 (0%) | 14 | 0/26 (0%) | 8 | 8 | 8 | 8 | 0 |
| `manual` | 0 (0%) | 40 (100%) | 0 | 0/0 (unavailable) | 34 | 34 | 34 | 34 | 0 |

## Optional semantic suggestions

Install the [model artifacts](models.md) and use the same project environment for each run. The script fails if a requested model falls back during either scan.

```powershell
$env:SKILL_ROUTER_MODELS = (Resolve-Path '.local/models').Path
python scripts/measure_classification.py --model minilm
python scripts/measure_classification.py --model e5
```

The models see only skills that received no rule match. For each skill the input is `name: description`, limited to 4,096 characters. Each category has one reference text built from its path, tags and bilingual phrases. Both the top cosine similarity and its lead over the next score must reach the thresholds below. These cutoffs use the 40 examples above as calibration data. They are separate from routing thresholds.

| Model | Minimum similarity | Minimum lead | Suggestions on 14 unmatched skills | Correct suggestions | Total assigned by `auto` |
| --- | ---: | ---: | ---: | ---: | ---: |
| MiniLM | 0.47 | 0.055 | 4 | 4 | 30/40 |
| E5 | 0.84 | 0.015 | 4 | 4 | 30/40 |

Each model recovered four of the eight unmatched skills that had a category. Both abstained on the six unmatched skills outside the taxonomy. With `auto`, four categories still needed correction. All four corrections survived a rebuild. With `smart` and `manual`, the suggestions appeared in the queue and the automatic counts stayed at 20 and zero respectively. These calibration results cannot predict accuracy on a new catalog. See the [configuration guide](catalog.md#suggest-categories-for-unfamiliar-skills) before changing a source policy.

## First evaluation on unfamiliar names

At [9ab6684](https://github.com/ray910408/skill-router/commit/9ab66840a0f3e7c07c6d99045ee4ddbcc50001cb) an independent fixture author supplied [56 additional skills](../tests/fixtures/classification_holdout.json) from the category list without seeing the classifier or the calibration examples. Each category had one English and one Traditional Chinese description. Twelve additional skills were outside the taxonomy. We standardized the label paths before scoring and left the names and descriptions as written. See the [original results](results/classification-holdout.json).

| Classifier under `auto` | Assigned | Correct | Wrong | Empty | Corrections needed |
| --- | ---: | ---: | ---: | ---: | ---: |
| Rules | 29 | 24 | 5 | 27 | 22 |
| Rules with MiniLM | 33 | 27 | 6 | 23 | 19 |
| Rules with E5 | 35 | 27 | 8 | 21 | 20 |

Of the 27 entries without a rule match, MiniLM made three correct suggestions and one incorrect suggestion. E5 made three correct suggestions and three incorrect suggestions. Four of the five wrong rule matches came from descriptions that assigned work elsewhere or explicitly ruled it out. The fifth confused physical access to a meeting room with digital accessibility. Every manual correction persisted across a rebuild.

None of these names matched a curated skill name. Both `smart` and `manual` therefore queued all 56 for review, even when a proposal was available. Keep `smart` as the default and check the purpose of unfamiliar skills before accepting a batch. The limited sample does not establish that switching models improves precision.

To reproduce the original results, use [the first complete evaluation checkout](https://github.com/ray910408/skill-router/commit/feeac4999d74240a364813570584ffdf6dedc474). The fixture digest in this report uses UTF-8 with LF line endings, as stored in Git. Later runs measure regression on known examples.

```powershell
python scripts/measure_classification.py --dataset holdout
python scripts/measure_classification.py --dataset holdout --model minilm
python scripts/measure_classification.py --dataset holdout --model e5
```

## Method

- Automatic counts the nonempty primary categories immediately after the initial scan. Pending counts the items queued at that point. Unclassified counts empty categories outside that queue.
- Wrong automatic assignments counts assigned categories that differ from the expected label. The error rate divides that count by automatic assignments. A zero denominator produces JSON `null`.
- Corrections needed counts every mismatch between the active category and the expected label. An empty label means the item should remain without a category. A queued item can already match an empty label.
- The script previews and applies the expected category in one batch. When a category should be empty, the script uses `clear_category` and counts the cleared items. This run needed zero clear operations. The automated tests include a separate wrong assignment that does need clearing.
- The script appends the same sentence to each skill body and rebuilds with a fresh Router instance. It checks that every content fingerprint changed and counts applied categories still active as persisted. Reopened counts corrected skills that returned to the queue. Remaining counts every category mismatch after the rebuild. The script returns a nonzero exit code if any applied category fails to persist.

The labels model a reviewer with perfect knowledge of the intended primary category. The run measures the current lexical rules on this fixture and a body update that preserves the documented purpose. Tags, human review time, accuracy on natural catalogs and host behavior remain unmeasured.
