"""Validation and precedence shared by CLI, Dashboard and MCP."""

import json
import math
from pathlib import Path

from .store import canonical, encode

DEFAULTS = {
    "strategy": "native",
    "order": [],
    "mode": "local",
    "privacy": "redacted",
    "model": "minilm",
    "classification": "semantic",
    "model_dir": "",
    "timeout": 5.0,
    "ollama_model": "",
    "ollama_port": 11434,
    "policies": {},
    "pin": "",
    "calibration": {},
    "idle_minutes": {},
    "aliases": {},
    "examples": {},
    "sources": [],
}
# Example requests per skill. Each one adds a vector to every Recall.
EXAMPLE_LIMIT = 10
ENUMS = {
    "strategy": {"native", "quality", "order"},
    "mode": {"local", "hybrid", "jev"},
    "privacy": {"redacted", "full"},
    "model": {"minilm", "e5", "onnx", "ollama", "off"},
    "classification": {"semantic", "manual"},
}
POLICIES = ("smart", "manual", "auto")
AGENT_NAMES = ("codex", "claude", "cursor")


def text(value) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= 256
        and value.strip() == value
        and value.isprintable()
    )


def strings(value) -> bool:
    return (
        isinstance(value, list)
        and len(value) <= 256
        and all(text(v) for v in value)
        and len(value) == len(set(value))
    )


def _source_ok(source: dict) -> bool:
    return (
        isinstance(source, dict)
        and not set(source) - {"key", "root", "compatible", "enabled"}
        and text(source.get("key"))
        and source["key"].startswith("custom:")
        and text(source.get("root"))
        and Path(source["root"]).is_absolute()
        and not source["root"].startswith(("\\\\", "//"))
        and strings(source.get("compatible", []))
        and all(agent in AGENT_NAMES for agent in source.get("compatible", []))
        and isinstance(source.get("enabled", True), bool)
    )


def validate(key: str, value, name=""):
    if key not in DEFAULTS or (name and key not in {"strategy", "order", "pin"}):
        raise ValueError("unknown or out-of-scope setting")
    if value is None:
        return
    if key in ENUMS:
        valid = isinstance(value, str) and value in ENUMS[key]
    elif key == "order":
        valid = strings(value)
    elif key == "policies":
        valid = isinstance(value, dict) and all(text(k) and v in POLICIES for k, v in value.items())
    elif key == "aliases":
        valid = isinstance(value, dict) and all(text(k) and strings(v) for k, v in value.items())
    elif key == "examples":
        valid = isinstance(value, dict) and all(
            text(k) and strings(v) and len(v) <= EXAMPLE_LIMIT for k, v in value.items()
        )
    elif key == "sources":
        valid = (
            isinstance(value, list)
            and all(_source_ok(v) for v in value)
            and len({s["key"] for s in value}) == len(value)
        )
    elif key == "calibration":
        valid = isinstance(value, dict) and all(
            k in ENUMS["model"] | {"lexical", "shortlist"}
            and isinstance(v, dict)
            and all(
                text(name) and type(x) in (int, float) and math.isfinite(x) and abs(x) <= 1000
                for name, x in v.items()
            )
            for k, v in value.items()
        )
    elif key == "idle_minutes":
        valid = isinstance(value, dict) and all(
            k in AGENT_NAMES and type(v) is int and 1 <= v <= 1440 for k, v in value.items()
        )
    elif key == "timeout":
        valid = type(value) in (float, int) and math.isfinite(value) and 0.05 <= value <= 60
    elif key == "ollama_port":
        valid = type(value) is int and 1 <= value <= 65535
    elif key == "pin":
        valid = bool(name) and text(value)
    elif key == "model_dir":
        valid = text(value) and Path(value).is_absolute() and not value.startswith(("\\\\", "//"))
    else:
        valid = text(value)
    if not valid:
        raise ValueError(f"invalid value for {key}")


def scope(project: Path | None, name="") -> str:
    if not isinstance(name, str) or (name and not text(name)):
        raise ValueError("invalid skill name")
    return encode([canonical(project) if project else "", name])


def scoped(db, key: str) -> dict:
    row = db.execute("SELECT data FROM settings WHERE scope=?", (key,)).fetchone()
    return json.loads(row[0]) if row else {}


def _resolve(rows, project: str, name: str) -> dict:
    values = DEFAULTS.copy()
    origins = dict.fromkeys(values, "default")
    for path, label in [("", "global"), (project, "project")]:
        for skill in ["", name] if name else [""]:
            overrides = rows.get((path, skill), {})
            values.update(overrides)
            origins.update(dict.fromkeys(overrides, label + (":skill" if skill else "")))
    for key, allowed in ENUMS.items():
        # A value saved by an older version, such as the removed minimal privacy.
        if not isinstance(values[key], str) or values[key] not in allowed:
            values[key], origins[key] = DEFAULTS[key], "default"
    return {"values": values, "origins": origins}


def effective_many(db, project: Path, names) -> dict:
    project_key = canonical(project)
    rows = {
        tuple(json.loads(k)): json.loads(v)
        for k, v in db.execute(
            "SELECT scope,data FROM settings WHERE json_extract(scope,'$[0]') IN ('',?)",
            (project_key,),
        )
    }
    return {name: _resolve(rows, project_key, name) for name in names}


def effective(db, project: Path, name="") -> dict:
    return effective_many(db, project, [name])[name]
