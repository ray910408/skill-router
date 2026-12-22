# Offline routing benchmark

Separate experiments cover [classification and review](classification.md) and [CLI request sizes](host-measurements.md).

## Recall across catalogs

The ranker now uses standard BM25 on names and descriptions. Categories and tags
have a separate catalog index. This removes field weights and prevents an unrelated
label edit from changing vocabulary statistics or Version selection. We refitted
[the coefficients](../skill_router/data/confidence.json) on the same 200 synthetic
training requests. The Role thresholds stayed fixed.

The [transfer fixture](../tests/fixtures/transfer.json) has 24 new skills, 72 requests
and 68 required steps. None of its skill names or queries occur in the training set.
It includes 32 Traditional Chinese, 30 English and 10 mixed requests. Its canonical
digest starts with `d66fc5947b02`. The fixture was frozen before comparison and was
excluded from fitting. These are synthetic cases. They measure retrieval, not whether
a host completes the task.

| Transfer, baseline `497bbb7` → updated | Top three / 68 | Assist / 68 | Replace / 68 | Assist p95 (ms) |
| --- | ---: | ---: | ---: | ---: |
| Lexical | 34 → 35 | 0 → 0 | 21 → 21 | 5.11 → 5.80 |
| MiniLM | 68 → 68 | 28 → 31 | 54 → 55 | 12.40 → 12.78 |
| E5 | 66 → 66 | 17 → 18 | 29 → 28 | 14.99 → 14.24 |

Assist stayed silent on all 12 requests labeled `none` in both revisions. It showed
a forbidden skill on one E5 request and none with MiniLM. Replace remained silent
on 11 of 12 with both models. The transfer timings are single runs on Windows x64
with a warm model. Small differences can reflect machine load.

The table below sums counts across transfer, blind, workflows, holdout and evaluation
(372 requests, 426 required steps). Each request contributes once. The four original
sets are regression checks. All runs used local inference with zero fallbacks.

| Assist | Top three / 426 | Top five / 426 | Required steps shown / 426 | Requests showing a forbidden skill |
| --- | ---: | ---: | ---: | ---: |
| Lexical | 272 → 274 | 282 → 282 | 0 → 0 | 0 → 0 |
| MiniLM | 374 → 374 | 408 → 406 | 195 → 196 | 26 → 25 |
| E5 | 363 → 365 | 391 → 390 | 142 → 144 | 21 → 20 |

MiniLM gained one top-three hit on workflows and lost one on evaluation. E5 showed
one additional forbidden skill on blind. These small changes do not establish a
general accuracy improvement. The main benefit is that managing the catalog no
longer changes retrieval evidence.

```console
python scripts/measure_transfer.py --role assist
python scripts/measure_transfer.py --role replace
python scripts/fit_confidence.py --dataset synthetic
```

The fit command prints the bundled JSON values. To evaluate the baseline, use this
same measurement script and fixture against that checkout. Use `skill-router benchmark`
with each original dataset for the remaining counts.

## Example requests

Vector search can embed a second view per skill: example requests (the `examples` setting and aliases). See [Search and ranking](catalog.md#search-and-ranking). The baseline is the PR 7 branch (`9409788`). The counts cover the same five sets as above (372 requests, 426 required steps). The transfer set alone has 68 steps and 12 `none` requests. Overall there are 41 `none` requests. Each cell reads "transfer | all five". Runs used Windows x64, warm local models and zero fallbacks.

The example fixtures [builtin.json](../tests/fixtures/examples/builtin.json) and [transfer.json](../tests/fixtures/examples/transfer.json) have 5 requests per skill (2 Traditional Chinese, 2 English, 1 mixed). A separate model wrote them from skill names and descriptions only and never saw a benchmark request.

Without examples, every count below equals the baseline, and `scripts/measure_recall.py --baseline` found identical Recall outputs at 20, 256 and 1,024 skills.

| Assist unless noted | MiniLM baseline | MiniLM with examples | E5 baseline | E5 with examples |
| --- | ---: | ---: | ---: | ---: |
| Top three | 68 \| 374 | 66 \| 388 | 66 \| 365 | 65 \| 381 |
| Top five | 68 \| 406 | 67 \| 413 | 68 \| 390 | 68 \| 411 |
| Required steps shown | 31 \| 196 | 41 \| 223 | 18 \| 144 | 12 \| 138 |
| Replace, required steps shown | 55 \| 288 | 57 \| 314 | 28 \| 220 | 22 \| 209 |
| Requests with a forbidden skill | 0 \| 25 | 1 \| 21 | 1 \| 20 | 1 \| 19 |
| Silent on `none` | 12 \| 41 | 12 \| 41 | 12 \| 41 | 12 \| 41 |
| Replace, silent on `none` | 11 \| 40 | 10 \| 38 | 11 \| 39 | 12 \| 39 |

Top-three hits per set, baseline → with examples:

| Set | MiniLM | E5 |
| --- | ---: | ---: |
| Transfer | 68 → 66 | 66 → 65 |
| Blind | 68 → 75 | 70 → 74 |
| Workflows | 88 → 91 | 83 → 89 |
| Holdout | 58 → 59 | 60 → 60 |
| Evaluation | 92 → 97 | 86 → 93 |

With examples, ranking improves on the four built-in sets (top three +16 with MiniLM, +17 with E5). The unseen transfer catalog lost two top-three hits with MiniLM and one with E5. With MiniLM, the Shortlists show more required skills and fewer forbidden ones. With E5, the Shortlists become slightly smaller. These results do not measure task completion.

The example requests and the benchmark requests were both written by language models, so two checks look for shared phrasing. First, the requests share little text with the examples: the character-trigram Jaccard similarity between a request and the closest example of its own required skill has a median of 0.089, against 0.090 for the closest example of any other skill, and no pair reaches 0.5. Second, another model rewrote all 372 requests as terse chat messages (fragments, abbreviations, colloquial Chinese, different verbs) while keeping every task, negation and file name. The gain held:

| Rewritten requests, all five sets | MiniLM baseline | MiniLM with examples | E5 baseline | E5 with examples |
| --- | ---: | ---: | ---: | ---: |
| Top three | 371 | 382 | 366 | 386 |
| Required steps shown | 171 | 207 | 117 | 141 |
| Requests with a forbidden skill | 24 | 27 | 17 | 14 |

The rewrite came from a language model too, so it reduces but does not remove the shared-author bias. On the rewritten requests, MiniLM with examples showed a forbidden skill on three more requests.

The example weight was compared on the 200 synthetic training requests only. The table shows top-three hits out of 217 required steps (MiniLM / E5):

| Example weight | 0.25 | 0.5 | 0.75 | 1.0 |
| --- | ---: | ---: | ---: | ---: |
| With examples | 200 / 194 | 201 / 196 | 204 / 196 | 200 / 197 |

Taking the maximum over views was considered and rejected. In an earlier version that also embedded body chunks, MiniLM showed a forbidden skill on 53 requests instead of 25 with the parameters fitted without examples, and the unseen transfer catalog lost top-three hits. A separate fit made the no-example case nearly silent. The router averages the example scores instead.

Body excerpts were tried and removed. Each skill embedded up to two 500-character chunks from the first 1,000 characters of its SKILL.md body, mixed in at weight 0.05. On a catalog of 262 real installed skills (median body 16.8 KB), with 42 requests written from descriptions, 42 requests that need knowledge found only in the body and 21 real user prompts paired with the Skill the host invoked, body weights 0, 0.05 and 0.2 gave these top-three hits (MiniLM / E5):

| Requests | Body 0 | 0.05 | 0.2 |
| --- | ---: | ---: | ---: |
| From descriptions (42) | 37 / 33 | 37 / 34 | 36 / 34 |
| Need the body (42) | 20 / 16 | 21 / 16 | 22 / 17 |
| Real prompts (21) | 3 / 1 | 3 / 1 | 5 / 2 |

The excerpt barely helped and doubled the embedded texts, which raised the 1,024-skill p95 by about a quarter without examples.

### What the example writer reads

`skill-router examples --prompt` used to send each skill's name and the first 300 characters of its description, or `[withheld]` when the description held a slash that looked like a path, such as `SAML / OAuth` or `/hunt` (69 of these 262 skills). It now sends the full description. Sending the whole SKILL.md was also tried. One model wrote five examples per skill from each input, for the same 262 skills and requests as above. It declined one skill in the whole-file set. Each cell reads "no examples / cut description / full description / whole file".

| Top three | MiniLM | E5 |
| --- | ---: | ---: |
| Requests from descriptions (42) | 37 / 39 / 40 / 37 | 34 / 38 / 40 / 38 |
| Requests that need the body (42) | 20 / 20 / 20 / 21 | 16 / 18 / 19 / 16 |
| Real prompts (21) | 3 / 5 / 5 / 5 | 1 / 4 / 4 / 3 |
| Assist, wanted skill shown (105) | 36 / 39 / 34 / 34 | 34 / 29 / 29 / 26 |
| Assist, other skills shown | 34 / 19 / 15 / 12 | 16 / 14 / 14 / 14 |

Examples helped the ranking a little on this larger catalog and mostly reduced wrong suggestions with MiniLM. The full description put one (MiniLM) and three (E5) more wanted skills in the top three than the cut one, but with MiniLM Assist showed five fewer wanted skills. Each set was written once, so differences this small can be chance. Whole files did not beat descriptions and cost about 15 times as many model tokens (2.9 million against 0.2 million, including agent overhead). Taking the best one, two or three examples instead of the mean gave no consistent gain either.

### Queries written by the Host model

The hook can only match the user's latest message. Through `recall_skills`, the Host model writes the query and knows the conversation. A model (Claude Sonnet) received up to six earlier messages and the tool description, and wrote its calls for the 21 real prompts and for 40 multi-step benchmark requests (100 required skills). It ran three times per wording. The real prompts use the 262-skill catalog, the multi-step requests the built-in one. No examples were set for either.

| Average of three runs | MiniLM | E5 |
| --- | ---: | ---: |
| Real prompts, top three: latest message only | 3 | 1 |
| Real prompts, top three: earlier wording | 8.0 | 6.3 |
| Real prompts, top three: current wording | 8.3 | 9.0 |
| Multi-step, first result: whole request in one call | 36 | 38 |
| Multi-step, first result: earlier wording | 87.0 | 86.7 |
| Multi-step, first result: current wording | 92.0 | 94.0 |

Most of the gain comes from the Host model writing the query at all. The current wording mainly makes it write in English, like most of the skill descriptions. With the earlier wording two of three runs wrote mostly Chinese queries. The number of calls stayed about the same. This is a simulation: the model was told to make at least one call, so it does not show how often a host calls the tool. The language hint was added after looking at a first run on the same requests, so its small gain can be optimistic.

### Example latency

Latency for MiniLM, p95 in ms over 80 warm blind requests:

| Skills | PR 7 | No examples | 5 examples per skill |
| --- | ---: | ---: | ---: |
| 20 | 13.33 | 13.55 | 13.44 |
| 256 | 19.94 | 19.51 | 25.03 |
| 1,024 | 38.83 | 41.20 | 64.64 |

PR 7 and no examples ran as pairs in one process each, with identical outputs. With examples, the first Recall embeds every example once: it took 2.0 s, 10.8 s and 39.2 s at the three sizes. See [Search and ranking](catalog.md#search-and-ranking). These are single runs on one machine, and small differences can reflect load.

```console
python scripts/fit_confidence.py --examples tests/fixtures/examples/builtin.json
python scripts/fit_confidence.py --examples tests/fixtures/examples/builtin.json --weights 0.25 0.5 0.75 1
python scripts/measure_transfer.py --examples tests/fixtures/examples/transfer.json
skill-router benchmark --dataset blind --examples tests/fixtures/examples/builtin.json
```

## Earlier Recall without rules

**Without hand-written rules, the router recalls fewer of the needed skills than the tuned rules did.** On 80 blind requests, the needed skill was in the top three for 85% of steps with MiniLM and 88% with E5. The rule-based router reached 95% and 96%. The rules are gone because they matched only the phrasings they were tuned on (see [ADR 0001](adr/0001-router-recalls-host-model-plans.md)). A cross-encoder rerank did not close the gap and was not adopted; see [below](#cross-encoder-rerank-not-adopted).

The rule-based router read the exact expected skills for every request in the evaluation, holdout and workflow sets. Its rules had been adjusted after each of those sets was first scored, so none of them is unseen any more. A separate author wrote the [blind set](../skill_router/data/blind.json) from the 20 skill descriptions alone, without the code or other cases. It is the only unseen comparison. Both runs used the same skills and cases (fixture hash `41f62874955f`), no external requests and no fallbacks. See the [rule-based results](results/rules-baseline.json) and the [recall results](results/recall.json).

Recall is order-free: the router no longer chooses or orders skills. "Top-three recall" counts needed skills among the three highest-ranked Versions. "Shortlist recall" counts needed skills in the Shortlist that the hook shows the Host model. For the rule-based router, the Shortlist is the skills it selected.

| Blind set, 80 requests | Top-one recall | Top-three recall | Shortlist recall | Silent on no-skill requests | Requests showing a forbidden skill | Calibration error |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Rules, MiniLM | 75% | 95% | 75% | 8/8 | 3 | — |
| Recall, MiniLM, Assist | 60% | 85% | 46% | 8/8 | 7 | 0.010 |
| Recall, MiniLM, Replace | 60% | 85% | 60% | 8/8 | 7 | 0.010 |
| Rules, E5 | 71% | 96% | 72% | 8/8 | 3 | — |
| Recall, E5, Assist | 62% | 88% | 46% | 8/8 | 6 | 0.009 |
| Recall, E5, Replace | 62% | 88% | 58% | 7/8 | 11 | 0.009 |
| Rules, lexical only | 70% | 94% | 72% | 8/8 | 3 | — |
| Recall, lexical only, Replace | 55% | 66% | 55% | 3/8 | 8 | 0.019 |

With MiniLM, the largest losses were multi-step requests (11 of 16 had every needed skill in the top three) and Traditional Chinese requests (25/32, against 31/32 with rules). Lexical-only recall lost the most because the taxonomy's Chinese phrases no longer act as aliases. Assist shows a Version only at 0.7 confidence or more, so its Shortlist is small; Replace shows up to eight from 0.3. A forbidden skill in the Shortlist is not an error by itself: the Host model applies the user's exclusions, which only a live host test can measure.

Confidence is a logistic model fitted on [200 synthetic requests](../skill_router/data/synthetic.json) (`scripts/fit_confidence.py`). A model wrote them from the `calibrate --prompt` output for the 20 skills, without the code or other cases; a different model wrote the blind set. The fit did not use the blind set and the Shortlist bars did not change. The calibration error is the expected calibration error over all ranked Versions. A catalog can be recalibrated on requests the host model writes; see [calibration](calibration.md).

On the other three sets, top-three recall with MiniLM was 91% (holdout), 79% (workflows) and 89% (evaluation), against 96–98% with the tuned rules. E5 gave 92%, 75% and 82%.

### Calibration data

The first fit used the 30-request tuning set and was underconfident on unseen requests, so Assist hid many needed Versions. Refitting on the 200 synthetic requests changed MiniLM as follows. E5 changed by a few points either way.

| MiniLM, tuning fit → synthetic fit | Assist Shortlist recall | Replace Shortlist recall | Top-three recall | Calibration error |
| --- | ---: | ---: | ---: | ---: |
| Blind | 31% → 46% | 51% → 60% | 81% → 85% | 0.021 → 0.010 |
| Holdout | 34% → 53% | 58% → 70% | 91% → 91% | 0.021 → 0.007 |
| Workflows | 18% → 30% | 37% → 55% | 77% → 79% | 0.053 → 0.034 |
| Evaluation | 53% → 61% | 69% → 72% | 88% → 89% | 0.010 → 0.013 |

The larger Shortlist also shows more wrong Versions. On the blind set the Assist Shortlist held 45 Versions instead of 27, 37 of them needed instead of 25, and 7 requests showed a forbidden skill instead of 2. Every no-skill request still got an empty Assist Shortlist. With E5, Replace now stays silent on 7 of 8 no-skill requests instead of 4.

### Cross-encoder rerank, not adopted

[ADR 0002](adr/0002-shared-resident-daemon.md) planned a cross-encoder in the daemon. A multilingual MS MARCO model ([cross-encoder/mmarco-mMiniLMv2-L12-H384-v1](https://huggingface.co/cross-encoder/mmarco-mMiniLMv2-L12-H384-v1), quantized ONNX, revision `1427fd6`) scored each of the top 20 Versions against the request. It took about 10 ms per Version, 200 ms per prompt. These runs used the tuning-set calibration.

| Blind set, top-three recall | Without rerank | Cross-encoder order | Cross-encoder as a third confidence feature |
| --- | ---: | ---: | ---: |
| MiniLM | 81% | 71% | 85% |
| E5 | 88% | 71% | 84% |

Ordering by the cross-encoder alone lost recall on all four sets. As a third confidence feature fitted on the tuning set, it raised the MiniLM Assist Shortlist from 31% to 60%, but only because confidence rose overall: at the same number of wrong Shortlist Versions, recall was the same with and without it. With E5 it lowered top-three recall on the blind and holdout sets. The model was trained to match web passages, not short skill descriptions. The probe scripts are not in the repository.

### Hook latency

The resident [daemon](daemon.md) keeps the model loaded between prompts. Times include starting the hook interpreter, measured over 50 blind requests per model on Windows.

| Hook, p95 | Before, new process per prompt | After, warm daemon | First prompt, daemon starting |
| --- | ---: | ---: | ---: |
| Lexical only | 339 ms | 154 ms | 349 ms |
| MiniLM | 1,837 ms | 152 ms | 370 ms |
| E5 | 2,304 ms | 189 ms | 370 ms |

The first prompt starts the daemon and gets a lexical-only Recall. Earlier runs measured 168–259 ms warm and up to 608 ms for the first prompt; the spread reflects machine load.

### Native client comparison

On Windows x64 with Python 3.13.9 and Go 1.26.1, the optional [native client](hooks.md#optional-native-client) reduced warm hook latency. The Python baseline used revision `4ace290`. The comparison changed the transport only and kept the original embedding worker. Each backend ran the 80 blind cases and 50 warm hook submissions. Each native response matched the direct Recall response and none of the timed native requests fell back to Python.

| Backend | Python p50 / p95 (ms) | Native p50 / p95 (ms) | Recall@3, both | Assist shortlist recall, both |
| --- | ---: | ---: | ---: | ---: |
| Lexical | 189.5 / 213.9 | 33.3 / 38.7 | 66.25% | 0% |
| MiniLM | 200.7 / 209.3 | 43.5 / 50.3 | 85% | 46.25% |
| E5 | 207.3 / 235.6 | 43.0 / 49.8 | 87.5% | 46.25% |

One cold lexical launch took 593 ms with the native client and 515 ms with Python. In a separate comparison alternating five fresh daemon starts per client with lexical Replace, the median was 354 ms with the native client and 496 ms with Python. The stripped executable was 3,180,032 bytes. These local measurements exclude the host model's response time. Use the same benchmark command with and without `--native-hook` to repeat the comparison, and check that `mismatches` and `native_fallbacks` are 0 in each hook result.

The numbers above are from Windows. Starting a Python process costs a different amount on each platform, so the saving per prompt differs too. On a 4-vCPU Linux x64 cloud container with Python 3.13.18 and Go 1.24.7, lexical Assist ran the 80 blind cases and 50 warm hook submissions per client in two alternating rounds. The local models were not installed, so only the lexical backend was measured.

| Linux round | Python p50 / p95 (ms) | Native p50 / p95 (ms) |
| --- | ---: | ---: |
| 1 | 48.8 / 54.0 | 5.6 / 6.4 |
| 2 | 43.9 / 56.2 | 5.3 / 6.6 |

Both clients had 0 mismatches, the native client had 0 fallbacks, and Recall@3 was 66.25% for both. The native client saved about 40–50 ms per prompt on Linux, against about 155–175 ms for lexical on Windows. The single cold launches took 130 and 135 ms with Python and 91 ms with the native client. The stripped Linux executable was 2,924,836 bytes.

### Resident vector cache

Run `python scripts/measure_vectors.py` from the checkout with the local MiniLM files. To compare an earlier revision, copy the same script to its `scripts/` directory. Each size starts with a new worker and a new temporary cache, warms up once, then measures all 80 blind queries against distinct numbered descriptions. Timings include query encoding, worker IPC and cosine scoring. This measures scaling only. The numbered descriptions have no relevance labels.

| Documents | SQLite p50 / p95 (ms) | Resident p50 / p95 (ms) | Worker RSS before / after (MiB) |
| ---: | ---: | ---: | ---: |
| 20 | 8.68 / 10.63 | 7.74 / 9.52 | 573.5 / 572.3 |
| 256 | 16.57 / 18.77 | 8.48 / 10.52 | 577.6 / 574.9 |
| 1,024 | 56.31 / 58.19 | 11.07 / 13.21 | 579.9 / 577.5 |

The full ranking digests, including scores rounded to eight decimal places, matched at every size. The optional `psutil` reading sums the worker and its children after the last query. It includes the Windows Python launcher and model, may count shared pages twice and does not measure peak memory. The small RSS differences can reflect allocator variation.

On the 20-skill blind set, warm native hook p95 changed from 50.3 to 45.8 ms for MiniLM and from 49.8 to 50.9 ms for E5. Recall@3 and Assist shortlist recall stayed the same for both. These are separate runs on the same machine, with 50 timed submissions per backend.

The benefit grows with the number of eligible skills. With about 20, as in the blind set, the difference is within run-to-run variation. It becomes noticeable from a few hundred.

A separate in-process check scored synthetic 384-dimensional vectors from a warm SQLite cache on a 4-vCPU Linux x64 cloud container, without a model, query encoding or worker IPC. Medians of 15 runs per size:

| Documents | Python scoring loop (ms) | NumPy from SQLite (ms) | Resident (ms) |
| ---: | ---: | ---: | ---: |
| 1,024 | 22.5 | 21.5 | 0.95 |
| 2,048 | 66.9 | 45.8 | 1.55 |
| 4,096 | 127.1 | 95.7 | 4.8 |

Reading the vectors from SQLite dominates, so residency matters more than NumPy. Catalogs above the resident limits still use NumPy instead of the Python loop.

With the pinned MiniLM files on the same Linux container, `scripts/measure_vectors.py` compared the single 1,024-entry catalog with the four-catalog, 4,096-entry limits. Timings include query encoding and worker IPC.

| Documents | 1,024-entry limit p50 / p95 (ms) | 4,096-entry limit p50 / p95 (ms) |
| ---: | ---: | ---: |
| 20 | 9.52 / 13.38 | 9.07 / 12.36 |
| 256 | 8.97 / 14.51 | 9.51 / 13.24 |
| 1,024 | 11.42 / 15.20 | 11.33 / 14.44 |
| 4,096 | 164.50 / 226.81 | 19.70 / 24.53 |

The ranking digests matched at every size. The default sizes of the script now include 4,096 documents.

### Full Recall on larger catalogs

On Windows x64 (Python 3.13.9, SQLite 3.51.0, MiniLM), we timed 80 warm calls to
`Router.recall` per size. The baseline was `65b33ae`. Each request now resolves each
active custom root once and searches the full-text index once before filtering by
project. Equal scores still share a rank.

| Skills | Baseline p50 / p95 (ms) | Updated p50 / p95 (ms) | p95 reduction |
| ---: | ---: | ---: | ---: |
| 20 | 14.27 / 17.35 | 11.91 / 14.04 | 19% |
| 256 | 73.47 / 110.00 | 17.37 / 19.56 | 82% |
| 1,024 | 275.43 / 509.63 | 37.18 / 40.22 | 92% |

The harness repeats the 20 fixture descriptions with unique names under one custom
root, disables classification and uses the blind queries. Both revisions use the same
temporary index and paths so IDs and tie breaks match. The ranked entries, confidence,
Shortlists and exclusions matched for every query. There were no fallbacks or external
requests. The baseline ran first, with a fresh worker and an untimed warm-up for each
revision. These are scaling measurements on one machine. They exclude scanning, hook
startup, reading bodies and host reasoning. They do not measure accuracy on new skills.

With the same catalog schema in both checkouts, run

```console
python scripts/measure_recall.py --baseline ../skill-router-baseline --model minilm --sizes 20 256 1024
```

Omit `--baseline` for one checkout. The digest includes temporary IDs and is comparable
only within one pair. A different digest makes the paired run fail.

For direct E5 Recall on the original 20-skill fixture, the first p95 rose from 18.46 to 21.25 ms. Three additional pairs with alternating run order gave a median p95 of 18.00 ms before and 15.70 ms after. Each run had 80 warm requests with unchanged quality.

With 50 warm native hook submissions per backend, p95 fell from 39.02 to 30.64 ms
for lexical search, 47.86 to 43.05 ms for MiniLM and 48.87 to 46.87 ms for E5.
All responses matched direct Recall, with zero native fallbacks.

### Effect labels

Effect suggestions matched the hand labels for 16 of the 20 fixture skills with MiniLM; the other four stayed unknown pending review, none was wrong. The thresholds were fitted on these same 20 skills, so this is not an unseen estimate. See [classification](classification.md).

### Reproduce

```powershell
$env:SKILL_ROUTER_MODELS = (Resolve-Path '.local/models').Path
python scripts/fit_confidence.py  # prints the bundled confidence parameters
python scripts/fit_confidence.py --examples tests/fixtures/examples/builtin.json  # fits the +examples parameters
skill-router benchmark --db "$env:TEMP\bench.sqlite3" --dataset blind --models off minilm e5 --role assist --hook-samples 50
skill-router benchmark --db "$env:TEMP\bench.sqlite3" --dataset blind --models off minilm e5 --role replace
```

The sections below describe the rule-based router and its exact-order metric.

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
