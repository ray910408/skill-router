"""Recall and host-written Plans shared by Hook, CLI and MCP. Never store task text."""

import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from .recall import LIMIT, ROLES, SHORTLIST, combine, rank, shortlist, views
from .settings import effective, effective_many, validate
from .store import Conflict, canonical, connect, digest, encode, excerpts, revision, writing

_PLAN_STEPS = 12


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
            (key, fingerprint, router.agent, "", int(success)),
        )
        db.execute("UPDATE revisions SET review=review+1")
        return {"id": key, "revision": revision(db)}


def _quality(db, agent, items):
    ratings = {
        (r[0], r[1]): r[2] / r[3]
        for r in db.execute(
            # Older databases grouped outcomes by category. Keep the evidence on relabel.
            "SELECT skill,fingerprint,SUM(good),SUM(total) FROM outcomes WHERE agent=? "
            "GROUP BY skill,fingerprint HAVING SUM(total)>=3",
            (agent,),
        )
    }
    return {
        i["id"]: ratings[(i["id"], i["fingerprint"])]
        for i in items
        if (i["id"], i["fingerprint"]) in ratings
    }


def recall(
    router,
    query,
    *,
    role="assist",
    mode=None,
    privacy=None,
    model=None,
    explicit=None,
    timeout=None,
    limit=LIMIT,
    calibration=None,
):
    """Rank eligible Versions for a task. Nothing is selected, ordered or stored."""
    from .embeddings import semantic_search
    from .service import lexical

    if not isinstance(query, str) or not query.strip() or len(query) > 8192:
        raise ValueError("supply a task of 1-8192 characters")
    if role not in ROLES or type(limit) is not int or not 1 <= limit <= LIMIT:
        raise ValueError("invalid role or limit")
    with connect(router.database) as db:
        db.execute("BEGIN")
        config = effective(db, router.project)["values"].copy()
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
        items = router._items(db, config, manual=bool(explicit))
        eligible = [i for i in items if not i["unavailable"]]
        documents = views(eligible, config["examples"], excerpts(db, router.project))
        cache = router.database.with_suffix(".vectors.sqlite")
        # Vector search runs beside the lexical query and the settings reads.
        with ThreadPoolExecutor(1) as pool:
            vectors = pool.submit(semantic_search, query, documents, config, cache)
            scores = lexical(db, router.project, query, items)
            overrides = effective_many(db, router.project, {i["name"] for i in items})
            use_quality = any(o["values"]["strategy"] == "quality" for o in overrides.values())
            quality = _quality(db, router.agent, items) if use_quality else {}
            ranking, status = vectors.result()
    ranking = combine(ranking)
    calibration = calibration or config.get("calibration") or None
    result = rank(
        items,
        scores,
        [] if explicit else ranking,
        overrides,
        quality,
        router.agent,
        config["model"],
        explicit=explicit,
        calibration=calibration,
        limit=limit,
        examples={key.partition(":")[0] for key in documents if ":e" in key},
    )
    result.update(
        role=role,
        mode=config["mode"],
        actual_mode="local",
        model=config["model"],
        privacy=config["privacy"],
        requests=0,
        revision=before,
        fallback=status["fallback"],
        semantic=status,
    )
    top = result["items"][0]["confidence"] if result["items"] else 0.0
    # External rerank is optional and authorized per request. It only reorders the Recall.
    uncertain = role == "replace" and top < SHORTLIST["assist"][0]
    if (
        not explicit
        and result["items"]
        and (config["mode"] == "jev" or config["mode"] == "hybrid" and uncertain)
    ):
        if not router.allow_external:
            result["fallback"] = "external_not_authorized"
        else:
            from .external import rerank

            rerank(router, query, config, items, result)
    result["shortlist"] = shortlist(result["items"], role, calibration)
    return result


def _resolve(items, wanted):
    by_id = {i["id"]: i for i in items}
    steps = []
    for ref in wanted:
        item = by_id.get(ref["id"])
        if not item or item["fingerprint"] != ref["fingerprint"] or item["unavailable"]:
            raise Conflict("unknown, unavailable or changed skill")
        steps.append(
            {k: item[k] for k in ("id", "name", "source", "fingerprint")}
            | {"effect": item.get("effect")}
        )
    return steps


def plan(router, steps=None, *, previous=None, remove=(), add=(), cancel=False):
    """Register the host model's ordered Plan, or revise one by Step id.

    previous alone returns the stored Plan, for example after the host compacts context.
    """
    steps, remove, add = list(steps or []), list(remove), list(add)
    if previous is None and (remove or add or cancel or not steps):
        raise ValueError("supply steps for a new plan")
    if previous is not None and (steps or cancel and (remove or add)):
        raise ValueError("revise a plan with remove, add or cancel")
    with connect(router.database) as db:
        db.execute("BEGIN")
        before = revision(db)
        old = retained(db, router, previous) if previous else None
        if old and not (remove or add or cancel):
            return {"plan_id": previous, **old, "revision": before, "reused": True}
        items = router._items(db, effective(db, router.project)["values"])
    removed = []
    if old:
        ids = [s["id"] for s in old["steps"]]
        if set(remove) - set(ids):
            raise ValueError("step not in plan")
        removed = ids if cancel else [key for key in ids if key in remove]
        steps = [
            {"id": s["id"], "fingerprint": s["fingerprint"]}
            for s in old["steps"]
            if s["id"] not in removed
        ] + add
    resolved = []
    if not cancel:
        keys = [s["id"] for s in steps]
        if not 1 <= len(steps) <= _PLAN_STEPS or len(set(keys)) != len(keys):
            raise ValueError(f"a plan has 1-{_PLAN_STEPS} distinct steps")
        resolved = _resolve(items, steps)
    key = None
    with connect(router.database) as db, writing(db, before):
        now = int(time.time())
        if previous:
            retained(db, router, previous)
            db.execute("UPDATE plans SET superseded=1 WHERE id=?", (previous,))
        db.execute("DELETE FROM plans WHERE created<?", (now - 86400,))
        if resolved:
            key = uuid.uuid4().hex
            config = effective(db, router.project)["values"]
            db.execute(
                "INSERT INTO plans(id,context,data,created) VALUES(?,?,?,?)",
                (key, context(router, before, config), encode({"steps": resolved}), now),
            )
    return {"plan_id": key, "steps": resolved, "removed": removed, "revision": before}
