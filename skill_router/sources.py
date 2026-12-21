"""Read skill catalogs without importing skill code or walking plugin caches."""

import hashlib
import json
import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True, slots=True)
class Source:
    key: str
    root: Path
    agent: str = "custom"
    project: Path | None = None
    policy: str = "smart"
    enabled: bool = True
    compatible: tuple[str, ...] = ()
    native: bool = True
    settings_home: Path | None = None


# The start of the body adds evidence beyond the description. Never shown or sent.
EXCERPT_CHARS = 1000


@dataclass(frozen=True, slots=True)
class Record:
    source: Source
    path: Path
    name: str
    description: str
    fingerprint: str
    enabled: bool
    automatic: bool
    manual: bool
    requires: tuple[str, ...]
    version: str
    effect: str | None = None
    tools: tuple[str, ...] = ()
    excerpt: str = ""


def _link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _config(agent: str, home: Path | None) -> Path:
    env = {"codex": "CODEX_HOME", "claude": "CLAUDE_CONFIG_DIR"}.get(agent)
    if home is None and env and os.getenv(env):
        return Path(os.environ[env]).expanduser().absolute()
    return (home or Path.home()).resolve() / f".{agent}"


def discover(project: Path, home: Path | None = None) -> list[Source]:
    """Existing roots only. Even personal catalog snapshots are project-specific."""
    project = project.resolve()
    if home is not None:
        home = home.resolve()
    result = []
    for directory, suffix in ((home, ""), (project, "-project")):
        for agent in ("codex", "claude", "cursor", "agents"):
            config = _config(agent, directory)
            root = config / "skills"
            if _link(config) or _link(root) or not root.is_dir():
                continue
            compatible = ("codex", "cursor") if agent == "agents" else ()
            result.append(
                Source(
                    agent + suffix, root, agent, project, compatible=compatible, settings_home=home
                )
            )
            system = root / ".system"
            if agent == "codex" and not suffix and not _link(system) and system.is_dir():
                result.append(Source("codex-system", system, agent, project, settings_home=home))
    return result


class _MetadataLoader(yaml.BaseLoader):
    """Parse plain scalar strings. Reject aliases and duplicate permission fields."""

    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise ValueError("YAML aliases are not supported")
        return super().compose_node(parent, index)

    def construct_mapping(self, node, deep=False):
        result = super().construct_mapping(node, deep)
        if len(result) != len(node.value):
            raise ValueError("duplicate metadata key")
        return result


def _mapping(value) -> dict:
    if not isinstance(value, dict):
        raise ValueError("expected mapping")
    return value


def _yaml(text: str) -> dict:
    # BaseLoader does not instantiate Python objects or infer booleans/dates.
    if len(text) > 128 * 1024:
        raise ValueError("metadata too large")
    return _mapping(yaml.load(text, Loader=_MetadataLoader))


def _read(path: Path, root: Path) -> bytes:
    if _link(path) or not path.is_file() or not path.resolve(strict=True).is_relative_to(root):
        raise ValueError("not a regular file inside the approved directory")
    limit = 4 * 1024 * 1024
    with path.open("rb") as handle:
        raw = handle.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("oversized file")
    return raw


def _flag(value) -> bool:
    match str(value).strip().lower():
        case "true" | "yes" | "on" | "1":
            return True
        case "false" | "no" | "off" | "0":
            return False
    raise ValueError("invalid flag")


def _text(value) -> str:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError("expected text")
    return value.strip()


def _tools(dependencies) -> list[str]:
    if dependencies is None:
        return []
    tools = _mapping(dependencies).get("tools", [])
    if not isinstance(tools, list):
        raise ValueError("invalid tool dependencies")
    return [_text(_mapping(tool).get("value")) for tool in tools]


def _settings(source: Source) -> dict:
    """Apply only restrictions from local settings. Never expose the config contents."""
    if source.agent not in {"codex", "claude", "agents"}:
        return {}
    agent = "claude" if source.agent == "claude" else "codex"
    config = source.root.parent
    if source.root.name == ".system":
        config = config.parent
    if config.name == ".agents":
        config = config.parent / ".codex"
    folders = [config] if config.name == f".{agent}" else []
    if source.project is not None:
        folders.extend((_config(agent, source.settings_home), _config(agent, source.project)))
    settings = {}
    names = ("settings.json", "settings.local.json") if agent == "claude" else ("config.toml",)
    for folder in dict.fromkeys(folders):
        for name in names:
            path = folder / name
            if _link(folder) or _link(path):
                raise ValueError("linked host settings")
            if not path.exists():
                continue
            data = _read(path, folder.resolve()).decode("utf-8-sig")
            if agent == "claude":
                overrides = _mapping(json.loads(data)).get("skillOverrides", {})
                for key, mode in _mapping(overrides).items():
                    if mode == "off" or key not in settings:
                        settings[key] = mode
                    elif mode == "user-invocable-only" and settings[key] != "off":
                        settings[key] = mode
            else:
                skills = _mapping(tomllib.loads(data).get("skills", {}))
                if source.key == "codex-system" and not _flag(
                    _mapping(skills.get("bundled", {})).get("enabled", True)
                ):
                    settings["*"] = "off"
                for entry in skills.get("config", []):
                    if not _flag(_mapping(entry).get("enabled", True)):
                        target = Path(_text(entry.get("path")))
                        if target.parts and target.parts[0] == "~" and source.settings_home:
                            target = source.settings_home.joinpath(*target.parts[1:])
                        else:
                            target = target.expanduser()
                        if not target.is_absolute():
                            target = folder / target
                        target = Path(os.path.abspath(target))
                        settings[target] = "off"
    return settings


def _record(source: Source, path: Path, settings: dict, row: dict | None = None) -> Record:
    raw = _read(path, source.root.resolve(strict=True))
    body = raw.decode("utf-8-sig").replace("\r\n", "\n")
    if opening := re.match(r"---[ \t]*\n", body):
        delimiter = re.search(r"(?m)^---[ \t]*$", body[opening.end() :])
        if not delimiter:
            raise ValueError("missing closing delimiter")
        data = _yaml(body[opening.end() : opening.end() + delimiter.start()])
        body = body[opening.end() + delimiter.end() :]
    elif source.agent == "claude":
        data = {}
    else:
        raise ValueError("missing frontmatter")

    row = row or {}
    name = row.get("name", data.get("name"))
    description = row.get("description", data.get("description"))
    if source.agent == "claude":
        name = name or path.parent.name
        description = description or body.strip().partition("\n")[0]
        if "when_to_use" in data:
            description = _text(description) + " " + _text(data["when_to_use"])
    name = _text(name)
    if any(c in name for c in "\r\n/\\"):
        raise ValueError("invalid name")
    metadata = _mapping(data.get("metadata", {}))
    version = data.get("version", metadata.get("version", ""))
    if not isinstance(version, str):
        raise ValueError("invalid version")

    sidecar = path.parent / "agents" / "openai.yaml"
    extra = {}
    if _link(sidecar.parent) or _link(sidecar):
        raise ValueError("linked metadata")
    if sidecar.exists():
        extra = _yaml(_read(sidecar, path.parent.resolve()).decode("utf-8-sig"))
    tools = data.get("requires", [])
    if isinstance(tools, str):
        tools = re.split(r"[ ,]+", tools.strip())
    if not isinstance(tools, list):
        raise ValueError("invalid requirements")
    requires = [_text(tool) for tool in tools]
    for item in (data, extra, row):
        requires.extend(_tools(item.get("dependencies")))

    automatic = not _flag(data.get("disable-model-invocation", False))
    manual = _flag(data.get("user-invocable", True))
    for item in (data, extra, row):
        if item.get("policy") is not None:
            policy = _mapping(item["policy"])
            for key in ("allow_implicit_invocation", "allowImplicitInvocation"):
                if not _flag(policy.get(key, True)):
                    automatic = False
    if source.agent == "custom" and not source.compatible:
        automatic = False
    # Only an exact author declaration is final. Anything else leaves the Effect to review.
    effect = data.get("effect", metadata.get("effect"))
    if effect not in ("read-only", "modifying"):
        effect = None
    allowed = data.get("allowed-tools", [])
    if isinstance(allowed, str):
        # Claude accepts commas or spaces; a pattern such as Bash(git add:*) stays whole.
        allowed = re.findall(r"[^\s,(]+(?:\([^)]*\))?", allowed)
    if not isinstance(allowed, list) or not all(isinstance(tool, str) for tool in allowed):
        allowed = []
    enabled = source.enabled and _flag(data.get("enabled", True)) and row.get("enabled", True)
    for key in ("*", path, path.parent, name, path.parent.name):
        mode = settings.get(key, "on")
        if mode == "user-invocable-only":
            automatic = False
        elif mode not in ("on", "name-only"):
            enabled = False
    return Record(
        source,
        path,
        name,
        _text(description),
        hashlib.sha256(raw).hexdigest(),
        enabled,
        enabled and automatic,
        enabled and manual,
        tuple(dict.fromkeys(requires)),
        version,
        effect,
        tuple(tool.strip() for tool in allowed if tool.strip()),
        " ".join(body.split())[:EXCERPT_CHARS],
    )


# Parse failures never include YAML content, host settings, or absolute paths in diagnostics.
_ERRORS = (OSError, ValueError, RuntimeError, TypeError, yaml.YAMLError)


def check_policy(source: Source, path: Path) -> Record:
    """Refresh the file and local restrictions. Also enforce host list limits at the caller."""
    try:
        root = source.root.absolute()
        if (
            path.name != "SKILL.md"
            or ".." in path.parts
            or not path.is_relative_to(root)
            or _link(root)
            or path.resolve(strict=True) != path
        ):
            raise ValueError("invalid skill path")
        return _record(source, path, _settings(source))
    except _ERRORS:
        raise ValueError("cannot validate skill policy") from None


def scan_source(source: Source) -> tuple[list[Record], list[str]]:
    """Scan one approved source. Nested files in skill resources are never registered."""
    records, errors = [], []
    root = source.root.absolute()
    try:
        if _link(root) or not root.is_dir():
            raise ValueError("invalid root")
        settings = _settings(source)
    except _ERRORS as exc:
        return [], [f"{source.key}: invalid root or host settings ({type(exc).__name__})"]

    def on_error(exc: OSError):
        errors.append(f"{source.key}: directory read error ({type(exc).__name__})")

    for current, dirs, files in root.walk(on_error=on_error):
        if "SKILL.md" in files:
            dirs.clear()
            try:
                records.append(_record(source, current / "SKILL.md", settings))
            except _ERRORS as exc:
                location = current.relative_to(root).as_posix()
                errors.append(f"{source.key}/{location}: invalid skill ({type(exc).__name__})")
            continue
        dirs[:] = sorted(
            item for item in dirs if not item.startswith(".") and not _link(current / item)
        )
    return records, errors


def from_codex(rows: list[dict], project: Path) -> tuple[list[Record], list[str]]:
    """Import the exact skills/list result for this project, never sibling cache versions."""
    project = project.resolve()
    records, errors = [], []
    scopes = {
        "repo": "codex-project",
        "user": "codex",
        "system": "codex-system",
        "admin": "codex-admin",
    }
    for index, row in enumerate(rows):
        try:
            _mapping(row)
            scope = _text(row.get("scope"))
            if scope not in scopes or type(row.get("enabled")) is not bool:
                raise ValueError("missing scope or enabled flag")
            key = scopes[scope]
            if row.get("pluginId") is not None:
                key = "codex-plugin:" + _text(row["pluginId"])
            path = Path(_text(row.get("path")))
            if (
                not path.is_absolute()
                or path.name != "SKILL.md"
                or ".." in path.parts
                or path.drive.startswith("\\\\")
            ):
                raise ValueError("invalid path")
            root = next((p for p in path.parents if p.name == "skills"), path.parent.parent)
            if scope == "system" and (root / ".system") in path.parents:
                root /= ".system"
            if _link(root) or _link(path.parent) or path.resolve(strict=True) != path:
                raise ValueError("not a physical path")
            source = Source(key, root, "codex", project)
            records.append(_record(source, path, {}, row))
        except _ERRORS as exc:
            errors.append(f"codex[{index}]: invalid entry ({type(exc).__name__})")
    return records, errors
