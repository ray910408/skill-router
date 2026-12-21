"""Compare classification policies using the checked-in synthetic fixtures."""

import argparse
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from skill_router.service import Router  # noqa: E402

FIXTURES = {
    "calibration": ROOT / "tests" / "fixtures" / "classification.json",
    "holdout": ROOT / "tests" / "fixtures" / "classification_holdout.json",
}
POLICIES = ("smart", "auto", "manual")
MODELS = ("off", "minilm", "e5")
SOURCE = "custom:classification"


def rate(count: int, total: int) -> float | None:
    return count / total if total else None


def snapshot(router: Router, expected: dict[str, str]) -> dict[str, dict]:
    result = router.search(source=SOURCE, limit=max(1, len(expected)))
    items = {item["name"]: item for item in result["items"]}
    if result["total"] != len(expected) or items.keys() != expected.keys():
        raise RuntimeError("Catalog does not match the classification fixture")
    return items


def scan(
    router: Router, expected: dict[str, str], *, model="off", rebuild=False
) -> tuple[dict[str, dict], dict]:
    result = router.scan(only_custom=True, rebuild=rebuild)
    if result["diagnostics"] or result["count"] != len(expected):
        raise RuntimeError("Classification fixture scan did not complete")
    classification = result.get("classification", {})
    if model != "off":
        if classification.get("fallback"):
            raise RuntimeError(
                f"Semantic classification ({model}) fell back: {classification['fallback']}"
            )
        if classification.get("model") != model:
            raise RuntimeError(f"Semantic classification ({model}) did not run")
    return snapshot(router, expected), classification


def measure_policy(workspace: Path, rows: list[dict], policy: str, *, model="off") -> dict:
    source = workspace / "skills"
    source.mkdir(parents=True)
    files = []
    for index, row in enumerate(rows):
        path = source / f"fixture-{index}" / "SKILL.md"
        path.parent.mkdir(parents=True)
        metadata = yaml.safe_dump(
            {key: row[key] for key in ("name", "description")}, allow_unicode=True
        )
        content = f"---\n{metadata}---\n\nSynthetic skill fixture.\n"
        path.write_text(content, encoding="utf-8")
        files.append((path, content))

    database = workspace / "catalog.sqlite3"
    router = Router(database, workspace)
    settings = {
        "sources": [{"key": SOURCE, "root": str(source), "compatible": ["codex"]}],
        "policies": {SOURCE: policy},
        "model": model,
        "mode": "local",
        "classification": "semantic",
        "timeout": 20,
    }
    config = router.preview([{"action": "config", "values": settings}])
    router.apply(config["operation"])

    expected = {row["name"]: row["expected"] for row in rows}
    initial, classification = scan(router, expected, model=model)
    assigned = [name for name, item in initial.items() if item["category"]]
    pending = sum(item["pending"] for item in initial.values())
    unclassified = sum(not item["category"] and not item["pending"] for item in initial.values())
    wrong = sum(initial[name]["category"] != expected[name] for name in assigned)
    needed = [name for name, item in initial.items() if item["category"] != expected[name]]
    corrected = []
    if needed:
        changes = []
        for name in needed:
            label = expected[name]
            edit = {"category": label} if label else {"clear_category": True}
            changes.append({"action": "edit", "id": initial[name]["id"], **edit})
        preview = router.preview(changes)
        router.apply(preview["operation"])
        corrected = needed
    after_edit = snapshot(router, expected)
    if any(
        after_edit[name]["category"] != expected[name] or after_edit[name]["pending"]
        for name in corrected
    ):
        raise RuntimeError("Classification correction did not take effect")

    for path, content in files:
        path.write_text(
            content + "Fixture body updated without changing its purpose.\n", encoding="utf-8"
        )
    rebuilt, _ = scan(Router(database, workspace), expected, model=model, rebuild=True)
    if any(rebuilt[name]["fingerprint"] == item["fingerprint"] for name, item in initial.items()):
        raise RuntimeError("Classification rebuild did not read the updated fixtures")

    proposed = sum(item["proposal"]["category"] == expected[name] for name, item in initial.items())
    metrics = {
        "accuracy": rate(len(rows) - len(needed), len(rows)),
        "proposal_accuracy": rate(proposed, len(rows)),
        "automatic": len(assigned),
        "automatic_rate": rate(len(assigned), len(rows)),
        "pending": pending,
        "pending_rate": rate(pending, len(rows)),
        "unclassified": unclassified,
        "wrong_automatic": wrong,
        "wrong_automatic_rate": rate(wrong, len(assigned)),
        "corrections_needed": len(needed),
        "corrections_applied": len(corrected),
        "cleared_categories": sum(not expected[name] for name in corrected),
        "corrections_persisted": sum(
            rebuilt[name]["category"] == expected[name] for name in corrected
        ),
        "corrected_reviews_reopened": sum(rebuilt[name]["pending"] for name in corrected),
        "corrections_remaining_after_rescan": sum(
            item["category"] != expected[name] for name, item in rebuilt.items()
        ),
    }
    if model != "off":
        proposals = {
            name: item["proposal"]["category"]
            for name, item in initial.items()
            if item["proposal"]["reason"] == "semantic"
        }
        correct = sum(category == expected[name] for name, category in proposals.items())
        metrics.update(
            semantic_evaluated=classification["evaluated"],
            semantic_proposals=len(proposals),
            correct_semantic_proposals=correct,
            wrong_semantic_proposals=len(proposals) - correct,
        )
    return metrics


def compare(rows: list[dict], *, model="off") -> dict:
    if model not in MODELS:
        raise ValueError(f"Unknown classification model: {model}")
    if len({row["name"] for row in rows}) != len(rows):
        raise ValueError("Classification fixture names must be unique")
    with TemporaryDirectory(prefix="skill-router-classification-") as directory:
        root = Path(directory)
        report = {
            "cases": len(rows),
            "policies": {
                policy: measure_policy(root / policy, rows, policy, model=model)
                for policy in POLICIES
            },
        }
        if model != "off":
            report["model"] = model
        return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=MODELS, default="off")
    parser.add_argument("--dataset", choices=FIXTURES, default="calibration")
    args = parser.parse_args()
    rows = json.loads(FIXTURES[args.dataset].read_text(encoding="utf-8"))
    report = compare(rows, model=args.model)
    if args.dataset != "calibration":
        report["dataset"] = args.dataset
    print(json.dumps(report, indent=2))
    return int(
        any(
            policy["corrections_persisted"] != policy["corrections_applied"]
            for policy in report["policies"].values()
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
