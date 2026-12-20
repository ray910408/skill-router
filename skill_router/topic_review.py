"""Optional local suggestions for skills without a rule-based category."""

from itertools import batched
from pathlib import Path
from string import hexdigits
from time import monotonic

from .classify import TOPICS
from .embeddings import semantic_search_many

_TOPICS = {topic.category: topic for topic in TOPICS}
_DOCUMENTS = {
    category: ", ".join((category.replace("/", " "), *topic.tags, *topic.phrases))
    for category, topic in _TOPICS.items()
}
# Cosine floors and margins for the pinned artifacts against this taxonomy.
_LIMITS = {"minilm": (0.47, 0.055), "e5": (0.84, 0.015)}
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
    if not isinstance(ranking, list) or len(ranking) != len(_TOPICS):
        return False
    seen = set()
    previous = 1.0
    for row in ranking:
        if not isinstance(row, tuple | list) or len(row) != 2:
            return False
        category, score = row
        if (
            not isinstance(category, str)
            or category not in _TOPICS
            or category in seen
            or type(score) not in (int, float)
            or not -1 <= score <= previous
        ):
            return False
        seen.add(category)
        previous = score
    return True


def propose(items: dict[str, str], config: dict, cache: Path) -> tuple[dict[str, dict], dict]:
    """Return review suggestions and a summary without caching skill text or vectors."""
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
    floor, minimum_margin = _LIMITS[model]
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
            (category, score), (_, runner_up) = ranking[:2]
            margin = score - runner_up
            if score >= floor and margin >= minimum_margin:
                topic = _TOPICS[category]
                suggestions[key] = {
                    "category": category,
                    "tags": list(topic.tags),
                    "aliases": list(topic.phrases),
                    "reason": "semantic",
                    "high": False,
                    "similarity": round(score, 6),
                    "margin": round(margin, 6),
                    "model": model,
                    "space": space,
                }
    if monotonic() >= deadline:
        return fallback("timeout")
    status.update(
        space=space, evaluated=len(items), suggested=len(suggestions), cache_hits=cache_hits
    )
    return suggestions, status
