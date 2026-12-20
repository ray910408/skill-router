"""Authorization boundary between the local ranker and the optional remote provider."""

from pathlib import Path

from . import jev
from .sources import Source, check_policy
from .store import Conflict, connect, read_checked, revision


def _payload(router, item, include_snippet, native):
    source = Source(
        item["source"],
        Path(item["root"]),
        item["agent"],
        router.project,
        compatible=tuple(item["compatible"]),
    )
    record = check_policy(source, Path(item["path"]))
    if (
        item["unavailable"]
        or record.fingerprint != item["fingerprint"]
        or not record.enabled
        or not record.automatic
        or not set(record.requires) <= router.tools
    ):
        raise Conflict("candidate changed")
    if item.get("inventory") and (record.path, source.key) not in native:
        raise Conflict("native source changed")
    payload = {k: item[k] for k in ("id", "name", "description", "tags")}
    if include_snippet:
        body = read_checked(item).replace("\r\n", "\n")
        if body.startswith("---\n"):
            body = body.partition("\n---")[2]
        # Filter the complete field before truncating so multiline secrets are detected.
        if len(body) <= 65536:
            payload["snippet"] = body.strip()
    return payload


def review(router, query, config, items, result, pool):
    if not router.allow_external or result["simulate"] or config["mode"] not in {"hybrid", "jev"}:
        raise PermissionError("external review unavailable")
    by_id = {item["id"]: item for item in items}
    # Prioritize sentence order before the rest of the resolved inventory.
    priority = {step["id"]: n for n, step in enumerate(result["steps"])}
    ordered = sorted(pool, key=lambda step: priority.get(step["id"], len(priority)))
    if config["mode"] == "hybrid":
        ordered = ordered[: max(24, len(priority))]
    try:
        native = set()
        if any(by_id[step["id"]].get("inventory") for step in ordered):
            from .probes.codex import list_skills
            from .sources import from_codex

            rows, _ = from_codex(list_skills(router.project), router.project)
            native = {
                (r.path, r.source.key)
                for r in rows
                if r.enabled and r.automatic and set(r.requires) <= router.tools
            }
        # Only the leading plausible matches with short descriptions need extra evidence.
        requested = set(result["candidates"][:5]) | set(priority)
        payloads = []
        for step in ordered:
            item = by_id[step["id"]]
            excerpt = (
                config["privacy"] == "full"
                and item["id"] in requested
                and len(item["description"]) < 128
            )
            payloads.append(_payload(router, item, excerpt, native))
        with connect(router.database) as db:
            if revision(db) != result["revision"]:
                raise Conflict("configuration changed")
    except (ValueError, OSError, RuntimeError):
        result["fallback"] = "candidate_changed"
        return
    decision = jev.decide(query, payloads, config["privacy"], timeout=config["timeout"])
    result["requests"] = decision["requests"]
    result["provider"] = {
        k: decision[k]
        for k in ("model", "input_tokens", "output_tokens", "cost", "staged", "error")
    }
    if decision["error"]:
        result["fallback"] = decision["error"]
        return
    result["steps"] = [s for s in ordered if s["id"] in decision["selected"]]
    result["actual_mode"] = config["mode"]
    result["fallback"] = None
