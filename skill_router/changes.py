"""Durable previews. A write requires an opaque, project-bound operation ID."""

import json
import uuid
from pathlib import Path

from .settings import scope, scoped, strings, text, validate
from .store import (
    Conflict,
    canonical,
    encode,
    index_facets,
    materialize,
    read_checked,
    revision,
    writing,
)


def _current(db, project: Path, key: str) -> tuple[dict, dict, int]:
    row = db.execute(
        "SELECT r.data,d.data,r.rowid FROM records r JOIN decisions d USING(id) WHERE project=? AND r.id=?",
        (canonical(project), key),
    ).fetchone()
    if not row:
        raise ValueError("unknown item in this project")
    return json.loads(row[0]), json.loads(row[1]), row[2]


def _edit(item: dict, old: dict, change: dict) -> dict:
    action = change["action"]
    result = {**old, "pending": False}
    if action in ("accept", "skip") and not old["pending"]:
        raise Conflict("no pending decision")
    if action == "skip":
        result["skipped"] = old["signature"]
    elif action == "accept":
        result["automatic"] = old["proposal"]
        # A reviewer accepted this category. A future conflict needs a new decision.
        result["category"] = old["proposal"]["category"]
        result["effect"] = old["proposal"].get("effect") or ""
    elif action == "edit":
        if "clear_category" in change:
            if change["clear_category"] is not True or "category" in change:
                raise ValueError("use clear_category=true or a category")
            # Absence inherits the automatic suggestion. A deliberate blank
            # records a durable choice to keep the primary category unset.
            result["category"] = ""
        elif "category" in change:
            if not text(change["category"]):
                raise ValueError("invalid category")
            result["category"] = change["category"]
        if ("effect" in change or "clear_effect" in change) and item.get("declared_effect"):
            raise ValueError("the skill author declared this effect")
        if "clear_effect" in change:
            if change["clear_effect"] is not True or "effect" in change:
                raise ValueError("use clear_effect=true or an effect")
            result["effect"] = ""
        elif "effect" in change:
            if change["effect"] not in ("read-only", "modifying"):
                raise ValueError("invalid effect")
            result["effect"] = change["effect"]
        add, remove = change.get("add", []), change.get("remove", [])
        if not strings(add) or not strings(remove) or set(add) & set(remove):
            raise ValueError("invalid tag change")
        fields = ("category", "clear_category", "effect", "clear_effect")
        if not (add or remove or any(field in change for field in fields)):
            raise ValueError("empty edit")
        if add or remove:
            result["add"] = sorted((set(old.get("add", [])) | set(add)) - set(remove))
            result["remove"] = sorted((set(old.get("remove", [])) | set(remove)) - set(add))
    else:
        raise ValueError("invalid action")
    return result


def _item_diff(item, state):
    visible = materialize(item, state)
    return {k: visible[k] for k in ("category", "tags", "effect", "pending")}


def _delta(kind, key, before, after, display: dict) -> dict:
    fields = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    if not fields:
        raise ValueError("no changes")
    return {
        "kind": kind,
        "key": key,
        "before": {k: before.get(k) for k in fields},
        "after": {k: after.get(k) for k in fields},
        "display": display,
    }


def _build(db, project, change):
    if not isinstance(change, dict) or "action" not in change:
        raise ValueError("expected an action")
    if change["action"] == "config":
        if change.get("scope", "project") not in ("global", "project"):
            raise ValueError("invalid scope")
        path = None if change.get("scope") == "global" else project
        name = change.get("name", "")
        key = scope(path, name)
        old = scoped(db, key)
        values = change.get("values")
        if not isinstance(values, dict) or not values:
            raise ValueError("expected settings")
        for k, v in values.items():
            validate(k, v, name)
        after = _merge(old, values)
        return _delta(
            "config",
            key,
            old,
            after,
            {
                "scope": "project" if path else "global",
                "name": name,
                "before": {k: old.get(k) for k in values},
                "after": values,
            },
        )
    if not text(change.get("id")):
        raise ValueError("missing skill ID")
    item, old, _ = _current(db, project, change["id"])
    after = _edit(item, old, change)
    return _delta(
        "review",
        item["id"],
        old,
        after,
        {
            "id": item["id"],
            "source": item["source"],
            "name": item["name"],
            "before": _item_diff(item, old),
            "after": _item_diff(item, after),
            "fingerprint": item["fingerprint"],
        },
    )


def _merge(old: dict, values: dict) -> dict:
    return {k: v for k, v in (old | values).items() if v is not None}


def _operation(db, project, operation):
    row = db.execute(
        "SELECT payload,applied FROM operations WHERE id=? AND project=?",
        (operation, canonical(project)),
    ).fetchone()
    if not row:
        raise ValueError("unknown operation")
    return json.loads(row[0]), row[1]


def _present(operation, payload, applied):
    return {
        "operation": operation,
        "revision": payload["revision"],
        "applied": applied,
        "result": payload.get("result"),
        "undo_of": payload.get("undo_of"),
        "changes": [d["display"] for d in payload["deltas"]],
    }


def inspect_operation(db, project: Path, operation: str) -> dict:
    return _present(operation, *_operation(db, project, operation))


def _reverse(db, project, operation):
    payload, applied = _operation(db, project, operation)
    if not applied:
        raise Conflict("cannot undo a preview")
    deltas = []
    for d in payload["deltas"]:
        display = d["display"].copy()
        if d["kind"] == "review":
            item, current, _ = _current(db, project, d["key"])
            if item["fingerprint"] != display["fingerprint"]:
                raise Conflict("skill changed since operation")
            display.update(
                before=_item_diff(item, current),
                after=_item_diff(item, _merge(current, d["before"])),
            )
        else:
            current = scoped(db, d["key"])
            display.update(before=d["after"], after=d["before"])
        if any(current.get(k) != v for k, v in d["after"].items()):
            raise Conflict("cannot undo a later edit to the same field")
        deltas.append({**d, "before": d["after"], "after": d["before"], "display": display})
    return deltas


def preview(db, project: Path, changes: list, *, undo: str | None = None, expected=None) -> dict:
    if not isinstance(changes, list) or bool(undo) == bool(changes) or len(changes) > 500:
        raise ValueError("supply one batch of 1-500 changes or one undo target")
    operation = uuid.uuid4().hex
    with writing(db, revision(db) if expected is None else expected):
        deltas = _reverse(db, project, undo) if undo else [_build(db, project, c) for c in changes]
        if len({(d["kind"], d["key"]) for d in deltas}) != len(deltas):
            raise ValueError("duplicate target in batch")
        payload = {"revision": revision(db), "deltas": deltas, "undo_of": undo}
        db.execute(
            "DELETE FROM operations WHERE applied IS NULL AND created < datetime('now','-1 day')"
        )
        db.execute(
            "INSERT INTO operations(id,project,payload) VALUES(?,?,?)",
            (operation, canonical(project), encode(payload)),
        )
    return _present(operation, payload, None)


def apply(db, project: Path, operation: str) -> dict:
    # Check current bytes outside the transaction, then revalidate the snapshot under lock.
    payload, applied = _operation(db, project, operation)
    if not applied:
        for delta in payload["deltas"]:
            if delta["kind"] == "review":
                item, _, _ = _current(db, project, delta["key"])
                read_checked(item)
    with db:
        db.execute("BEGIN IMMEDIATE")
        payload, applied = _operation(db, project, operation)
        if applied:
            return _present(operation, payload, applied)
        if revision(db) != payload["revision"]:
            raise Conflict("stale preview, refresh before applying")
        kinds = set()
        for delta in payload["deltas"]:
            kind, key = delta["kind"], delta["key"]
            kinds.add(kind)
            if kind == "config":
                data = _merge(scoped(db, key), delta["after"])
                db.execute(
                    "INSERT INTO settings VALUES(?,?) ON CONFLICT(scope) DO UPDATE SET data=excluded.data",
                    (key, encode(data)),
                )
            else:
                item, old, rowid = _current(db, project, key)
                data = _merge(old, delta["after"])
                db.execute("UPDATE decisions SET data=? WHERE id=?", (encode(data), key))
                index_facets(db, rowid, materialize(item, data))
        db.execute(
            "UPDATE revisions SET settings=settings+?, review=review+?",
            (int("config" in kinds), int("review" in kinds)),
        )
        payload["result"] = revision(db)
        db.execute(
            "UPDATE operations SET payload=?, applied=CURRENT_TIMESTAMP WHERE id=?",
            (encode(payload), operation),
        )
        return inspect_operation(db, project, operation)
