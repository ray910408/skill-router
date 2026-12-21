# External rerank with Jev

Use `local` to keep every Recall on this machine. It requires neither the TypeSafe SDK nor a key. Use `hybrid` or `jev` to let an external model, [Jev](https://docs.typesafe.ai/models), score the leading Versions of a Recall.

External rerank only changes the ranking. It scores Versions that are already eligible. It never selects a Version, adds one or drops one, and it does not order Steps or read the user's constraints. The Host model still decides. See [ADR 0001](adr/0001-router-recalls-host-model-plans.md).

## When it runs

| `mode` | When the router calls Jev |
| --- | --- |
| `local` | Never. |
| `hybrid` | Only for the Replace Role, and only when the best local confidence is below 0.7. |
| `jev` | For every Recall that has results. |

A request with `--explicit` stays local. So does a Recall with no results. The router scores up to the 24 leading Versions. The external scores replace their confidence, and the Shortlist is computed from them.

If the call fails or the Versions changed in the meantime, the Recall keeps its local ranking and `fallback` gives the reason. The router never retries or widens the privacy scope.

## Authorize a request

The CLI requires an explicit `--mode hybrid` or `--mode jev`, an explicit `--privacy redacted` or `--privacy full`, and `--allow-external` together to authorize transmission. Choosing a mode or privacy level alone never authorizes an upload. Only add `--allow-external` when the user has approved sending this task and the permitted candidate data to TypeSafe. A live request can incur charges.

These examples show separate, explicitly authorized invocations. Choose the one appropriate for the task. For an offline test, use the [replay example](#offline-replay) instead.

```console
skill-router recall "Run a load test" --role replace --mode hybrid --privacy redacted --allow-external
skill-router recall "Export a PDF" --mode jev --privacy full --allow-external
```

Without `--allow-external`, a `hybrid` or `jev` mode runs locally and reports `external_not_authorized` in `fallback`.

## Install and test the provider

The optional [TypeSafe Python SDK](https://docs.typesafe.ai/sdk/python) uses `TYPESAFE_API_KEY` for live inference. The router reads the key only when it needs to call the provider. Keep the key out of settings, command history and reports.

```console
python -m pip install -e ".[dev,jev]"
python -m pytest -q tests/test_jev.py
```

The tests use synthetic data and local replay. With the SDK installed, `httpx2.MockTransport` also captures serialized requests to verify fields, redirects, timeouts, errors and retry counts. Only those transport tests are skipped when the SDK is missing. All tests run without a real key. Live accuracy, latency and billing still need separate verification.

## What leaves the machine

The router sends the request and the leading candidates, and nothing else. The adapter represents candidates with positional IDs such as `s0` and `s1`. It omits original IDs, filesystem paths, source records, previous conversation turns and fields outside the selected privacy level. It opens no project files. A stale candidate stops the external call.

| Privacy level | Task data | Candidate data |
| --- | --- | --- |
| `redacted` | The current request after sensitive fields are filtered. | Filtered name and description, limited to 128 and 700 characters respectively. |
| `full` | The same filtering as `redacted`. | The same name and description, plus a filtered excerpt of the skill file of up to 512 characters. Only the five leading candidates whose description is shorter than 128 characters get an excerpt. |

The `minimal` level was removed. It depended on a fixed local vocabulary, which the router no longer has. A saved `minimal` setting falls back to the default, `redacted`.

The adapter checks all batches locally before sending the first request. It returns `privacy_blocked` when it cannot produce a usable summary or a private key block makes the safe boundary unclear.

The filter recognizes common API keys, passwords, connection strings, private paths, URLs, email addresses, IP addresses and long numbers. A credential marker causes the rest of that field to be discarded, potentially removing part of the task. Rules can miss names, project identifiers, unusual secret formats and nuanced constraints. Keep tasks that must stay private in `local` mode.

## One rerank can span several requests

The adapter pins [`jev-1.16.0`](https://docs.typesafe.ai/models). It places the task in a shared `state` and uses independent [Noul questions](https://docs.typesafe.ai/primitives/noul), one per candidate, each asking whether that skill directly performs a requested action. Each answer is a score from 0 to 1.

A task can contain up to 8,192 UTF-8 bytes. A batch includes up to 96 skills and uses a conservative local estimate of about 48,000 serialized bytes. Actual limits depend on the [model context window](https://docs.typesafe.ai/models#context-length) and [service request rules](https://docs.typesafe.ai/api/errors). Each later batch repeats the same filtered task. Each candidate is evaluated once.

Requests use `https://api.typesafe.ai/v1/systemone`. SDK retries, environment proxies and HTTP redirects are disabled. All batches share one time budget, the `timeout` setting. Each HTTP operation gets the remaining time, and late responses are discarded. The network layer can return after the deadline. A timed-out request can still be billed. If any batch fails, the adapter discards all partial scores and stops without resending the request or widening its privacy scope.

## Results and errors

| Field | Meaning |
| --- | --- |
| `requests` | Calls started, including failures and timeouts. In replay, this counts simulated calls. |
| `provider` | The requested `model`, `input_tokens` and `output_tokens` reported by the SDK, and `error`. Token counts stay null when unavailable. |
| `cost` | Null because the SDK response provides no final amount charged. |
| `external` | On each reranked entry, its external score. |
| `fallback` | Why the local ranking was kept, if it was. |

`invalid_input` and `privacy_blocked` identify failures before transmission. Check provider configuration for `missing_key`, `invalid_key` or `missing_sdk`. Other failures include `timeout`, `rate_limited`, `invalid_response` and `unavailable`. `candidate_changed` means a Version changed between the Recall and the call. If the router falls back to local results, retain the error code and report that run separately from successful live inference.

## Offline replay

Pass a local function as `client` to exercise scoring logic without loading the SDK, looking up a key or sending a network request.

```python
from skill_router.jev import rerank


def replay(*, state, questions, model, timeout):
    expected = {"s0": 0.9, "s1": 0.2}
    return {key: expected[key] for key in questions}


rows = [
    {"id": "doc-1", "name": "pdf", "description": "Export PDF"},
    {"id": "qa-1", "name": "qa", "description": "Test websites"},
]
answer = rerank("Export a PDF", rows, "redacted", client=replay)
assert answer["scores"] == {"doc-1": 0.9, "qa-1": 0.2}
assert answer["requests"] == 1 and answer["error"] is None
```
