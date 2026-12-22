"""Optional MCP transport. Bind the project, agent and privileges at process startup."""

import re
import threading
import uuid

import anyio
from jsonschema import Draft202012Validator
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from . import daemon
from .hooks import display
from .settings import ENUMS
from .store import Conflict, encode


def _object(properties, *required):
    return {
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": False,
    }


# Stricter than display(): an operation with anything like a path is refused, not masked.
_PATH = re.compile(r"\\|(?<!\w)/|/(?:home|Users|private|etc|tmp|var|mnt)/", re.I)
_TEXT = {"type": "string", "maxLength": 256}
_ID = {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,128}$"}
_NUMBER = {"type": "integer", "minimum": 0}
_FILTERS = {
    "query": {"type": "string", "maxLength": 1024},
    "source": _TEXT,
    "category": _TEXT,
    "tag": _TEXT,
    "limit": {"type": "integer", "minimum": 1, "maximum": 10},
    "offset": _NUMBER,
}
_REVISION = _object(
    dict.fromkeys(("catalog", "review", "settings"), _NUMBER), "catalog", "review", "settings"
)
_TAGS = {"type": "array", "items": _TEXT, "maxItems": 16}
_EFFECTS = ("read-only", "modifying")
_CHANGE = {
    "oneOf": [
        _object({"action": {"enum": ["accept", "skip"]}, "id": _ID}, "action", "id"),
        _object(
            {
                "action": {"const": "edit"},
                "id": _ID,
                "category": _TEXT,
                "clear_category": {"const": True},
                "effect": {"enum": list(_EFFECTS)},
                "clear_effect": {"const": True},
                "add": _TAGS,
                "remove": _TAGS,
            },
            "action",
            "id",
        ),
        _object(
            {
                "action": {"const": "config"},
                "scope": {"const": "project"},
                "values": _object(
                    {"strategy": {"enum": [*sorted(ENUMS["strategy"]), None]}}, "strategy"
                ),
            },
            "action",
            "values",
        ),
    ],
}
_STEP = _object({"id": _ID, "fingerprint": _ID}, "id", "fingerprint")
_STEPS = {"type": "array", "items": _STEP, "minItems": 1, "maxItems": 12}
_CHUNK = 16_000


def _tools(admin):
    public = [
        (
            "search_skills",
            "Find versioned skills. Returns summaries and any eligibility restrictions.",
            _object(_FILTERS),
        ),
        (
            "recall_skills",
            "Rank skills that may help with a task, with each Effect and a confidence. "
            "The router sees only this query, not the conversation. Name the work in one short "
            "phrase, with the context it needs from earlier turns, in the language most skill "
            "descriptions use, usually English. Call once per kind of work. "
            "You decide which to use and in what order.",
            _object(
                {
                    "query": {"type": "string", "minLength": 1, "maxLength": 8192},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 8},
                },
                "query",
            ),
        ),
        (
            "register_plan",
            "Register the ordered skills you chose, or revise a plan: previous with remove "
            "(step ids), add (steps) or cancel. previous alone returns the plan.",
            _object(
                {
                    "steps": _STEPS,
                    "previous": _ID,
                    "remove": {"type": "array", "items": _ID, "minItems": 1, "maxItems": 12},
                    "add": _STEPS,
                    "cancel": {"const": True},
                }
            ),
        ),
        (
            "read_skill",
            "Read one eligible SKILL.md by exact version. Follow next_offset until complete.",
            _object(
                {"id": _ID, "fingerprint": _ID, "plan_id": _ID, "offset": _NUMBER},
                "id",
                "fingerprint",
            ),
        ),
    ]
    if admin:
        public += [
            (
                "inspect_skills",
                "Inspect this project. Check operation after an interrupted apply.",
                _object(
                    {
                        "view": {
                            "enum": ["catalog", "pending", "settings", "operation", "benchmark"]
                        },
                        "operation": _ID,
                        **_FILTERS,
                    },
                    "view",
                ),
            ),
            (
                "preview_changes",
                "Preview project reviews or strategy updates. Supply changes or undo, and the observed revision.",
                _object(
                    {
                        "changes": {
                            "type": "array",
                            "items": _CHANGE,
                            "minItems": 1,
                            "maxItems": 20,
                        },
                        "undo": _ID,
                        "revision": _REVISION,
                    },
                    "revision",
                ),
            ),
            (
                "apply_changes",
                "Apply only a preview from this session after explicit user confirmation.",
                _object({"operation": _ID, "confirm": {"const": True}}, "operation", "confirm"),
            ),
        ]
    return [
        types.Tool(
            name=name,
            description=description,
            inputSchema=schema,
            annotations=types.ToolAnnotations(destructiveHint=True)
            if name == "apply_changes"
            else None,
        )
        for name, description, schema in public
    ]


def _labels(item):
    effect = item.get("effect")
    return {
        "category": display(item["category"]),
        "tags": [display(tag, 48) for tag in item["tags"][:12]],
        "effect": effect if effect in _EFFECTS else None,
    }


def _identity(item):
    return {
        "id": item["id"],
        "name": display(item["name"]),
        "source": display(item["source"]),
        "fingerprint": item["fingerprint"],
    }


def _search(router, arguments, *, pending=False, detail=False):
    result = router.search(**{"limit": 5, **arguments}, pending=pending)
    items = []
    for entry in result["items"]:
        item = {
            **_identity(entry),
            "description": display(entry["description"], 160),
            "unavailable": entry["unavailable"],
        }
        if detail:
            proposal = entry["proposal"]
            item.update(
                **_labels(entry),
                version=display(entry["version"]),
                pending=entry["pending"],
                proposal={**_labels(proposal), "reason": proposal["reason"]},
            )
            if proposal["reason"] == "semantic":
                item["proposal"].update({k: proposal[k] for k in ("model", "similarity", "margin")})
            if proposal.get("effect_reason") in ("declared", "tools", "semantic"):
                item["proposal"]["effect_reason"] = proposal["effect_reason"]
            if proposal.get("effect_reason") == "semantic":
                item["proposal"]["effect_margin"] = proposal["effect_margin"]
        items.append(item)
    return {"items": items, "total": result["total"], "revision": result["revision"]}


def _recall(router, args, role, session):
    result = daemon.recall(
        router, args["query"], role=role, limit=args.get("limit", 5), session=session
    )
    output = {
        "revision": result["revision"],
        "requests": result["requests"],
        "shortlist": result["shortlist"],
    }
    for field in ("mode", "actual_mode", "model", "fallback"):
        if result.get(field):
            output[field] = display(result[field], 128)
    output["items"] = [
        {
            **_identity(item),
            "description": display(item["description"], 160),
            "effect": item["effect"],
            "confidence": item["confidence"],
        }
        for item in result["items"]
    ]
    return output


def _plan(router, args):
    if "previous" in args and "steps" in args or "previous" not in args and "steps" not in args:
        raise ValueError
    result = router.plan(
        args.get("steps"),
        previous=args.get("previous"),
        remove=args.get("remove", ()),
        add=args.get("add", ()),
        cancel=args.get("cancel", False),
    )
    output = {
        "plan_id": result["plan_id"],
        "revision": result["revision"],
        "steps": [{**_identity(step), "effect": step["effect"]} for step in result["steps"]],
    }
    if result.get("removed"):
        output["removed"] = result["removed"]
    if result.get("reused"):
        output["reused"] = True
    return output


def _read(router, args):
    options = {"plan_id": args["plan_id"]} if "plan_id" in args else {}
    try:
        item = router.read_skill(args["id"], args["fingerprint"], manual=False, **options)
    except ValueError:
        # A file that became unreadable/invalid also invalidates the selected version.
        raise Conflict("refresh catalog") from None
    body = item["content"]
    start = args.get("offset", 0)
    if start > len(body):
        raise ValueError
    output = {
        **_identity(item),
        "revision": item["revision"],
        "path": item["path"],
        "content": body[start : start + _CHUNK],
    }
    if start + _CHUNK < len(body):
        output["next_offset"] = start + _CHUNK
    return output


def _operation(value):
    """Check BOTH sides of every delta before exposing or reversing an operation."""
    changes = value["changes"]
    if not 1 <= len(changes) <= 20 or len(encode(changes)) > 16_000:
        raise PermissionError
    for diff in changes:
        if "scope" in diff:
            if diff["scope"] != "project" or diff.get("name"):
                raise PermissionError
            for side in ("before", "after"):
                options = diff[side]
                if set(options) != {"strategy"} or options["strategy"] not in ENUMS["strategy"] | {
                    None
                }:
                    raise PermissionError
        elif set(diff) != {"id", "name", "source", "fingerprint", "before", "after"} or any(
            # Operations saved before Effects existed have no effect field.
            set(diff[side]) - {"effect"} != {"category", "tags", "pending"}
            or diff[side].get("effect") not in (None, *_EFFECTS)
            for side in ("before", "after")
        ):
            raise PermissionError
        else:
            # Never present a partial or redacted diff for approval.
            fields = [diff["name"], diff["source"]]
            for side in ("before", "after"):
                fields.extend([diff[side]["category"], *diff[side]["tags"]])
            if any(_PATH.search(field) for field in fields):
                raise PermissionError
    return {
        k: value[k] for k in ("operation", "revision", "applied", "result", "undo_of", "changes")
    }


def _inspect(router, args):
    view = args.pop("view")
    if view in ("catalog", "pending"):
        if "operation" in args:
            raise ValueError
        return _search(router, args, pending=view == "pending", detail=True)
    if view == "operation" and set(args) == {"operation"}:
        return _operation(router.inspect(args["operation"]))
    if args:
        raise ValueError
    config = router.config()
    if view == "settings":
        keys = ("strategy", "mode", "privacy", "model", "classification")
        return {key: {k: config[key][k] for k in keys} for key in ("values", "origins")} | {
            "revision": config["revision"]
        }
    if view != "benchmark":
        raise ValueError
    runs = []
    for run in router.benchmark().get("runs", [])[:20]:
        row = {
            k: run[k]
            for k in (
                "cases",
                "exact",
                "recall_at_1",
                "recall_at_3",
                "shortlist_recall",
                "empty_on_none",
                "context_tokens",
                "p50_ms",
                "p95_ms",
                "cost",
            )
            if type(run.get(k)) in (int, float)
        }
        for key in ("model", "mode", "actual_mode", "fallback"):
            if isinstance(run.get(key), str) and re.fullmatch(r"[\w.:@-]{1,64}", run[key]):
                row[key] = run[key]
        runs.append(row)
    return {"runs": runs, "revision": config["revision"]}


def create_server(router, *, admin=False, role="assist") -> Server:
    """Create a single stdio session. Admin operations cannot cross this boundary."""
    if type(admin) is not bool or role not in ("assist", "replace"):
        raise ValueError("admin must be a boolean and role assist or replace")
    server = Server("skill-router")
    tools = _tools(admin)
    validators = {tool.name: Draft202012Validator(tool.inputSchema) for tool in tools}
    issued = {}
    lock = threading.Lock()
    # This connection is one Session for the daemon's Idle window.
    session = "mcp-" + uuid.uuid4().hex

    @server.list_tools()
    async def list_tools():
        return tools

    def execute(name, args):
        if name not in validators:
            raise PermissionError
        if not validators[name].is_valid(args):
            raise ValueError
        if name == "recall_skills":
            return _recall(router, args, role, session)
        daemon.activity(router, session)
        if name == "search_skills":
            return _search(router, args)
        if name == "register_plan":
            return _plan(router, args)
        if name == "read_skill":
            return _read(router, args)
        if not admin:
            raise PermissionError
        if name == "inspect_skills":
            return _inspect(router, args.copy())
        if name == "preview_changes":
            if ("changes" in args) == ("undo" in args):
                raise ValueError
            if undo := args.get("undo"):
                _operation(router.inspect(undo))
            preview = _operation(
                router.preview(args.get("changes", []), undo=undo, expected=args["revision"])
            )
            with lock:
                if len(issued) >= 128:
                    issued.pop(next(iter(issued)))
                issued[preview["operation"]] = None
            return preview
        if name == "apply_changes" and args["confirm"] is True:
            operation = args["operation"]
            with lock:
                if operation not in issued:
                    raise PermissionError
                del issued[operation]
            return _operation(router.apply(operation))
        raise PermissionError

    # The SDK's default schema errors echo rejected values. Use the same schema locally
    # and report only stable error codes, including for unexpected service failures.
    @server.call_tool(validate_input=False)
    async def call_tool(name, args):
        try:
            result = await anyio.to_thread.run_sync(execute, name, args)
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=encode(result))]
            )
        except Conflict:
            code = "conflict"
        except PermissionError:
            code = "forbidden"
        except (ValueError, TypeError, KeyError):
            code = "invalid_request"
        except Exception:
            code = "unavailable"
        return types.CallToolResult(
            isError=True, content=[types.TextContent(type="text", text=encode({"error": code}))]
        )

    return server


def serve(router, *, admin=False, role="assist") -> None:
    server = create_server(router, admin=admin, role=role)

    async def run():
        async with stdio_server() as (reader, writer):
            await server.run(reader, writer, server.create_initialization_options())

    anyio.run(run)
