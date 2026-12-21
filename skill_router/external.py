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


def rerank(router, query, config, items, result):
    """Reorder the leading Recall by external scores. Never add, select or drop a Version."""
    if not router.allow_external or config["mode"] not in {"hybrid", "jev"}:
        raise PermissionError("external rerank unavailable")
    by_id = {item["id"]: item for item in items}
    leading = result["items"][:24]
    try:
        native = set()
        if any(by_id[entry["id"]].get("inventory") for entry in leading):
            from .probes.codex import list_skills
            from .sources import from_codex

            rows, _ = from_codex(list_skills(router.project), router.project)
            native = {
                (r.path, r.source.key)
                for r in rows
                if r.enabled and r.automatic and set(r.requires) <= router.tools
            }
        # Only the five leading matches with short descriptions need extra evidence.
        payloads = []
        for n, entry in enumerate(leading):
            item = by_id[entry["id"]]
            excerpt = config["privacy"] == "full" and n < 5 and len(item["description"]) < 128
            payloads.append(_payload(router, item, excerpt, native))
        with connect(router.database) as db:
            if revision(db) != result["revision"]:
                raise Conflict("configuration changed")
    except (ValueError, OSError, RuntimeError):
        result["fallback"] = "candidate_changed"
        return
    answer = jev.rerank(query, payloads, config["privacy"], timeout=config["timeout"])
    result["requests"] = answer["requests"]
    result["provider"] = {
        k: answer[k] for k in ("model", "input_tokens", "output_tokens", "cost", "error")
    }
    if answer["error"]:
        result["fallback"] = answer["error"]
        return
    scores = answer["scores"]
    for entry in leading:
        entry["external"] = round(scores[entry["id"]], 4)
        entry["confidence"] = entry["external"]
    leading.sort(key=lambda e: -e["external"])
    result["items"][: len(leading)] = leading
    result["actual_mode"] = config["mode"]
    result["fallback"] = None
