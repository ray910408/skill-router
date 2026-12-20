"""Project-scoped index, persistent classification decisions and atomic publication."""

import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .classify import normalize, suggest
from .sources import Record

SCHEMA = """
CREATE TABLE IF NOT EXISTS revisions (
    id INTEGER PRIMARY KEY CHECK(id=1), catalog INTEGER, review INTEGER, settings INTEGER
);
INSERT OR IGNORE INTO revisions VALUES(1, 0, 0, 0);
CREATE TABLE IF NOT EXISTS records (
    id TEXT UNIQUE NOT NULL, project TEXT NOT NULL, data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS project_records ON records(project);
CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5(name, description, aliases, labels);
CREATE TABLE IF NOT EXISTS decisions(id TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings(scope TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS operations(
    id TEXT PRIMARY KEY, project TEXT NOT NULL, payload TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, applied TEXT
);
"""


ROUTING_SCHEMA = """
CREATE TABLE IF NOT EXISTS plans(
    id TEXT PRIMARY KEY, context TEXT NOT NULL, data TEXT NOT NULL, created INTEGER NOT NULL,
    superseded INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS outcomes(
    skill TEXT, fingerprint TEXT, agent TEXT, category TEXT, good INTEGER, total INTEGER,
    PRIMARY KEY(skill,fingerprint,agent,category)
);
"""


class Conflict(ValueError):
    """A revision or source changed after the caller read it."""


def encode(value) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def digest(value) -> str:
    return hashlib.sha256(encode(value).encode()).hexdigest()


def canonical(path: Path) -> str:
    return os.path.normcase(str(path.resolve()))


@contextmanager
def connect(path: Path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=4)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        if not db.execute("PRAGMA user_version").fetchone()[0]:
            db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA + "\nPRAGMA user_version=1;\nCOMMIT;")
        if db.execute("PRAGMA user_version").fetchone()[0] == 1:
            db.executescript(
                "BEGIN IMMEDIATE;\n" + ROUTING_SCHEMA + "\nPRAGMA user_version=2;\nCOMMIT;"
            )
        yield db
    finally:
        db.close()


def revision(db) -> dict:
    return dict(db.execute("SELECT catalog,review,settings FROM revisions").fetchone())


@contextmanager
def writing(db, expected: dict):
    with db:
        db.execute("BEGIN IMMEDIATE")
        if revision(db) != expected:
            raise Conflict("stale revision, refresh and preview again")
        yield


def entry(record: Record, project: Path) -> dict:
    source = record.source
    if source.project is not None and canonical(source.project) != canonical(project):
        raise ValueError("record belongs to another project")
    path = record.path.resolve()
    if not path.is_relative_to(source.root.resolve()) or path.name != "SKILL.md":
        raise ValueError("invalid source boundary")
    identity = [canonical(project), source.key, canonical(path)]
    return {
        "id": digest(identity)[:24],
        "source": source.key,
        "root": str(source.root.resolve()),
        "path": str(path),
        "agent": source.agent,
        "native": source.native,
        "compatible": list(source.compatible),
        "policy": source.policy,
        "name": record.name,
        "description": record.description,
        "fingerprint": record.fingerprint,
        "enabled": source.enabled and record.enabled,
        "automatic": record.automatic,
        "manual": record.manual,
        "requires": list(record.requires),
        "version": record.version,
    }


def classify(item: dict, previous: dict, *, reevaluate=False, proposed=None) -> dict:
    if proposed is None:
        proposed = suggest(item["name"], item["description"])
    signature = digest([item["fingerprint"], proposed])
    if not reevaluate and previous.get("signature") == signature:
        return previous
    state = {**previous, "signature": signature, "proposal": proposed}
    apply_now = item["policy"] == "auto" or item["policy"] == "smart" and proposed["high"]
    changed_manual = "category" in previous and previous["category"] != proposed["category"]
    # Losing a match (including an unavailable model) must not erase the active label.
    lost_match = not proposed["category"] and previous.get("automatic", {}).get("category")
    if state.get("skipped") == signature:
        state["pending"] = False
    elif apply_now and not changed_manual and not lost_match:
        state["automatic"] = proposed
        state["pending"] = False
    else:
        state["pending"] = True
    return state


def materialize(item: dict, decision: dict) -> dict:
    auto = decision.get("automatic", {})
    tags = set(auto.get("tags", [])) | set(decision.get("add", []))
    tags.difference_update(decision.get("remove", []))
    return {
        **item,
        "category": decision.get("category", auto.get("category", "")),
        "tags": sorted(tags),
        "aliases": auto.get("aliases", []),
        "pending": decision["pending"],
        "proposal": decision["proposal"],
    }


def index_words(db, rowid: int, item: dict):
    db.execute("DELETE FROM words WHERE rowid=?", (rowid,))
    db.execute(
        "INSERT INTO words(rowid,name,description,aliases,labels) VALUES(?,?,?,?,?)",
        (
            rowid,
            normalize(item["name"]),
            normalize(item["description"]),
            " ".join(item["aliases"]),
            " ".join([item["category"], *item["tags"]]),
        ),
    )


def fetch(db, project: Path) -> list[dict]:
    rows = db.execute(
        "SELECT records.data, decisions.data FROM records JOIN decisions USING(id) "
        "WHERE project=? ORDER BY records.id",
        (canonical(project),),
    )
    return [materialize(json.loads(row[0]), json.loads(row[1])) for row in rows]


def prepare(db, project: Path, records: list[Record], *, reevaluate=False, supplement=None) -> dict:
    # Calculate outside the write lock. Even a concurrent settings edit invalidates the result.
    prior = {r[0]: json.loads(r[1]) for r in db.execute("SELECT id,data FROM decisions")}
    items, proposals = {}, {}
    for record in records:
        item = entry(record, project)
        key = item["id"]
        if key in items:
            if items[key] != item:
                raise ValueError("inconsistent duplicate source")
            continue
        items[key] = item
        proposals[key] = suggest(item["name"], item["description"])
    fallback_model = None
    if supplement is not None:
        unknown = {
            key: f"{item['name']}: {item['description']}"[:4096]
            for key, item in items.items()
            if proposals[key]["reason"] == "no_rule"
        }
        extra, status = supplement(unknown)
        if status["fallback"]:
            fallback_model = status["model"]
        else:
            proposals.update({key: extra[key] for key in unknown.keys() & extra.keys()})
    batch = {}
    for key, item in items.items():
        old = prior.get(key, {})
        last = old.get("proposal", {})
        if (
            fallback_model
            and proposals[key]["reason"] == "no_rule"
            and last.get("model") == fallback_model
            and old["signature"] == digest([item["fingerprint"], last])
        ):
            # A failed inference cannot promote a prior suggestion under a new policy.
            state = old
        else:
            state = classify(item, old, reevaluate=reevaluate, proposed=proposals[key])
        batch[key] = (item, state)
    return batch


def publish(db, project: Path, batch: dict, expected: dict, *, rebuild=False) -> dict:
    """Publish one complete project snapshot. Decisions outlive missing files and rebuilds."""
    project_key = canonical(project)
    changed = removed = 0
    with writing(db, expected):
        existing = {
            r["id"]: r
            for r in db.execute(
                "SELECT r.rowid,r.id,r.data,d.data AS decision FROM records r "
                "JOIN decisions d USING(id) WHERE project=?",
                (project_key,),
            )
        }
        for key in existing.keys() - batch.keys():
            db.execute("DELETE FROM words WHERE rowid=?", (existing[key]["rowid"],))
            db.execute("DELETE FROM records WHERE id=?", (key,))
            removed += 1
        for key, (item, state) in batch.items():
            data, decision = encode(item), encode(state)
            old = existing.get(key)
            if old and not rebuild and old["data"] == data and old["decision"] == decision:
                continue
            rowid = db.execute(
                "INSERT INTO records(id,project,data) VALUES(?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET data=excluded.data RETURNING rowid",
                (key, project_key, data),
            ).fetchone()[0]
            db.execute(
                "INSERT INTO decisions VALUES(?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                (key, decision),
            )
            index_words(db, rowid, materialize(item, state))
            changed += 1
        if changed or removed:
            db.execute("UPDATE revisions SET catalog=catalog+1")
        version = revision(db)
    return {"revision": version, "count": len(batch), "changed": changed, "removed": removed}


def read_checked(item: dict) -> str:
    """Never accept a read path from a tool call. Recheck the indexed path and exact bytes."""
    path = Path(item["path"])
    try:
        actual = path.resolve(strict=True)
        if actual != path or not actual.is_relative_to(Path(item["root"])) or not actual.is_file():
            raise Conflict("source path changed, rescan")
        with actual.open("rb") as stream:
            raw = stream.read(2**22 + 1)
        if len(raw) > 2**22 or hashlib.sha256(raw).hexdigest() != item["fingerprint"]:
            raise Conflict("skill changed, rescan")
        return raw.decode("utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise Conflict("skill unavailable, rescan") from exc
