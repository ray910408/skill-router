"""Shared operations. No connection, model or external client is opened on import."""

import json
import math
import re
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from . import changes
from .classify import normalize
from .settings import AGENT_NAMES, ENUMS, effective, text
from .sources import Source, check_policy, discover, from_codex, scan_source
from .store import (
    Conflict,
    canonical,
    connect,
    fetch,
    prepare,
    publish,
    read_checked,
    revision,
    segment,
)

_MODEL_FALLBACKS = {
    "cache_error",
    "dependency_missing",
    "inference_error",
    "invalid_config",
    "invalid_input",
    "invalid_model_spec",
    "invalid_output",
    "io_error",
    "model_mismatch",
    "model_missing",
    "ollama_error",
    "ollama_model_changed",
    "ollama_model_missing",
    "ollama_unavailable",
    "ollama_unverified",
    "timeout",
    "worker_error",
}


def eligibility(item: dict, agent: str, tools, manual=False) -> list[str]:
    reasons = []
    if not item["enabled"]:
        reasons.append("disabled")
    if item["agent"] != agent and agent not in item["compatible"]:
        reasons.append("incompatible")
    if not item["manual" if manual else "automatic"]:
        reasons.append("not_manual" if manual else "not_automatic")
    if not set(item["requires"]).issubset(tools):
        reasons.append("missing_tools")
    return reasons


def lexical(db, project, query: str, items: list[dict], *, catalog=False) -> dict[str, float]:
    """Rank author metadata with BM25. Only catalog search includes management labels."""
    q = normalize(query)
    tokens = list(dict.fromkeys(re.findall(r"[^\W_]+", segment(query))))[:64]
    score = {}
    if tokens:
        terms = " OR ".join(f'"{token}"' for token in tokens)
        params = (terms, canonical(project))
        # Keep MATCH as the outer scan. Starting from project_records instead runs
        # the full-text query once for every row in the project.
        rows = db.execute(
            "SELECT r.id,bm25(words) FROM words CROSS JOIN records r ON r.rowid=words.rowid "
            "WHERE words MATCH ? AND r.project=?",
            params,
        )
        score = {key: -cost for key, cost in rows}
        if catalog:
            for (key,) in db.execute(
                "SELECT r.id FROM facets CROSS JOIN records r ON r.rowid=facets.rowid "
                "WHERE facets MATCH ? AND r.project=?",
                params,
            ):
                score.setdefault(key, 0.0)
    for item in items:
        name = normalize(item["name"])
        key = item["id"]
        if q in (name, key) or q in item["aliases"]:
            score[key] = math.inf
        elif key not in score:
            # Preserve partial names, short CJK fragments and user aliases without
            # adding an arbitrary boost to the full-text score.
            fields = [name, item["description"], *item["aliases"]]
            if catalog:
                fields.extend([item["category"], *item["tags"]])
            if q in normalize(" ".join(fields)):
                score[key] = 0.0
    return score


def _custom(config: dict, project: Path) -> list[Source]:
    return [
        Source(
            key=s["key"],
            root=Path(s["root"]),
            project=project,
            native=False,
            compatible=tuple(s.get("compatible", [])),
            enabled=s.get("enabled", True),
        )
        for s in config["sources"]
    ]


class Router:
    def __init__(
        self,
        database: Path,
        project: Path,
        agent: str = "codex",
        tools=(),
        *,
        allow_external=False,
        external_mode=None,
        external_privacy=None,
    ):
        if agent not in AGENT_NAMES:
            raise ValueError("unknown agent")
        self.database = database.resolve()
        self.project = project.resolve()
        self.agent = agent
        self.tools = frozenset(tools)
        self.allow_external = allow_external is True
        self.external_mode = external_mode
        self.external_privacy = external_privacy

    def projects(self) -> list[str]:
        with connect(self.database) as db:
            paths = {r[0] for r in db.execute("SELECT DISTINCT project FROM records")}
        return sorted(paths | {canonical(self.project)})

    def for_context(self, project: str, agent: str):
        if project not in self.projects() and project != str(self.project):
            raise ValueError("unknown project")
        # Dashboard contexts may simulate but cannot inherit external authorization.
        return Router(
            self.database, Path(project), agent, self.tools if agent == self.agent else ()
        )

    def config(self, name="") -> dict:
        with connect(self.database) as db:
            db.execute("BEGIN")
            return {**effective(db, self.project, name), "revision": revision(db)}

    def model_check(self) -> dict:
        """Exercise the saved project's local embedding pipeline using synthetic text."""
        config = self.config()
        values = config["values"]
        model = values["model"]
        result = {
            "status": "unavailable",
            "model": model if isinstance(model, str) and model in ENUMS["model"] else "unknown",
            "backend": None,
            "dimension": None,
            "fallback": None,
            "revision": config["revision"],
        }
        if result["model"] == "unknown":
            return {**result, "fallback": "invalid_config"}
        if model == "off":
            return {**result, "status": "disabled"}

        from .embeddings import semantic_search

        options = {
            key: values[key]
            for key in ("model", "model_dir", "timeout", "ollama_model", "ollama_port")
        }
        try:
            with TemporaryDirectory(prefix="skill-router-model-check-") as directory:
                ranking, details = semantic_search(
                    "Find a blue notebook.",
                    {"sample": "A notebook with a blue cover."},
                    options,
                    Path(directory) / "vectors.sqlite3",
                )
        except OSError:
            return {**result, "fallback": "cache_error"}

        reason = details.get("fallback")
        if reason is not None:
            if not isinstance(reason, str) or reason not in _MODEL_FALLBACKS:
                reason = "inference_error"
            return {**result, "fallback": reason}
        backend = "ollama-local" if model == "ollama" else "onnxruntime-cpu"
        dimension = details.get("dimension")
        match ranking:
            case [("sample", score)] if (
                type(score) in (int, float)
                and -1 <= score <= 1
                and details.get("model") == model
                and details.get("backend") == backend
                and type(dimension) is int
                and 1 <= dimension <= 16384
            ):
                return {**result, "status": "ready", "backend": backend, "dimension": dimension}
        return {**result, "fallback": "invalid_output"}

    def preview(self, changeset: list, *, undo=None, expected=None) -> dict:
        with connect(self.database) as db:
            return changes.preview(db, self.project, changeset, undo=undo, expected=expected)

    def apply(self, operation: str) -> dict:
        with connect(self.database) as db:
            return changes.apply(db, self.project, operation)

    def inspect(self, operation: str) -> dict:
        with connect(self.database) as db:
            return changes.inspect_operation(db, self.project, operation)

    def scan(
        self, *, native_codex=False, only_custom=False, rebuild=False, reevaluate=False
    ) -> dict:
        if native_codex and only_custom:
            raise ValueError("cannot combine native Codex and only custom")
        if not self.project.is_dir():
            raise ValueError("project must be a directory")
        cfg = self.config()
        values = cfg["values"]
        sources = [] if only_custom else discover(self.project)
        sources.extend(_custom(values, self.project))
        records, diagnostics = [], []
        if native_codex:
            from .probes.codex import list_skills

            records, diagnostics = from_codex(list_skills(self.project), self.project)
            sources = [s for s in sources if s.agent != "codex"]
            # The inventory decides which shared entries are usable by Codex.
            sources = [
                replace(s, compatible=("cursor",)) if s.agent == "agents" else s for s in sources
            ]
        for source in sources:
            found, errors = scan_source(source)
            records.extend(found)
            diagnostics.extend(errors)
        policies = values["policies"]
        records = [
            replace(r, source=replace(r.source, policy=policies.get(r.source.key, r.source.policy)))
            for r in records
        ]
        classification = {}

        def supplement(unknown):
            from .topic_review import propose

            options = {key: values[key] for key in ("model", "model_dir", "timeout")}
            proposals, status = propose(
                unknown, options, self.database.with_suffix(".vectors.sqlite")
            )
            classification.update(status)
            return proposals, status

        with connect(self.database) as db:
            batch = prepare(
                db,
                self.project,
                records,
                reevaluate=reevaluate,
                supplement=supplement if values["classification"] == "semantic" else None,
            )
            for item, _ in batch.values():
                item["inventory"] = bool(native_codex and item["agent"] == "codex")
                if classification.get("evaluated") or classification.get("fallback"):
                    read_checked(item)
            summary = publish(db, self.project, batch, cfg["revision"], rebuild=rebuild)
        if classification:
            summary["classification"] = classification
        return {
            **summary,
            "diagnostics": diagnostics,
            "native_codex": native_codex,
            "sources": sorted({r.source.key for r in records}),
        }

    def _items(self, db, config: dict, *, manual=False) -> list[dict]:
        custom = {s.key: s for s in _custom(config, self.project) if s.enabled}
        # Resolve each active root once per request. A link may move between requests.
        roots = {}
        items = fetch(db, self.project)
        for item in items:
            if item["agent"] == "custom":
                src = custom.get(item["source"])
                if src and src.key not in roots:
                    roots[src.key] = str(src.root.resolve())
                if not src or roots[src.key] != item["root"]:
                    item["enabled"] = False
                else:
                    item["compatible"] = sorted(set(item["compatible"]) & set(src.compatible))
            item["aliases"] = sorted(
                set(item["aliases"])
                | {normalize(v) for v in config["aliases"].get(item["name"], [])}
            )
            item["unavailable"] = eligibility(item, self.agent, self.tools, manual)
        return items

    def search(
        self, query="", *, source="", category="", tag="", limit=50, offset=0, pending=False
    ) -> dict:
        if not isinstance(query, str) or len(query) > 4096 or not 1 <= limit <= 500 or offset < 0:
            raise ValueError("invalid search parameters")
        with connect(self.database) as db:
            db.execute("BEGIN")
            items = self._items(db, effective(db, self.project)["values"])
            options = {
                "sources": sorted({i["source"] for i in items}),
                "categories": sorted({i["category"] for i in items if i["category"]}),
                "tags": sorted({t for i in items for t in i["tags"]}),
            }
            items = [
                i
                for i in items
                if (not pending or i["pending"])
                and (not source or i["source"] == source)
                and (
                    not category
                    or i["category"] == category
                    or i["category"].startswith(category + "/")
                )
                and (not tag or tag in i["tags"])
            ]
            scores = {}
            if query.strip():
                scores = lexical(db, self.project, query, items, catalog=True)
                items = [i for i in items if i["id"] in scores]
            items.sort(
                key=lambda i: (
                    -scores.get(i["id"], 0),
                    bool(i["unavailable"]),
                    i["name"],
                    i["source"],
                    i["id"],
                )
            )
            return {
                "items": items[offset : offset + limit],
                "total": len(items),
                "revision": revision(db),
                **options,
            }

    def recall(self, query="", **options) -> dict:
        from .decisions import recall

        return recall(self, query, **options)

    def plan(self, steps=None, **options) -> dict:
        from .decisions import plan

        return plan(self, steps, **options)

    def feedback(self, id: str, fingerprint: str, success: bool) -> dict:
        from .decisions import feedback

        return feedback(self, id, fingerprint, success)

    def read_skill(self, id: str, fingerprint: str, *, manual=False, plan_id=None) -> dict:
        if not text(id) or not text(fingerprint):
            raise ValueError("id and fingerprint required")
        with connect(self.database) as db:
            db.execute("BEGIN")
            before = revision(db)
            if plan_id:
                from .decisions import retained

                plan = retained(db, self, plan_id)
                if not any(
                    s["id"] == id and s["fingerprint"] == fingerprint for s in plan["steps"]
                ):
                    raise Conflict("skill not in this plan")
            items = self._items(db, effective(db, self.project)["values"], manual=manual)
            item = next((i for i in items if i["id"] == id), None)
        if not item or fingerprint != item["fingerprint"] or item["unavailable"]:
            raise Conflict("unknown, unavailable or changed skill")
        source = Source(
            item["source"],
            Path(item["root"]),
            item["agent"],
            self.project,
            compatible=tuple(item["compatible"]),
        )
        try:
            fresh = check_policy(source, Path(item["path"]))
        except ValueError as exc:
            raise Conflict("cannot verify current policy, rescan") from exc
        if (
            not fresh.enabled
            or not (fresh.manual if manual else fresh.automatic)
            or not set(fresh.requires) <= self.tools
        ):
            raise Conflict("skill policy changed")
        if item.get("inventory"):
            from .probes.codex import list_skills

            available, _ = from_codex(list_skills(self.project), self.project)
            if not any(
                r.path == fresh.path
                and r.source.key == source.key
                and r.enabled
                and (r.manual if manual else r.automatic)
                and set(r.requires) <= self.tools
                for r in available
            ):
                raise Conflict("native skill unavailable")
        body = read_checked(item)
        with connect(self.database) as db:
            if revision(db) != before:
                raise Conflict("catalog changed during read")
            if plan_id:
                retained(db, self, plan_id)
        return {
            "id": id,
            "name": item["name"],
            "source": item["source"],
            "fingerprint": fingerprint,
            "content": body,
            "path": item["path"],
            "revision": before,
        }

    def benchmark(self) -> dict:
        report = self.database.with_suffix(".benchmark.json")
        return json.loads(report.read_text(encoding="utf-8")) if report.is_file() else {}
