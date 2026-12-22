"""Measure warm Router.recall on a scaled catalog, optionally against another checkout."""

import argparse
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory


def prepare(root, size, model):
    from skill_router.benchmark import _load
    from skill_router.service import Router

    library = root / "library"
    skills = _load("skills")
    for index in range(size):
        item = skills[index % len(skills)]
        name = f"{item['name']}-{index}"
        folder = library / name
        folder.mkdir(parents=True)
        description = json.dumps(item["description"])
        (folder / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: {description}\n---\nbody", encoding="utf-8"
        )
    router = Router(root / "bench.sqlite", root)
    source = {"key": "custom:scale", "root": str(library), "compatible": ["codex"]}
    config = {"sources": [source], "classification": "manual", "model": model, "timeout": 60}
    operation = router.preview([{"action": "config", "values": config}])
    router.apply(operation["operation"])
    scan = router.scan(only_custom=True)
    if scan["count"] != size or scan["diagnostics"]:
        raise RuntimeError("incomplete benchmark catalog")


def measure(root, queries):
    from skill_router.benchmark import _latencies, _worker
    from skill_router.service import Router
    from skill_router.store import encode

    router = Router(root / "bench.sqlite", root)
    times = []
    answers = hashlib.sha256()
    try:
        for query in ["warmup", *queries]:
            start = time.perf_counter()
            result = router.recall(query)
            times.append((time.perf_counter() - start) * 1000)
            if result["fallback"] or result["requests"] or result["actual_mode"] != "local":
                raise RuntimeError("expected local Recall without fallback")
            answers.update(encode([result[k] for k in ("items", "shortlist", "excluded")]).encode())
        return {**_latencies(times[1:]), "answers_sha256": answers.hexdigest()}
    finally:
        _worker.close()


def compare(checkout, root, queries):
    # Import the other checkout in a fresh interpreter. Both use the same paths and
    # database so stable IDs (including the final tie-break) match for the entire pair.
    code = (
        "import json, sys, runpy, pathlib\n"
        "measure = runpy.run_path(sys.argv[1])['measure']\n"
        "print(json.dumps(measure(pathlib.Path(sys.argv[2]), json.load(sys.stdin))))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code, str(Path(__file__).resolve()), str(root)],
        cwd=checkout,
        input=json.dumps(queries),
        text=True,
        stdout=subprocess.PIPE,
        check=True,
    )
    return json.loads(result.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=("off", "minilm", "e5"), default="minilm")
    parser.add_argument("--sizes", nargs="+", type=int, default=[20, 256, 1024])
    parser.add_argument("--baseline", type=Path, help="checkout with the same catalog schema")
    args = parser.parse_args()
    if min(args.sizes) < 1:
        parser.error("sizes must be positive")
    if args.baseline and not (args.baseline / "skill_router" / "service.py").is_file():
        parser.error("expected a Skill Router checkout")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from skill_router.benchmark import _load

    queries = [case["query"] for case in _load("blind")]
    for size in args.sizes:
        with TemporaryDirectory() as folder:
            root = Path(folder)
            prepare(root, size, args.model)
            report = {"model": args.model, "size": size}
            if args.baseline:
                report["before"] = compare(args.baseline, root, queries)
            report["after"] = measure(root, queries)
            print(json.dumps(report), flush=True)
            if (
                args.baseline
                and report["before"]["answers_sha256"] != report["after"]["answers_sha256"]
            ):
                raise RuntimeError("Recall outputs changed")


if __name__ == "__main__":
    main()
