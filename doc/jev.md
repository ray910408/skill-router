# Jev routing and privacy

Use `local` to keep the router's decisions on this machine. It requires neither the TypeSafe SDK nor a key. Use `hybrid` to let Jev review uncertain local choices, or `jev` to ask Jev to select from the eligible candidates.

## Authorize a request

The CLI requires an explicit `--mode hybrid` or `--mode jev`, an explicit `--privacy minimal`, `--privacy redacted` or `--privacy full`, and `--allow-external` together to authorize transmission. Choosing a mode or privacy level alone never authorizes an upload. Only add `--allow-external` when the user has approved sending this task and the permitted candidate data to TypeSafe. A live request can incur charges.

These examples show separate, explicitly authorized invocations. Choose the one appropriate for the task. For an offline test, use the [replay example](#offline-replay) instead.

```console
skill-router route "Run a load test" --mode hybrid --privacy minimal --allow-external
skill-router route "Export a PDF" --mode jev --privacy redacted --allow-external
```

The lower-level `skill_router.jev.decide` function accepts a single task, an ordered list of eligible candidates and a privacy level. Its caller must obtain authorization before calling a live provider. The caller also checks permissions, compatibility, explicit requests, exclusions and version policies locally.

## Install and test the provider

The optional [TypeSafe Python SDK](https://docs.typesafe.ai/sdk/python) uses `TYPESAFE_API_KEY` for live inference. The router reads the key only when it needs to call the provider. Keep the key out of settings, command history and reports.

```console
python -m pip install -e ".[dev,jev]"
python -m pytest -q tests/test_jev.py
```

The tests use synthetic data and local replay. With the SDK installed, `httpx2.MockTransport` also captures serialized requests to verify fields, redirects, timeouts, errors and retry counts. Only those transport tests are skipped when the SDK is missing. All tests run without a real key. Live accuracy, latency and billing still need separate verification.

## What leaves the machine

Hybrid routing keeps unambiguous matches local. For uncertain queries it considers up to 24 compatible versions plus any extra steps already selected. Jev mode considers the whole eligible inventory after resolving duplicate names. Direct overrides and recognized explanation requests stay local. In full mode the router may include short excerpts for top candidates with descriptions shorter than 128 characters. The provider applies its filters before truncating the excerpt. A stale candidate stops the external call.

For each decision, the adapter represents candidates with positional IDs such as `s0` and `s1`. It omits original IDs, filesystem paths, source records, previous conversation turns and fields outside the selected privacy level. The decision function opens no skill or project files itself.

| Privacy level | Task data | Candidate data |
| --- | --- | --- |
| `minimal` | Topics, order, exclusions and intent from a fixed local vocabulary | Only tags in the vocabulary. Candidates without an allowed tag are excluded from external selection. |
| `redacted` | The current request after sensitive fields are filtered | Filtered name and description, limited to 128 and 700 characters respectively. |
| `full` | The same filtering as `redacted` | The filtered name and description plus a necessary excerpt supplied explicitly by the caller, limited to 512 characters after filtering. |

For example, “Run website QA, report only, then run a benchmark. No PDF.” becomes an ordered list of QA and performance topics, an exclusion for PDF and a read-only intent under `minimal`.

The adapter checks all batches locally before sending the first request. It returns `privacy_blocked` when it cannot produce a usable summary, every candidate lacks permitted tags, or a private key block makes the safe boundary unclear.

The filter recognizes common API keys, passwords, connection strings, private paths, URLs, email addresses, IP addresses and long numbers. A credential marker causes the rest of that field to be discarded, potentially removing part of the task. Rules can miss names, project identifiers, unusual secret formats and nuanced constraints. Keep tasks that must stay private in `local` mode.

## One decision can span several requests

The adapter pins [`jev-1.16.0`](https://docs.typesafe.ai/models). It places the task in a shared `state` and uses independent [Noul questions](https://docs.typesafe.ai/primitives/noul) to decide whether the task needs skills, whether to stage the work and which candidates fit. Each skill appears in its own question.

1. Continue when `needs >= 0.60`. A lower score stops subsequent batches.
2. Select candidates with `sN >= 0.70` in the caller's input order. A decision can select several skills or none.
3. Recommend staged loading when at least two skills qualify and `staged >= 0.60`. The caller establishes the execution order in advance.

These thresholds are initial values that need calibration. A task can contain up to 8,192 UTF-8 bytes. A batch includes up to 96 skills and uses a conservative local estimate of about 48,000 serialized bytes. Actual limits depend on the [model context window](https://docs.typesafe.ai/models#context-length) and [service request rules](https://docs.typesafe.ai/api/errors). Each later batch repeats the same filtered task. Each candidate is evaluated once.

Requests use `https://api.typesafe.ai/v1/systemone`. SDK retries, environment proxies and HTTP redirects are disabled. All batches share one time budget. Each HTTP operation gets the remaining time, and late responses are discarded. The network layer can return after the deadline. A timed-out request can still be billed. If any batch fails, the adapter discards all partial selections and stops without resending the request or widening its privacy scope.

## Results and errors

| Field | Meaning |
| --- | --- |
| `selected`, `staged` | Local skill IDs and the staging recommendation. An empty selection with no error means no skill qualified. |
| `requests` | Calls started, including failures and timeouts. In replay, this counts simulated calls. |
| `model`, `input_tokens`, `output_tokens` | The requested model and usage reported by the SDK. Token counts stay null when unavailable. |
| `cost` | Null because the SDK response provides no final amount charged. |
| `error` | A short error code. Raw requests, provider responses and exception text are omitted. |

`invalid_input` and `privacy_blocked` identify failures before transmission. Check provider configuration for `missing_key`, `invalid_key` or `missing_sdk`. Other failures include `timeout`, `rate_limited`, `invalid_response` and `unavailable`. If the router falls back to local results, retain the error code and report that run separately from successful live inference.

## Offline replay

Pass a local function as `client` to exercise selection logic without loading the SDK, looking up a key or sending a network request.

```python
from skill_router.jev import decide


def replay(*, state, questions, model, timeout):
    expected = {"needs": 0.95, "staged": 0.1, "s0": 0.9}
    return {key: expected[key] for key in questions}


row = {"id": "doc-1", "name": "pdf", "description": "Export PDF", "tags": ["pdf"]}
decision = decide("Export a PDF", [row], "minimal", client=replay)
assert decision["selected"] == ["doc-1"]
assert decision["requests"] == 1 and decision["error"] is None
```
