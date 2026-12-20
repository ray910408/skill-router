"""Versioned decisions shared by Hook, CLI and MCP. Never store task text."""

import json
import time
import uuid

from .routing import local
from .settings import effective, effective_many, validate
from .store import Conflict, canonical, connect, digest, encode, revision, writing


def context(router, version, config):
    return digest([canonical(router.project), router.agent, sorted(router.tools), version, config])


def retained(db, router, key):
    config = effective(db, router.project)["values"]
    row = db.execute(
        "SELECT data FROM plans WHERE id=? AND context=? AND superseded=0 AND created>=?",
        (key, context(router, revision(db), config), int(time.time()) - 86400),
    ).fetchone()
    if not row:
        raise Conflict("expired, changed or unknown plan")
    return json.loads(row[0])


def feedback(router, key, fingerprint, success):
    if type(success) is not bool:
        raise ValueError("expected task outcome")
    with connect(router.database) as db, writing(db, revision(db)):
        rows = router._items(db, effective(db, router.project)["values"])
        item = next((r for r in rows if r["id"] == key and r["fingerprint"] == fingerprint), None)
        if not item or item["unavailable"]:
            raise Conflict("skill is not eligible")
        db.execute(
            "INSERT INTO outcomes VALUES (?,?,?,?,?,1) "
            "ON CONFLICT(skill,fingerprint,agent,category) DO UPDATE SET "
            "good=good+excluded.good,total=total+1",
            (key, fingerprint, router.agent, item["category"], int(success)),
        )
        db.execute("UPDATE revisions SET review=review+1")
        return {"id": key, "revision": revision(db)}


def _quality(db, agent, items):
    ratings = {
        (r[0], r[1], r[2]): r[3] / r[4]
        for r in db.execute(
            "SELECT skill,fingerprint,category,good,total FROM outcomes WHERE agent=? AND total>=3",
            (agent,),
        )
    }
    return {
        i["id"]: ratings[(i["id"], i["fingerprint"], i["category"])]
        for i in items
        if (i["id"], i["fingerprint"], i["category"]) in ratings
    }


def route(
    router,
    query="",
    *,
    mode=None,
    privacy=None,
    model=None,
    explicit=None,
    simulate=False,
    plan_id=None,
    previous=None,
    timeout=None,
):
    from .service import lexical

    if plan_id and (previous or query or explicit or mode or model or privacy):
        raise ValueError("resume by plan ID alone, use previous to revise")
    if not plan_id and (not isinstance(query, str) or not query.strip() or len(query) > 8192):
        raise ValueError("supply a task of 1-8192 characters")
    with connect(router.database) as db:
        db.execute("BEGIN")
        if plan_id:
            return {**retained(db, router, plan_id), "reused": True, "requests": 0}
        baseline = effective(db, router.project)["values"]
        config = baseline.copy()
        for key, value in [
            ("mode", router.external_mode or mode),
            ("privacy", router.external_privacy or privacy),
            ("model", model),
            ("timeout", timeout),
        ]:
            if value is not None:
                validate(key, value)
                config[key] = value
        before = revision(db)
        old = retained(db, router, previous) if previous else None
        items = router._items(db, config, manual=bool(explicit))
        scores = lexical(db, router.project, query, items)
        names = {i["name"] for i in items}
        overrides = effective_many(db, router.project, names)
        quality = _quality(db, router.agent, items)
    match = local(
        query,
        items,
        config,
        overrides,
        scores,
        quality,
        router.agent,
        router.database.with_suffix(".vectors.sqlite"),
        explicit=explicit,
    )
    pool = match.pop("_pool")
    uncertain = match.pop("_uncertain")
    semantic = match["semantic"]
    result = {
        **match,
        "mode": config["mode"],
        "actual_mode": "local",
        "model": config["model"],
        "privacy": config["privacy"],
        "requests": 0,
        "revision": before,
        "reused": False,
        "fallback": semantic["fallback"],
        "simulate": simulate,
        "plan_id": None,
    }
    if config["mode"] != "local" and not explicit and not match["abstained"] and pool:
        if simulate or not router.allow_external:
            result["fallback"] = "simulation" if simulate else "external_not_authorized"
        elif config["mode"] == "jev" or uncertain:
            from .external import review

            review(router, query, config, items, result, pool)
    if old:
        # An unrelated addition need not repeat a previous repair request.
        rejected = {i["id"] for i in result["excluded"] if i["reasons"] != ["repair_not_requested"]}
        kept = [s for s in old["steps"] if s["id"] not in rejected]
        result["steps"] = list({s["id"]: s for s in [*kept, *result["steps"]]}.values())
        result["removed"] = [s["id"] for s in old["steps"] if s["id"] in rejected]
    result["kind"] = (
        "none" if not result["steps"] else "direct" if len(result["steps"]) == 1 else "staged"
    )
    with connect(router.database) as db, writing(db, before):
        if not simulate:
            key = uuid.uuid4().hex
            result["plan_id"] = key
            compact = {k: v for k, v in result.items() if k not in ("excluded", "candidates")}
            now = int(time.time())
            if previous:
                retained(db, router, previous)
                db.execute("UPDATE plans SET superseded=1 WHERE id=?", (previous,))
            db.execute("DELETE FROM plans WHERE created<?", (now - 86400,))
            db.execute(
                "INSERT INTO plans(id,context,data,created) VALUES(?,?,?,?)",
                (key, context(router, before, baseline), encode(compact), now),
            )
    return result
