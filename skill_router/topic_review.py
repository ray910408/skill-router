"""Local embedding suggestions for skill categories and Effects."""

from itertools import batched
from pathlib import Path
from string import hexdigits
from time import monotonic

from .classify import EFFECTS, TOPICS
from .embeddings import semantic_search_many

_TOPICS = {topic.category: topic for topic in TOPICS}
_DOCUMENTS = {category: topic.description for category, topic in _TOPICS.items()} | {
    "effect:" + name: text for name, text in EFFECTS.items()
}
# Cosine limits for the pinned artifacts against these prototypes, from
# scripts/fit_classification.py: the category floor and margins on
# tests/fixtures/classification.json only, the Effect margins on the benchmark skills
# with skill_router/data/effects.json.
_LIMITS = {
    "minilm": {
        "floor": 0.4653,
        "margin": 0.0291,
        "high": 0.0826,
        "effect": 0.0165,
        "read_only": 0.2457,
    },
    "e5": {
        "floor": 0.8502,
        "margin": 0.0003,
        "high": 0.0023,
        "effect": 0.0024,
        "read_only": 0.0078,
    },
}
_FALLBACKS = frozenset(
    {
        "cache_error",
        "dependency_missing",
        "inference_error",
        "invalid_config",
        "invalid_input",
        "invalid_model_spec",
        "invalid_output",
        "io_error",
        "model_mismatch",
        "model_missing",
        "timeout",
        "worker_error",
    }
)
_BATCH_SIZE = 9
_MAX_QUERY_CHARS = 65_536 // _BATCH_SIZE


def _valid_ranking(ranking: list) -> bool:
    if not isinstance(ranking, list) or len(ranking) != len(_DOCUMENTS):
        return False
    seen = set()
    previous = 1.0
    for row in ranking:
        if not isinstance(row, tuple | list) or len(row) != 2:
            return False
        category, score = row
        if (
            not isinstance(category, str)
            or category not in _DOCUMENTS
            or category in seen
            or type(score) not in (int, float)
            or not -1 <= score <= previous
        ):
            return False
        seen.add(category)
        previous = score
    return True


def _proposal(ranking: list, limits: dict, model: str, space: str) -> dict:
    scores = dict(ranking)
    (category, score), (_, runner_up) = [row for row in ranking if row[0] in _TOPICS][:2]
    margin = score - runner_up
    chosen = score >= limits["floor"] and margin >= limits["margin"]
    lead = scores["effect:read-only"] - scores["effect:modifying"]
    effect = None
    if lead and abs(lead) >= limits["effect"]:
        effect = "read-only" if lead > 0 else "modifying"
    return {
        "category": category if chosen else "",
        "tags": list(_TOPICS[category].tags) if chosen else [],
        "reason": "semantic" if chosen else "uncertain",
        "high": chosen and margin >= limits["high"],
        "similarity": round(score, 6),
        "margin": round(margin, 6),
        "model": model,
        "space": space,
        "effect": effect,
        "effect_reason": "semantic" if effect else "uncertain",
        # A Modifying label only makes the Host model more careful. A wrong Read-only
        # label does not, so applying one without review needs the larger lead.
        "effect_high": effect == "modifying"
        or effect == "read-only"
        and lead >= limits["read_only"],
        "effect_margin": round(lead, 6),
    }


def propose(items: dict[str, str], config: dict, cache: Path) -> tuple[dict[str, dict], dict]:
    """Return a proposal for every item and a summary without caching skill text or vectors."""
    model = config.get("model", "minilm")
    status = {
        "model": model if model in ("minilm", "e5", "off", "onnx", "ollama") else "unknown",
        "space": None,
        "fallback": None,
        "evaluated": 0,
        "suggested": 0,
        "cache_hits": 0,
    }
    if not items or model == "off":
        return {}, status

    def fallback(reason: str) -> tuple[dict[str, dict], dict]:
        return {}, {**status, "fallback": reason}

    if not isinstance(model, str) or model not in _LIMITS:
        return fallback("uncalibrated_model")
    timeout = config.get("timeout", 5.0)
    if type(timeout) not in (float, int) or not 0 < timeout <= 60:
        return fallback("invalid_config")
    limits = _LIMITS[model]
    deadline = monotonic() + timeout
    space = None
    cache_hits = 0
    suggestions = {}
    for batch in batched(sorted(items), _BATCH_SIZE, strict=False):
        queries = [items[key][:_MAX_QUERY_CHARS] for key in batch]
        remaining = deadline - monotonic()
        if remaining <= 0:
            return fallback("timeout")
        try:
            answer = semantic_search_many(
                queries, _DOCUMENTS, {**config, "timeout": remaining}, cache
            )
        except TimeoutError:
            return fallback("timeout")
        except Exception:
            return fallback("inference_error")
        if monotonic() >= deadline:
            return fallback("timeout")
        if not isinstance(answer, tuple) or len(answer) != 2 or not isinstance(answer[1], dict):
            return fallback("invalid_output")
        rankings, result = answer
        reason = result.get("fallback")
        if reason is not None:
            return fallback(
                reason if isinstance(reason, str) and reason in _FALLBACKS else "invalid_output"
            )
        if result.get("model") != model:
            return fallback("model_changed")
        batch_space = result.get("space")
        batch_hits = result.get("cache_hits")
        if (
            not isinstance(batch_space, str)
            or len(batch_space) != 64
            or any(char not in hexdigits for char in batch_space)
            or type(batch_hits) is not int
            or not 0 <= batch_hits <= len(_DOCUMENTS)
            or not isinstance(rankings, list)
            or len(rankings) != len(batch)
        ):
            return fallback("invalid_output")
        if space is not None and batch_space != space:
            return fallback("space_changed")
        if space is None:
            space = batch_space
            cache_hits = batch_hits
        for key, ranking in zip(batch, rankings, strict=True):
            if not _valid_ranking(ranking):
                return fallback("invalid_output")
            suggestions[key] = _proposal(ranking, limits, model, space)
    if monotonic() >= deadline:
        return fallback("timeout")
    status.update(
        space=space,
        evaluated=len(items),
        suggested=sum(row["reason"] == "semantic" for row in suggestions.values()),
        cache_hits=cache_hits,
    )
    return suggestions, status
