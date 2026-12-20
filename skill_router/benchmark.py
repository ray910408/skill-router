"""Reproducible offline evaluation. The router sees queries, never reference labels."""

import hashlib
import json
import math
import os
import platform
import sqlite3
import statistics
import tempfile
import time
from collections import Counter
from pathlib import Path

from .embeddings import _worker
from .hooks import response
from .service import Router
from .store import digest, encode

_DATA = Path(__file__).parent / "data"
_TABLE_HASH = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"


def _counter(table: Path | None):
    if table is None:
        return None
    raw = table.read_bytes()
    if hashlib.sha256(raw).hexdigest() != _TABLE_HASH:
        raise ValueError("unexpected o200k_base encoding table")
    try:
        import tiktoken
    except ImportError as exc:
        raise RuntimeError("install skill-router[benchmark]") from exc
    # Populate a temporary cache from the verified local file. No network bootstrap.
    with tempfile.TemporaryDirectory() as cache:
        (Path(cache) / "fb374d419588a4632f3f557e76b4b70aebbca790").write_bytes(raw)
        previous = os.environ.get("TIKTOKEN_CACHE_DIR")
        try:
            os.environ["TIKTOKEN_CACHE_DIR"] = cache
            codec = tiktoken.get_encoding("o200k_base")
        finally:
            if previous is None:
                os.environ.pop("TIKTOKEN_CACHE_DIR", None)
            else:
                os.environ["TIKTOKEN_CACHE_DIR"] = previous
    return lambda s: len(codec.encode_ordinary(s))


def _load(name):
    return json.loads((_DATA / (name + ".json")).read_text(encoding="utf-8"))


def _fixture(root, agent, skills):
    for item in skills:
        name = item["name"]
        if not name.replace("-", "").isalnum():
            raise ValueError("invalid fixture name")
        file = root / "library" / name / "SKILL.md"
        file.parent.mkdir(parents=True)
        doc = (
            "---\nname: "
            + name
            + "\ndescription: "
            + json.dumps(item["description"])
            + "\n---\n"
            + item["body"]
        )
        file.write_text(doc, encoding="utf-8", newline="\n")
    router = Router(root / "benchmark.sqlite", root, agent)
    source = {"key": "custom:fixture", "root": str(root / "library"), "compatible": [agent]}
    operation = router.preview([{"action": "config", "values": {"sources": [source]}}])
    router.apply(operation["operation"])
    scan = router.scan(only_custom=True)
    if scan["count"] != len(skills) or scan["diagnostics"]:
        raise RuntimeError("incomplete benchmark catalog")
    return router


def score(cases, observed):
    total = len(cases)
    if total == 0 or total != len(observed):
        raise ValueError("invalid sample counts")
    failures = []
    positive = top3 = complete = false_positives = forbidden = missing = steps = hits = 0
    breakdown = {}
    for case, result in zip(cases, observed, strict=True):
        required = case["required"]
        actual = result["steps"]
        ranked = result["candidates"]
        overlap = sorted(set(actual) & set(case["forbidden"]))
        forbidden += bool(overlap)
        if required:
            positive += 1
            steps += len(required)
            hits += len(set(required) & set(ranked[:3]))
            top3 += set(required) <= set(ranked[:3])
            complete += set(required) <= set(ranked)
            missing += bool(set(required) - set(actual))
        else:
            false_positives += bool(actual)
        for label in (case["language"], case["kind"]):
            group = breakdown.setdefault(label, {"cases": 0, "correct": 0})
            group["cases"] += 1
            group["correct"] += required == actual
        if required != actual:
            failures.append(
                {"id": case["id"], "expected": required, "actual": actual, "forbidden": overlap}
            )
    return {
        "cases": total,
        "exact": (total - len(failures)) / total,
        "positive_cases": positive,
        "negative_cases": total - positive,
        "recall_at_3": hits / steps if steps else None,
        "required_steps": steps,
        "complete_at_3": top3 / positive if positive else None,
        "complete_candidates": complete / positive if positive else None,
        "missed_cases": missing,
        "false_positives": false_positives,
        "forbidden_cases": forbidden,
        "breakdown": breakdown,
        "failures": failures,
    }


def _latencies(samples):
    return {
        "samples": len(samples),
        "p50_ms": round(statistics.median(samples), 3),
        "p95_ms": round(sorted(samples)[math.ceil(len(samples) * 0.95) - 1], 3)
        if len(samples) >= 50
        else None,
    }


def _run(router, cases, model, timeout, count):
    rows = router.search(limit=500)["items"]
    names = {row["id"]: row["name"] for row in rows}
    latencies = []
    reads = []
    observed = []
    fallback = Counter()
    parts = Counter()
    if count:
        parts.update(
            {"catalog": count(encode(sorted((r["name"], r["description"]) for r in rows)))}
        )
    # Warm up on a separate query with a fresh process and per-model vector space.
    _worker.close()
    t0 = time.perf_counter()
    warmup = router.route("benchmark", model=model, timeout=timeout, simulate=True)
    cold = round((time.perf_counter() - t0) * 1000, 3)
    cache_hits = 0
    for case in cases:
        start = time.perf_counter()
        decision = router.route(case["query"], model=model, timeout=timeout)
        latencies.append((time.perf_counter() - start) * 1000)
        if decision["requests"] or decision["actual_mode"] != "local":
            raise RuntimeError("unexpected external request")
        if decision["fallback"]:
            fallback[decision["fallback"]] += 1
        cache_hits += decision["semantic"]["cache_hits"]
        selected = []
        bodies = []
        for step in decision["steps"]:
            read = router.read_skill(step["id"], step["fingerprint"], plan_id=decision["plan_id"])
            selected.append(read["name"])
            bodies.append(read["content"])
        reads.append((time.perf_counter() - start) * 1000)
        if count and decision["steps"]:
            parts["bodies"] += sum(count(body) for body in bodies)
            parts["hook"] += count(response(decision)["hookSpecificOutput"]["additionalContext"])
            parts["steps"] += count(encode(decision["steps"]))
        observed.append(
            {"steps": selected, "candidates": [names[i] for i in decision["candidates"]]}
        )
    measures = score(cases, observed)
    summary = {
        **measures,
        **_latencies(latencies),
        "model": model,
        "mode": "local",
        "actual_mode": "local",
        "cost": 0,
        "requests": 0,
        "cold_ms": cold,
        "warmup": warmup["semantic"],
        "cache_hits": cache_hits,
        "fallback": ", ".join(sorted(fallback)) or None,
        "fallback_counts": dict(fallback),
        "route_and_read": _latencies(reads),
        "context_tokens": None,
        "components": None,
    }
    if count:
        summary["components"] = {
            k: round(parts[k] / (1 if k == "catalog" else len(cases)), 2)
            for k in ("catalog", "bodies", "hook", "steps")
        }
        summary["context_tokens"] = round(
            sum(parts[k] for k in ("bodies", "hook", "steps")) / len(cases), 2
        )
    return summary


def evaluate(
    database: Path,
    *,
    agent="codex",
    dataset="evaluation",
    models=("off", "minilm", "e5"),
    timeout=20,
    token_table=None,
    model_dir=None,
    ollama_model=None,
):
    if (
        dataset not in ("tuning", "evaluation", "holdout", "workflows")
        or not models
        or len(models) != len(set(models))
    ):
        raise ValueError("use a built-in dataset and distinct models")
    skills = _load("skills")
    cases = _load(dataset)
    count = _counter(token_table)
    runs = []
    with tempfile.TemporaryDirectory(prefix="skill-router-benchmark-") as folder:
        router = _fixture(Path(folder), agent, skills)
        for model in models:
            options = {}
            if model == "onnx" and model_dir:
                options["model_dir"] = str(model_dir.resolve())
            if model == "ollama" and ollama_model:
                options["ollama_model"] = ollama_model
            if options:
                op = router.preview([{"action": "config", "values": options}])
                router.apply(op["operation"])
            try:
                runs.append(_run(router, cases, model, timeout, count))
            finally:
                _worker.close()
            if options:
                op = router.preview([{"action": "config", "values": dict.fromkeys(options)}])
                router.apply(op["operation"])
    report = {
        "dataset": dataset,
        "fixture_hash": digest([skills, cases]),
        "agent": agent,
        "environment": {
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
            "os": platform.system(),
            "arch": platform.machine(),
        },
        "tokenizer": "o200k_base" if count else None,
        "timeout": timeout,
        "runs": runs,
        "note": "Offline fixture. Exact ordered reads, including no-skill cases. Warm route latencies in ms. "
        "Context estimates include the hook hint, step list and skill bodies only. "
        "Host prompts, tool schemas, caching and task completion are unmeasured.",
    }
    target = database.with_suffix(".benchmark.json")
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out:
        out.write((json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    try:
        Path(out.name).replace(target)
    finally:
        Path(out.name).unlink(missing_ok=True)
    return report
