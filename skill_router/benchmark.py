"""Reproducible offline evaluation. The router sees queries, never reference labels."""

import hashlib
import json
import math
import os
import platform
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

from .embeddings import _worker
from .hooks import native_command, response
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


def _fixture(root, agent, skills, examples=None):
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
    values = {"sources": [source], **({"examples": examples} if examples else {})}
    operation = router.preview([{"action": "config", "values": values}])
    router.apply(operation["operation"])
    scan = router.scan(only_custom=True)
    if scan["count"] != len(skills) or scan["diagnostics"]:
        raise RuntimeError("incomplete benchmark catalog")
    return router


_KS = (1, 3, 5)


def _calibration(pairs, bins=10):
    """Expected calibration error and Brier score over (confidence, relevant) pairs."""
    if not pairs:
        return None
    error = 0.0
    for b in range(bins):
        group = [(c, y) for c, y in pairs if min(int(c * bins), bins - 1) == b]
        if group:
            gap = sum(y for _, y in group) - sum(c for c, _ in group)
            error += abs(gap) / len(pairs)
    brier = sum((c - y) ** 2 for c, y in pairs) / len(pairs)
    return {"ece": round(error, 4), "brier": round(brier, 4), "items": len(pairs)}


def score(cases, observed):
    """Recall is order-free. The shortlist is what the host model sees."""
    total = len(cases)
    if total == 0 or total != len(observed):
        raise ValueError("invalid sample counts")
    failures = []
    positive = steps = listed = listed_all = shown = forbidden = exact = 0
    hits = dict.fromkeys(_KS, 0)
    complete = dict.fromkeys(_KS, 0)
    empty, unneeded = Counter(), Counter()
    pairs = []
    legacy = all("steps" in row for row in observed)
    breakdown = {}
    for case, result in zip(cases, observed, strict=True):
        need = set(case["required"])
        ranked = result["ranked"]
        shortlist = set(result["shortlist"])
        shown += len(shortlist)
        overlap = sorted(shortlist & set(case["forbidden"]))
        forbidden += bool(overlap)
        for name, confidence in (result.get("confidence") or {}).items():
            pairs.append((confidence, int(name in need)))
        if need:
            positive += 1
            steps += len(need)
            for k in _KS:
                hits[k] += len(need & set(ranked[:k]))
                complete[k] += need <= set(ranked[:k])
            listed += len(need & shortlist)
            listed_all += need <= shortlist
            ok = need <= set(ranked[:3])
        else:
            unneeded[case["kind"]] += 1
            empty[case["kind"]] += not shortlist
            # The host model applies exclusions; only "none" cases must stay silent.
            ok = case["kind"] != "none" or not shortlist
        if legacy:
            exact += case["required"] == result["steps"]
        for label in (case["language"], case["kind"]):
            group = breakdown.setdefault(label, {"cases": 0, "correct": 0})
            group["cases"] += 1
            group["correct"] += ok
        if not ok:
            failures.append(
                {
                    "id": case["id"],
                    "expected": case["required"],
                    "ranked": ranked[:5],
                    "shortlist": sorted(shortlist),
                }
            )

    def share(count, base):
        return round(count / base, 4) if base else None

    return {
        "cases": total,
        "positive_cases": positive,
        "negative_cases": total - positive,
        "required_steps": steps,
        **{f"recall_at_{k}": share(hits[k], steps) for k in _KS},
        **{f"complete_at_{k}": share(complete[k], positive) for k in _KS},
        "shortlist_recall": share(listed, steps),
        "shortlist_complete": share(listed_all, positive),
        "mean_shortlist": round(shown / total, 3),
        "empty_on_none": share(empty["none"], unneeded["none"]),
        "empty_on_negative": share(empty["negative"], unneeded["negative"]),
        "forbidden_listed": forbidden,
        "calibration": _calibration(pairs),
        "exact": share(exact, total) if legacy else None,
        "breakdown": breakdown,
        "failures": failures,
    }


def effect_accuracy(items, gold):
    labelled = [i for i in items if i["name"] in gold]
    if not labelled or any("effect" not in i for i in labelled):
        return None
    wrong = sorted(i["name"] for i in labelled if i["effect"] != gold[i["name"]])
    return {
        "accuracy": round(1 - len(wrong) / len(labelled), 4),
        "items": len(labelled),
        "errors": wrong,
    }


def _observe(decision, names):
    """Map one decision to the names it ranked and the names shown to the host."""
    if "items" in decision:
        ranked = [names[i["id"]] for i in decision["items"]]
        return {
            "ranked": ranked,
            "shortlist": [names[i] for i in decision["shortlist"]],
            "confidence": {names[i["id"]]: i["confidence"] for i in decision["items"]},
        }
    selected = [names[step["id"]] for step in decision["steps"]]
    return {
        "ranked": [names[i] for i in decision["candidates"]],
        "shortlist": selected,
        "steps": selected,
    }


def _hook_latency(router, model, cases, samples, role, expected, native_hook, deadline=2.5):
    """Wall time of the hook command, including interpreter startup.

    The first call finds no daemon, starts one and answers lexically. The timed samples run
    after the daemon has loaded the model, as they would for later prompts in a Session.
    A warm response that differs from the direct Recall, for example after a model timeout
    on a busy machine, is counted in the result instead of discarding the run. Compare
    timings only when mismatches and native_fallbacks are both zero.
    """
    if not samples:
        return None
    from . import daemon

    op = router.preview([{"action": "config", "values": {"model": model}}])
    router.apply(op["operation"])
    # Same isolated interpreter as the adapter's `-I -m skill_router`, without requiring installation.
    flags = [
        "--project",
        str(router.project),
        "--db",
        str(router.database),
        "--agent",
        router.agent,
        "--role",
        role,
    ]
    command = (
        native_command(native_hook, flags, deadline)
        if native_hook
        else [
            sys.executable,
            "-I",
            "-c",
            "import sys;sys.path.insert(0,sys.argv.pop(1));from skill_router.cli import main;raise SystemExit(main())",
            str(Path(__file__).resolve().parent.parent),
            "hook",
            "--deadline",
            str(deadline),
            *flags,
        ]
    )
    times = []
    answered = 0
    mismatched = Counter()
    fallbacks = None
    previous = os.environ.get("SKILL_ROUTER_STATE")
    with tempfile.TemporaryDirectory(
        prefix="skill-router-daemon-", ignore_cleanup_errors=True
    ) as state:
        os.environ["SKILL_ROUTER_STATE"] = state

        def hook(prompt):
            event = {
                "hook_event_name": "UserPromptSubmit",
                "session_id": "benchmark",
                "cwd": str(router.project),
                "prompt": prompt,
            }
            start = time.perf_counter()
            done = subprocess.run(
                command,
                input=json.dumps(event).encode(),
                capture_output=True,
                timeout=30,
                check=True,
            )
            return (time.perf_counter() - start) * 1000, json.loads(done.stdout)

        try:
            cold, _ = hook(cases[0]["query"])
            ready = time.monotonic() + 60
            while True:
                try:
                    request = {
                        "op": "recall",
                        "db": str(router.database),
                        "project": str(router.project),
                        "agent": router.agent,
                        "query": "warm up",
                        "timeout": 30,
                    }
                    daemon.call(request, 30)
                    break
                except daemon.Unavailable:
                    if time.monotonic() > ready:
                        raise RuntimeError("daemon did not start") from None
                    time.sleep(0.1)
            for i in range(samples):
                index = i % len(cases)
                elapsed, output = hook(cases[index]["query"])
                if digest(output) != expected[index]:
                    mismatched[cases[index]["id"]] += 1
                times.append(elapsed)
                answered += bool(output)
            if native_hook:
                fallbacks = samples - daemon.call({"op": "status"}, 5)["native_events"]
        finally:
            try:
                daemon.call({"op": "stop"}, 5)
                # The reply precedes the end of the accept loop and release of daemon.lock.
                until = time.monotonic() + 3
                while (Path(state) / "daemon.json").exists() and time.monotonic() < until:
                    time.sleep(0.02)
            except (daemon.Unavailable, OSError, RuntimeError):
                pass
            if previous is None:
                os.environ.pop("SKILL_ROUTER_STATE", None)
            else:
                os.environ["SKILL_ROUTER_STATE"] = previous
            op = router.preview([{"action": "config", "values": {"model": None}}])
            router.apply(op["operation"])
    return {
        **_latencies(times),
        "client": "native" if native_hook else "python",
        "max_ms": round(max(times), 3),
        "answered": answered,
        "mismatches": mismatched.total(),
        "mismatched_cases": sorted(mismatched),
        "native_fallbacks": fallbacks,
        "cold_ms": round(cold, 3),
    }


def _latencies(samples):
    return {
        "samples": len(samples),
        "p50_ms": round(statistics.median(samples), 3),
        "p95_ms": round(sorted(samples)[math.ceil(len(samples) * 0.95) - 1], 3)
        if len(samples) >= 50
        else None,
    }


def _run(router, cases, model, timeout, count, hook_samples=0, role="assist", native_hook=None):
    rows = router.search(limit=500)["items"]
    names = {row["id"]: row["name"] for row in rows}
    latencies = []
    reads = []
    observed = []
    expected = []
    fallback = Counter()
    parts = Counter()
    if count:
        parts.update(
            {"catalog": count(encode(sorted((r["name"], r["description"]) for r in rows)))}
        )
    # Warm up on a separate query with a fresh process and per-model vector space.
    _worker.close()
    t0 = time.perf_counter()
    warmup = router.recall("benchmark", model=model, timeout=timeout, role=role)
    cold = round((time.perf_counter() - t0) * 1000, 3)
    cache_hits = 0
    for case in cases:
        start = time.perf_counter()
        decision = router.recall(case["query"], model=model, timeout=timeout, role=role)
        latencies.append((time.perf_counter() - start) * 1000)
        if decision["requests"] or decision["actual_mode"] != "local":
            raise RuntimeError("unexpected external request")
        if decision["fallback"]:
            fallback[decision["fallback"]] += 1
        cache_hits += decision["semantic"]["cache_hits"]
        row = _observe(decision, names)
        if hook_samples:
            expected.append(digest(response(decision)))
        bodies = [
            router.read_skill(r["id"], r["fingerprint"])["content"]
            for r in rows
            if r["name"] in row["shortlist"]
        ]
        reads.append((time.perf_counter() - start) * 1000)
        if count and bodies:
            parts["bodies"] += sum(count(body) for body in bodies)
            hint = response(decision).get("hookSpecificOutput", {}).get("additionalContext", "")
            parts["hook"] += count(hint)
        observed.append(row)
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
        "hook": _hook_latency(router, model, cases, hook_samples, role, expected, native_hook),
        "context_tokens": None,
        "components": None,
    }
    if count:
        summary["components"] = {
            k: round(parts[k] / (1 if k == "catalog" else len(cases)), 2)
            for k in ("catalog", "bodies", "hook")
        }
        summary["context_tokens"] = round(sum(parts[k] for k in ("bodies", "hook")) / len(cases), 2)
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
    hook_samples=0,
    role="assist",
    native_hook=None,
    examples=None,
):
    if (
        dataset not in ("tuning", "evaluation", "holdout", "workflows", "blind")
        or not models
        or len(models) != len(set(models))
        or not 0 <= hook_samples <= 500
        or role not in ("assist", "replace")
        or native_hook
        and not hook_samples
    ):
        raise ValueError("use a built-in dataset and distinct models")
    skills = _load("skills")
    cases = _load(dataset)
    count = _counter(token_table)
    runs = []
    with tempfile.TemporaryDirectory(prefix="skill-router-benchmark-") as folder:
        router = _fixture(Path(folder), agent, skills, examples)
        effect = effect_accuracy(router.search(limit=500)["items"], _load("effects"))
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
                runs.append(
                    _run(router, cases, model, timeout, count, hook_samples, role, native_hook)
                )
            finally:
                _worker.close()
            if options:
                op = router.preview([{"action": "config", "values": dict.fromkeys(options)}])
                router.apply(op["operation"])
    report = {
        "dataset": dataset,
        "fixture_hash": digest([skills, cases]),
        "examples_hash": digest(examples) if examples else None,
        "agent": agent,
        "role": role,
        "environment": {
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
            "os": platform.system(),
            "arch": platform.machine(),
        },
        "tokenizer": "o200k_base" if count else None,
        "timeout": timeout,
        "effect": effect,
        "runs": runs,
        "note": "Offline fixture. Order-free recall of required skills, shortlist shown to the host "
        "and silence on no-skill cases. Warm route latencies in ms; hook latency includes startup. "
        "Context estimates include the hook hint and shortlisted skill bodies only. "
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
