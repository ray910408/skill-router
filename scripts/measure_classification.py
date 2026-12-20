"""Compare classification policies using the checked-in synthetic fixtures."""

import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from skill_router.service import Router  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "classification.json"
POLICIES = ("smart", "auto", "manual")
SOURCE = "custom:classification"


def rate(count: int, total: int) -> float | None:
    return count / total if total else None


def snapshot(router: Router, expected: dict[str, str]) -> dict[str, dict]:
    result = router.search(source=SOURCE, limit=max(1, len(expected)))
    items = {item["name"]: item for item in result["items"]}
    if result["total"] != len(expected) or items.keys() != expected.keys():
        raise RuntimeError("Catalog does not match the classification fixture")
    return items


def scan(router: Router, expected: dict[str, str], *, rebuild=False) -> dict[str, dict]:
    result = router.scan(only_custom=True, rebuild=rebuild)
    if result["diagnostics"] or result["count"] != len(expected):
        raise RuntimeError("Classification fixture scan did not complete")
    return snapshot(router, expected)


def measure_policy(workspace: Path, rows: list[dict], policy: str) -> dict:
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
    config = router.preview(
        [
            {
                "action": "config",
                "values": {
                    "sources": [{"key": SOURCE, "root": str(source), "compatible": ["codex"]}],
                    "policies": {SOURCE: policy},
                    "model": "off",
                    "mode": "local",
                },
            }
        ]
    )
    router.apply(config["operation"])

    expected = {row["name"]: row["expected"] for row in rows}
    initial = scan(router, expected)
    assigned = [name for name, item in initial.items() if item["category"]]
    pending = sum(item["pending"] for item in initial.values())
    unclassified = sum(not item["category"] and not item["pending"] for item in initial.values())
    wrong = sum(initial[name]["category"] != expected[name] for name in assigned)
    needed = [name for name, item in initial.items() if item["category"] != expected[name]]
    corrected = [name for name in needed if expected[name]]
    unavailable = 0
    clears = [name for name in needed if not expected[name]]
    for names, clearing in ((corrected, False), (clears, True)):
        if not names:
            continue
        try:
            preview = router.preview(
                [
                    {"action": "edit", "id": initial[name]["id"], "category": expected[name]}
                    for name in names
                ]
            )
        except ValueError as exc:
            if not clearing or str(exc) != "invalid category":
                raise
            unavailable = len(names)
        else:
            router.apply(preview["operation"])
            if clearing:
                corrected.extend(names)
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
    rebuilt = scan(Router(database, workspace), expected, rebuild=True)
    if any(rebuilt[name]["fingerprint"] == item["fingerprint"] for name, item in initial.items()):
        raise RuntimeError("Classification rebuild did not read the updated fixtures")

    return {
        "automatic": len(assigned),
        "automatic_rate": rate(len(assigned), len(rows)),
        "pending": pending,
        "pending_rate": rate(pending, len(rows)),
        "unclassified": unclassified,
        "wrong_automatic": wrong,
        "wrong_automatic_rate": rate(wrong, len(assigned)),
        "corrections_needed": len(needed),
        "corrections_applied": len(corrected),
        "unavailable_clear_edits": unavailable,
        "corrections_persisted": sum(
            rebuilt[name]["category"] == expected[name] for name in corrected
        ),
        "corrected_reviews_reopened": sum(rebuilt[name]["pending"] for name in corrected),
        "corrections_remaining_after_rescan": sum(
            item["category"] != expected[name] for name, item in rebuilt.items()
        ),
    }


def compare(rows: list[dict]) -> dict:
    if len({row["name"] for row in rows}) != len(rows):
        raise ValueError("Classification fixture names must be unique")
    with TemporaryDirectory(prefix="skill-router-classification-") as directory:
        root = Path(directory)
        return {
            "cases": len(rows),
            "policies": {
                policy: measure_policy(root / policy, rows, policy) for policy in POLICIES
            },
        }


def main() -> int:
    rows = json.loads(FIXTURE.read_text(encoding="utf-8"))
    report = compare(rows)
    print(json.dumps(report, indent=2))
    return int(
        any(
            policy["corrections_persisted"] != policy["corrections_applied"]
            for policy in report["policies"].values()
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
