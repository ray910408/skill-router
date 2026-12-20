"""One local decision for zero, one or multiple skills. No skill code is executed."""

import re
from collections import defaultdict

from .classify import normalize
from .embeddings import semantic_search, semantic_search_many
from .intent import NEGATIVE, signals, unresolved_steps

_STOP = set(
    "the and for from this that with please can you use make into without when file just to how it our have show me test help need new".split()
)


def _terms(value: str) -> set:
    return set(re.findall(r"[a-z][a-z0-9]{2,}", normalize(value))) - _STOP


def _version(group, agent, settings, quality, qterms):
    """Intent precedes preferences when unrelated skills happen to have the same name."""
    config = settings["values"]
    origin = settings["origins"]["strategy"]
    if pin := config["pin"]:
        return next((i for i in group if i["id"] == pin), None), "pin", settings["origins"]["pin"]
    if len(group) > 1:
        overlaps = [(i, len(qterms & _terms(i["description"]))) for i in group]
        best = max(n for _, n in overlaps)
        if best >= 2 and min(n for _, n in overlaps) == 0:
            group = [i for i, n in overlaps if n > 0]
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
        return (
            min(
                group,
                key=lambda i: (
                    order.index(i["source"]) if i["source"] in order else len(order),
                    native(i),
                ),
            ),
            "order",
            origin,
        )
    if strategy == "quality" and all(i["id"] in quality for i in group):
        return min(group, key=lambda i: (-quality[i["id"]], native(i))), "quality", origin
    return min(group, key=native), "native", origin


def _step(item, reason, strategy, origin):
    return {k: item[k] for k in ("id", "name", "source", "fingerprint")} | {
        "reason": reason,
        "strategy": strategy,
        "origin": origin,
    }


def _semantic_choice(ranking, config):
    """Use the best eligible neighbor only. Require separation for weaker matches."""
    if not ranking:
        return None
    key, best = ranking[0]
    model = config["model"]
    if model in config["thresholds"]:
        return key if best >= config["thresholds"][model] else None
    # Thresholds are specific to the built-in models. User-provided models
    # can affect ranking but cannot select a skill without calibration.
    limits = {"minilm": (0.55, 0.50, 0.10), "e5": (0.87, 0.82, 0.035)}
    if model not in limits:
        return None
    direct, floor, gap = limits[model]
    separated = len(ranking) >= 2 and best - ranking[1][1] >= gap
    return key if best >= direct or best >= floor and separated else None


def _supplement(part, ranking, candidates, lexical, config):
    """Either a confident semantic winner or a distinctive lexical match."""
    winner = _semantic_choice(ranking, config)
    terms = _terms(part)
    overlaps = []
    for item, strategy, origin in candidates:
        key = item["id"]
        if key == winner:
            return _step(item, "semantic", strategy, origin)
        if key in lexical:
            common = len(terms & _terms(item["description"]))
            if common >= 2:
                overlaps.append((common, item, strategy, origin))
    if overlaps:
        overlaps.sort(key=lambda entry: -entry[0])
        if len(overlaps) == 1 or overlaps[0][0] > overlaps[1][0]:
            _, item, strategy, origin = overlaps[0]
            return _step(item, "bm25", strategy, origin)
    return None


def local(query, items, config, overrides, lexical, quality, agent, cache, *, explicit=None):
    q = normalize(query)
    evidence, blocked, abstain = signals(q, items, explicit)
    excluded = []
    eligible = []
    for item in items:
        reasons = list(item["unavailable"])
        if item["id"] in blocked:
            reasons.append(blocked[item["id"]])
        if reasons:
            excluded.append(
                {
                    "id": item["id"],
                    "source": item["source"],
                    "name": item["name"],
                    "reasons": reasons,
                }
            )
        else:
            eligible.append(item)
    result = {
        "steps": [],
        "excluded": excluded,
        "candidates": [],
        "_pool": [],
        "_uncertain": False,
        "abstained": abstain,
        "semantic": {"model": config["model"], "space": None, "cache_hits": 0, "fallback": None},
    }
    if explicit:
        item = next((i for i in eligible if i["id"] == explicit), None)
        if not item:
            raise ValueError("explicit skill unavailable, no replacement selected")
        result["steps"] = [_step(item, "explicit", "explicit", "request")]
        result["candidates"] = [explicit]
        return result
    if abstain:
        return result
    query_terms = _terms(q)
    groups = defaultdict(list)
    for item in eligible:
        groups[normalize(item["name"])].append(item)
    selected = []
    for group in groups.values():
        name = group[0]["name"]
        version, strategy, origin = _version(group, agent, overrides[name], quality, query_terms)
        if version is None:
            if any(i["id"] in evidence for i in group):
                raise ValueError("configured version unavailable, no replacement selected")
            continue
        selected.append((version, strategy, origin))
    if not selected:
        return result
    documents = {i["id"]: f"{i['name']} {i['description']}"[:4096] for i, _, _ in selected}
    gaps = unresolved_steps(q, [pos for k, (pos, _, _) in evidence.items() if k in documents])
    segments = []
    if gaps and config["model"] != "off":
        rankings, status = semantic_search_many(
            [query, *(part for _, part in gaps)], documents, config, cache
        )
        vectors, segments = (rankings[0], rankings[1:]) if rankings else ([], [])
    else:
        vectors, status = semantic_search(query, documents, config, cache)
    result["semantic"] = status
    semantic = {key: (rank, score) for rank, (key, score) in enumerate(vectors)}
    lex_rank = {
        k: rank
        for rank, k in enumerate(
            sorted(
                (k for k in documents if k in lexical), key=lambda k: (-lexical[k], documents[k], k)
            )
        )
    }

    def score(key):
        # Reciprocal rank fusion without comparing raw BM25 and cosine scores.
        return (1 / (20 + lex_rank[key]) if key in lex_rank else 0) + (
            1 / (20 + semantic[key][0]) if key in semantic else 0
        )

    ranked = sorted(
        selected,
        key=lambda row: (
            row[0]["id"] not in evidence,
            -score(row[0]["id"]),
            row[0]["name"],
            row[0]["source"],
            row[0]["path"],
        ),
    )
    result["candidates"] = [
        i["id"]
        for i, _, _ in ranked
        if i["id"] in evidence or i["id"] in lex_rank or i["id"] in semantic
    ]
    # Keep one eligible version per name for Jev even when lexical recall is empty.
    # Do not persist the inventory in a resumable plan.
    result["_pool"] = [_step(i, "jev", strategy, origin) for i, strategy, origin in ranked]
    matches = []
    for item, strategy, origin in ranked:
        key = item["id"]
        if key in evidence:
            pos, neg_len, reason = evidence[key]
            matches.append((pos, neg_len, -score(key), item, strategy, origin, reason))
    # One winner per overlapping phrase. A multi-part query retains disjoint intents.
    ordered = []
    end = -1
    for pos, neg_len, _, item, strategy, origin, reason in sorted(matches, key=lambda hit: hit[:3]):
        if pos < end:
            continue
        ordered.append((pos, _step(item, reason, strategy, origin)))
        end = pos - neg_len
    result["_uncertain"] = not matches or len(matches) > len(ordered) or bool(gaps)
    seen = {step["id"] for _, step in ordered}
    for idx, (pos, part) in enumerate(gaps):
        ranking = segments[idx] if segments else []
        step = _supplement(part, ranking, ranked, lexical, config)
        if step and step["id"] not in seen:
            ordered.append((pos, step))
            seen.add(step["id"])
    result["steps"] = [step for _, step in sorted(ordered, key=lambda pair: pair[0])]
    if not ordered and not NEGATIVE.search(q):
        winner = _semantic_choice(vectors, config)
        for item, strategy, origin in ranked:
            key = item["id"]
            common = query_terms & _terms(item["description"])
            lexical_ok = key in lex_rank and (len(common) >= 2 or lexical[key] >= 3 and len(q) >= 3)
            if lexical_ok or key == winner:
                result["steps"].append(
                    _step(item, "bm25" if lexical_ok else "semantic", strategy, origin)
                )
                break
    return result
