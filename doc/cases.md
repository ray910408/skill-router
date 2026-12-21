# Routing benchmark cases

The offline benchmark uses fictional skills, synthetic requests and labels assigned in advance. The author wrote the cases without reviewing the routing implementation or adjusting the labels to match model scores.

Each skill name appears once in the catalog. These cases measure which skills the router selects, their order and when it selects none. Measure version conflicts, permissions, actual host loading and task completion separately.

## Run an evaluation

1. Build the same candidate catalog from [skills.json](../skill_router/data/skills.json) for every run. It contains 20 skills with English names, descriptions and instructions. Descriptions range from 184 to 220 characters. The benchmark never executes the instructions.
2. Use only [tuning.json](../skill_router/data/tuning.json) and [synthetic.json](../skill_router/data/synthetic.json) to compare parameters, calibrate confidence and select model settings. The 200 synthetic requests were written by a model that read only the `calibrate --prompt` output for the built-in skills; they have no ID, language or kind labels.
3. Freeze the settings and code revision before running [evaluation.json](../skill_router/data/evaluation.json) once as a held-out test. Only the scorer can read the labels. Search and routing receive the current query and the shared catalog.
4. Record the actual backend, model revision, timeouts, fallback reasons and failed case IDs for each mode. If you change rules after inspecting evaluation errors, report subsequent runs as regression tests. Use a new held-out set to estimate performance on unseen cases.

After the first evaluation, the 100 cases became a regression suite. A separate author prepared [60 fresh requests](../skill_router/data/holdout.json) from the shared catalog and labeling instructions without seeing the router, evaluation queries or scores. The author used a tuning example for the file format. Use `--dataset holdout` to reproduce this second comparison.

We then used both sets for regression checks while developing step-level retrieval. Another author created the [workflow stress test](../skill_router/data/workflows.json) using only the 20 skill definitions and the requested mix of tasks. Its 40 multi-step requests, 10 contrasts, 5 negatives and 5 ordinary tasks require 110 steps. It deliberately emphasizes ordered workflows. Compare versions on this same set, since the proportions differ from the earlier sets.

## Dataset composition

| Set | Cases | Traditional Chinese | English | Mixed | 0 skills | 1 skill | 2 skills | 3 skills | 4 skills |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Tuning | 30 | 12 | 11 | 7 | 5 | 22 | 2 | 1 | 0 |
| Evaluation | 100 | 40 | 37 | 23 | 24 | 58 | 10 | 6 | 2 |
| Holdout | 60 | 24 | 22 | 14 | 14 | 34 | 7 | 4 | 1 |
| Workflows | 60 | 30 | 15 | 15 | 10 | 10 | 24 | 12 | 4 |

| Kind | Tuning | Evaluation | Labeling rule |
| --- | ---: | ---: | --- |
| `single` | 18 | 40 | One task, including goals described in everyday language. |
| `contrast` | 2 | 10 | A distinction between similar tasks, especially inspection versus permission to edit. |
| `explicit` | 2 | 8 | A request that names one skill explicitly. |
| `multi` | 3 | 18 | Several steps in order, including requests that name a skill along the way. |
| `negative` | 3 | 14 | A skill or domain appears in the request, but the user explicitly declines that workflow. |
| `none` | 2 | 10 | An ordinary question or simple text operation requiring no specialist skill. |

All four sets cover all 20 skills. The holdout includes 24 single tasks, 6 contrasts, 4 explicit selections, 12 multi-step tasks, 8 negatives and 6 ordinary requests. It has 64 required steps and 48 cases with forbidden labels. The `language` field uses `zh-TW`, `en` or `mixed`. A Traditional Chinese sentence can retain its `zh-TW` label when it includes a product name, filename, format or skill ID.

The evaluation set has 104 required steps. In 65 cases the labels also identify forbidden skills. The mix of case types helps expose changes in behavior. It cannot predict the distribution of real user requests.

## Labels and scoring

- `id` identifies the case. `query` contains the original request. Use normalized text only to detect duplicates and pass the original text to the router.
- `required` lists the full skill names in the order expected from the initial decision. An empty list means the router should select no skills. Exact sequence scoring counts any omission, extra selection or reversal as an error. Label any separate score that ignores order.
- `forbidden` lists skills that the user explicitly excludes or the router could easily select by mistake. Other extra skills still count against an exact match. Track appearances in the candidate list separately from actual selections.
- Measure top-three recall over cases with at least one required skill. Four-step cases cannot fit all their required skills into three slots, so also report complete recall over the wider candidate set. Use all 24 no-skill cases as the denominator for false selections on the evaluation set.

## Data checks

The initial checks covered all 130 case IDs and requests. They verified uniqueness, valid skill names, disjoint required and forbidden labels, step counts by case type and consistency with explicit mentions. The two sets had no duplicate requests after Unicode NFKC normalization, case folding and removal of punctuation and whitespace. These checks establish dataset consistency. They did not run the router or include independent human relabeling.

The automated tests check all 250 requests together for unique IDs, normalized prompt duplication, valid labels, coverage and disjoint required and forbidden sets. All requests and labels are synthetic.
