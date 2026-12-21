"""Recall: rank the eligible skill Versions for a task.

The router never selects skills, orders steps or interprets the user's constraints. The host
model reads the Recall and decides. Confidence estimates that a Version is relevant; the Role
decides how much of the Recall the host model sees.
"""

import json
import math
from collections import defaultdict
from pathlib import Path

from .classify import normalize
from .settings import EXAMPLE_LIMIT

LIMIT = 20
# Reciprocal rank fusion constant. Raw BM25 and cosine scores are never compared.
_RRF = 20
# Among Versions sharing a name, the strategy chooses from those this close to the best one.
_VERSION_MARGIN = 0.15
# Lexical evidence alone never reaches the Assist Shortlist.
LEXICAL_CAP = 0.5
# Role -> (minimum confidence, maximum size).
SHORTLIST = {"assist": (0.7, 3), "replace": (0.3, 8)}
ROLES = tuple(SHORTLIST)
FEATURES = ("semantic", "lexical")
# Shares of the semantic score taken by the mean example request and the mean body chunk.
# The example weight scored best on the synthetic training requests. Body weights from 0 to
# 0.1 tied there (short fixture bodies), so 0.05 follows published skill-retrieval results.
# Compare candidates with scripts/fit_confidence.py --weights.
EXAMPLE_WEIGHT = 0.75
BODY_WEIGHT = 0.05
_CHUNK = 500
_CHUNKS = 2

# Logistic confidence fitted on 200 synthetic requests (scripts/fit_confidence.py), written
# the way `calibrate --prompt` asks a host model to write them. A per-catalog calibration
# replaces these. Uncalibrated models only affect the ranking.
DEFAULT_CALIBRATION = json.loads(
    (Path(__file__).parent / "data" / "confidence.json").read_text(encoding="utf-8")
)


def views(items, examples: dict, excerpts: dict) -> dict[str, str]:
    """Texts to embed per Version: metadata, example requests and the start of the body."""
    documents = {}
    for item in items:
        key = item["id"]
        documents[key] = f"{item['name']} {item['description']}"[:4096]
        # User aliases are example requests too. Nothing matches them as keywords here.
        phrases = list(dict.fromkeys([*examples.get(item["name"], []), *item["aliases"]]))
        for n, text in enumerate(phrases[:EXAMPLE_LIMIT]):
            documents[f"{key}:e{n}"] = text
        body = excerpts.get(key, "")
        for n in range(min(_CHUNKS, math.ceil(len(body) / _CHUNK))):
            documents[f"{key}:b{n}"] = body[n * _CHUNK : (n + 1) * _CHUNK]
    return documents


def combine(ranking, body_weight=None, example_weight=None) -> list[tuple[str, float]]:
    """One cosine per Version. Averages keep extra views from inflating the best match."""
    weights = {
        "e": EXAMPLE_WEIGHT if example_weight is None else example_weight,
        "b": BODY_WEIGHT if body_weight is None else body_weight,
    }
    meta, views = {}, defaultdict(lambda: defaultdict(list))
    for key, score in ranking:
        version, _, view = key.partition(":")
        if view:
            views[version][view[0]].append(score)
        else:
            meta[version] = score
    scores = {}
    for key, score in meta.items():
        for kind, weight in weights.items():
            if found := views[key][kind]:
                score = (1 - weight) * score + weight * sum(found) / len(found)
        scores[key] = score
    return sorted(scores.items(), key=lambda x: (-x[1], x[0]))


def _sigmoid(z: float) -> float:
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, z))))


def features(cosine, lexical_rank) -> dict:
    lexical = 0.0 if lexical_rank is None else 1 / (1 + lexical_rank)
    return {"semantic": cosine, "lexical": lexical}


def confidence(params: dict, row: dict) -> float:
    z = params["bias"] + sum(params[k] * row[k] for k in FEATURES if k in params)
    return _sigmoid(z)


def _solve(matrix, vector):
    """Gaussian elimination for the small Newton step."""
    n = len(vector)
    a = [row[:] + [vector[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(a[r][col]))
        a[col], a[pivot] = a[pivot], a[col]
        if abs(a[col][col]) < 1e-12:
            raise ValueError("singular calibration data")
        for r in range(n):
            if r != col:
                f = a[r][col] / a[col][col]
                a[r] = [x - f * y for x, y in zip(a[r], a[col], strict=True)]
    return [a[i][n] / a[i][i] for i in range(n)]


def fit(rows, keys=FEATURES, l2=0.01, steps=100) -> dict:
    """L2-regularized logistic regression by Newton's method. rows: (features, 0/1)."""
    if not rows or len({y for _, y in rows}) < 2:
        raise ValueError("calibration needs relevant and irrelevant examples")
    w = [0.0] * (len(keys) + 1)
    for _ in range(steps):
        n = len(w)
        grad = [0.0] * n
        hess = [[0.0] * n for _ in range(n)]
        for x, y in rows:
            v = [1.0, *(x[k] for k in keys)]
            p = _sigmoid(sum(a * b for a, b in zip(w, v, strict=True)))
            for i in range(n):
                grad[i] += (p - y) * v[i]
                for j in range(n):
                    hess[i][j] += p * (1 - p) * v[i] * v[j]
        for i in range(1, n):
            grad[i] += l2 * w[i]
            hess[i][i] += l2
        step = _solve(hess, grad)
        w = [a - b for a, b in zip(w, step, strict=True)]
        if max(abs(s) for s in step) < 1e-7:
            break
    return {"bias": round(w[0], 6), **{k: round(v, 6) for k, v in zip(keys, w[1:], strict=True)}}


def _version(group, candidates, agent, settings, quality):
    config = settings["values"]
    origin = settings["origins"]["strategy"]
    if pin := config["pin"]:
        return next((i for i in group if i["id"] == pin), None), "pin", settings["origins"]["pin"]
    strategy = config["strategy"]
    order = config["order"]

    def native(i):
        return (
            not (i["native"] and i["agent"] == agent),
            not i["native"],
            not i["source"].endswith("-project"),
            i["source"],
            i["id"],
        )

    if strategy == "order":
        position = {source: n for n, source in enumerate(order)}
        best = min(candidates, key=lambda i: (position.get(i["source"], len(order)), native(i)))
        return best, "order", origin
    if strategy == "quality" and all(i["id"] in quality for i in candidates):
        return min(candidates, key=lambda i: (-quality[i["id"]], native(i))), "quality", origin
    return min(candidates, key=native), "native", origin


def _entry(item, score, lexical_rank, cosine, strategy, origin):
    return {k: item[k] for k in ("id", "name", "source", "fingerprint", "description")} | {
        "effect": item.get("effect"),
        "confidence": round(score, 4),
        "lexical": lexical_rank,
        "semantic": None if cosine is None else round(cosine, 4),
        "strategy": strategy,
        "origin": origin,
    }


def rank(
    items,
    lexical,
    semantic,
    overrides,
    quality,
    agent,
    model,
    *,
    explicit=None,
    calibration=None,
    limit=LIMIT,
    examples=frozenset(),
):
    """One resolved Version per name, most relevant first, with eligibility exclusions.

    Versions with example requests use the `<model>+examples` parameters when the table has them.
    """
    excluded, eligible = [], []
    for item in items:
        if item["unavailable"]:
            reasons = list(item["unavailable"])
            excluded.append({k: item[k] for k in ("id", "source", "name")} | {"reasons": reasons})
        else:
            eligible.append(item)
    if explicit:
        item = next((i for i in eligible if i["id"] == explicit), None)
        if not item:
            raise ValueError("explicit skill unavailable, no replacement selected")
        return {
            "items": [_entry(item, 1.0, None, None, "explicit", "request")],
            "excluded": excluded,
        }
    ids = {i["id"] for i in eligible}
    ranked = [(key, score) for key, score in semantic if key in ids]
    sem = {key: (n, score) for n, (key, score) in enumerate(ranked)}
    # Equal scores share a rank, so identical Versions stay equally relevant.
    levels = sorted({lexical[k] for k in lexical if k in ids}, reverse=True)
    positions = {score: n for n, score in enumerate(levels)}
    lex = {k: positions[lexical[k]] for k in lexical if k in ids}
    table = calibration or DEFAULT_CALIBRATION
    params = table.get(model) if sem else None
    boosted = table.get(f"{model}+examples", params) if sem else None

    def score(key):
        if key not in sem and key not in lex:
            return 0.0
        row = features(sem[key][1] if key in sem else None, lex.get(key))
        if params and key in sem:
            return confidence(boosted if key in examples else params, row)
        lexical_params = table.get("lexical", DEFAULT_CALIBRATION["lexical"])
        return min(confidence(lexical_params, row), LEXICAL_CAP) if key in lex else 0.0

    def fused(key):
        return (1 / (_RRF + lex[key]) if key in lex else 0) + (
            1 / (_RRF + sem[key][0]) if key in sem else 0
        )

    groups = defaultdict(list)
    for item in eligible:
        groups[normalize(item["name"])].append(item)
    scores = {i["id"]: score(i["id"]) for i in eligible}
    entries = []
    for group in groups.values():
        best = max(scores[i["id"]] for i in group)
        close = [i for i in group if scores[i["id"]] >= best - _VERSION_MARGIN]
        version, strategy, origin = _version(
            group, close, agent, overrides[group[0]["name"]], quality
        )
        if version is None:
            # A pinned Version that is unavailable has no replacement.
            for i in group:
                excluded.append(
                    {k: i[k] for k in ("id", "source", "name")}
                    | {"reasons": ["pinned_version_unavailable"]}
                )
            continue
        key = version["id"]
        # Rank every Version with any evidence; confidence decides the Shortlist, not the Recall.
        if key in sem or key in lex:
            cosine = sem[key][1] if key in sem else None
            entries.append(
                (version, scores[key], fused(key), lex.get(key), cosine, strategy, origin)
            )
    entries.sort(key=lambda e: (-e[1], -e[2], e[0]["name"], e[0]["source"], e[0]["id"]))
    return {
        "items": [_entry(v, s, lr, c, st, o) for v, s, _, lr, c, st, o in entries[:limit]],
        "excluded": excluded,
    }


def shortlist(items, role, calibration=None) -> list[str]:
    floor, size = SHORTLIST[role]
    floor = ((calibration or {}).get("shortlist") or {}).get(role, floor)
    return [i["id"] for i in items if i["confidence"] >= floor][:size]
