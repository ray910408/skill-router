"""Measure local query encoding, worker IPC and scoring with a warm document cache."""

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from skill_router.benchmark import _latencies, _load
from skill_router.embeddings import _worker, semantic_search


def measure(model, size, samples):
    # Additional distinct documents exercise scaling. Their invented IDs carry no intent.
    skills = _load("skills")
    documents = {}
    for i in range(size):
        item = skills[i % len(skills)]
        documents[f"{i:024x}"] = f"{item['name']}-{i} {item['description']}"
    cases = _load("blind")
    config = {"model": model, "timeout": 60}
    timing = []
    order = hashlib.sha256()
    with TemporaryDirectory() as directory:
        cache = Path(directory) / "vectors.sqlite"
        try:
            _, status = semantic_search("warm up", documents, config, cache)
            if status["fallback"]:
                raise RuntimeError(status["fallback"])
            for i in range(samples):
                query = cases[i % len(cases)]["query"]
                start = time.perf_counter()
                ranking, status = semantic_search(query, documents, config, cache)
                timing.append((time.perf_counter() - start) * 1000)
                if status["fallback"] or status["cache_hits"] != size or len(ranking) != size:
                    raise RuntimeError("expected a complete, warm semantic ranking")
                for key, score in ranking:
                    order.update(f"{key} {score:.8f}\n".encode())
            rss = None
            try:
                import psutil
            except ImportError:
                pass
            else:
                # A Windows venv launcher can be the parent of the actual interpreter.
                worker = psutil.Process(_worker.child.pid)
                processes = [worker, *worker.children(recursive=True)]
                rss = round(sum(p.memory_info().rss for p in processes) / 2**20, 1)
            return {
                "model": model,
                "space": status["space"],
                "documents": size,
                **_latencies(timing),
                "worker_rss_mib": rss,
                "ranking_sha256": order.hexdigest(),
            }
        finally:
            _worker.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=("minilm", "e5"), default="minilm")
    parser.add_argument("--sizes", nargs="+", type=int, default=[20, 256, 1024, 4096])
    parser.add_argument("--samples", type=int, default=80)
    args = parser.parse_args()
    if min(args.sizes) < 1 or args.samples < 1:
        parser.error("sizes and sample count must be positive")
    for size in args.sizes:
        print(json.dumps(measure(args.model, size, args.samples)), flush=True)


if __name__ == "__main__":
    main()
