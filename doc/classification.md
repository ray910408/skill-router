# Classification policy comparison

On 40 synthetic skills, `smart` assigned 20 categories and queued 20 reviews. `auto` assigned 26 categories and left 14 skills unclassified. `manual` queued all 40 skills. Every applied manual category survived a file update and rebuild. All corrected skills returned to the review queue after the update.

## Reproduce

Run from the repository root with Python 3.13 and the project's PyYAML dependency installed.

```powershell
python scripts/measure_classification.py
python -m pytest -q tests/test_measure_classification.py
```

The script reads the checked-in synthetic labels and prints aggregate JSON. Each policy starts with a separate disposable project, skill directory and SQLite catalog. The benchmark uses only custom-source discovery and the local lexical classifier with semantic models disabled. The temporary directories are removed after each comparison. [Fixtures](../tests/fixtures/classification.json) · [Measurement script](../scripts/measure_classification.py)

## Results

Measured with Python 3.13.9 on Windows. Assignment and pending percentages use all 40 cases as the denominator.

| Policy | Automatic | Pending | Unclassified outside review | Wrong automatic assignments | Corrections needed | Applied | Persisted | Reopened | Remaining |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `smart` | 20 (50%) | 20 (50%) | 0 | 0/20 (0%) | 14 | 14 | 14 | 14 | 0 |
| `auto` | 26 (65%) | 0 (0%) | 14 | 0/26 (0%) | 8 | 8 | 8 | 8 | 0 |
| `manual` | 0 (0%) | 40 (100%) | 0 | 0/0 (unavailable) | 34 | 34 | 34 | 34 | 0 |

## Method

- Automatic counts the nonempty primary categories immediately after the initial scan. Pending counts the items queued at that point. Unclassified counts empty categories outside that queue.
- Wrong automatic assignments counts assigned categories that differ from the expected label. The error rate divides that count by automatic assignments. A zero denominator produces JSON `null`.
- Corrections needed counts every mismatch between the active category and the expected label. An empty label means the item should remain without a category. A queued item can already match an empty label.
- The script previews and applies edits to set the expected category. It separately attempts empty-category edits and records rejected clear operations. The current review API rejects an empty category, which leaves such a mismatch in the remaining count. This run needed zero clear operations.
- The script appends the same sentence to each skill body and rebuilds with a fresh Router instance. It checks that every content fingerprint changed and counts applied categories still active as persisted. Reopened counts corrected skills that returned to the queue. Remaining counts every category mismatch after the rebuild. The script returns a nonzero exit code if any applied category fails to persist.

The labels model a reviewer with perfect knowledge of the intended primary category. The run measures the current lexical rules on this fixture and a body update that preserves the documented purpose. Tags, human review time, accuracy on natural catalogs and host behavior remain unmeasured.
