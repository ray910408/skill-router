"""Evaluate retrieval against an independent catalog without fitting on its labels."""

import argparse
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from skill_router.benchmark import _fixture, _run
from skill_router.embeddings import _worker
from skill_router.store import digest

FIXTURE = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "transfer.json"


def evaluate(models, role="assist", examples=None):
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    runs = []
    with TemporaryDirectory() as folder:
        router = _fixture(Path(folder), "codex", data["skills"], examples)
        for model in models:
            try:
                run = _run(router, data["cases"], model, 30, None, role=role)
                if run["fallback"] or run["requests"] or run["warmup"]["fallback"]:
                    raise RuntimeError("expected local inference with no fallbacks")
                runs.append(run)
            finally:
                _worker.close()
    examples_hash = digest(examples) if examples else None
    return {
        "fixture_hash": digest(data),
        "examples_hash": examples_hash,
        "role": role,
        "runs": runs,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--models", nargs="+", default=["off", "minilm", "e5"], choices=("off", "minilm", "e5")
    )
    parser.add_argument("--role", choices=("assist", "replace"), default="assist")
    parser.add_argument("--examples", type=Path, help="JSON object of example requests")
    args = parser.parse_args()
    examples = json.loads(args.examples.read_text(encoding="utf-8")) if args.examples else None
    print(json.dumps(evaluate(args.models, args.role, examples), indent=2))


if __name__ == "__main__":
    main()
