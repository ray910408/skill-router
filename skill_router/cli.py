"""JSON command line. Settings and classifications require a preview before application."""

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

from .probes import AGENTS, probe


def options(parser):
    parser.add_argument(
        "--db",
        type=Path,
        default=Path(os.getenv("SKILL_ROUTER_DB", "~/.skill-router/catalog.sqlite3")).expanduser(),
    )
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--agent", choices=AGENTS, default="codex")
    parser.add_argument(
        "--tool", action="append", default=[], help="available dependency (repeatable)"
    )
    parser.add_argument("--json", action="store_true", help="JSON is the default")


def filters(parser):
    parser.add_argument("--source", default="")
    parser.add_argument("--category", default="")
    parser.add_argument("--tag", default="")
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--offset", type=int, default=0)


def arguments(argv):
    parser = argparse.ArgumentParser(prog="skill-router")
    commands = parser.add_subparsers(required=True, dest="command")
    diagnose = commands.add_parser("probe", help="check isolated host capabilities")
    diagnose.add_argument("--agent", choices=(*AGENTS, "all"), default="all")
    setup = commands.add_parser(
        "adapter", help="print scoped integration snippets without editing profiles"
    )
    options(setup)
    setup.add_argument("--mcp-only", action="store_true")
    setup.add_argument("--native-hook", type=Path, help="path to the optional native hook client")
    setup.add_argument("--role", choices=("assist", "replace"), default="assist")
    setup.add_argument("--admin", action="store_true")
    hook = commands.add_parser("hook", help="handle one UserPromptSubmit event on stdin")
    options(hook)
    hook.add_argument("--deadline", type=float, default=2.5)
    hook.add_argument("--role", choices=("assist", "replace"), default="assist")
    check = commands.add_parser("status", help="check the host matches the role, read-only")
    options(check)
    check.add_argument("--role", choices=("assist", "replace"), default="assist")
    resident = commands.add_parser("daemon", help="run, inspect or stop the shared daemon")
    resident.add_argument("--status", action="store_true")
    resident.add_argument("--stop", action="store_true")
    mcp = commands.add_parser("mcp", help="serve stdio MCP tools")
    options(mcp)
    mcp.add_argument("--admin", action="store_true")
    dashboard = commands.add_parser("dashboard", help="serve the local web dashboard")
    options(dashboard)
    dashboard.add_argument("--port", type=int, default=8765, help="0 picks a free local port")
    model_check = commands.add_parser("model-check", help="check the project's saved local model")
    options(model_check)
    scan = commands.add_parser("scan", help="replace one project snapshot")
    bench = commands.add_parser("benchmark", help="score the built-in synthetic cases offline")
    options(bench)
    bench.add_argument(
        "--dataset",
        choices=("tuning", "evaluation", "holdout", "workflows", "blind"),
        default="evaluation",
    )
    bench.add_argument(
        "--models",
        nargs="+",
        choices=("off", "minilm", "e5", "onnx", "ollama"),
        default=["off", "minilm", "e5"],
    )
    bench.add_argument("--timeout", type=float, default=20)
    bench.add_argument("--token-table", type=Path)
    bench.add_argument(
        "--native-hook", type=Path, help="time this native client with --hook-samples"
    )
    bench.add_argument("--model-dir", type=Path, help="custom ONNX directory")
    bench.add_argument("--ollama-model")
    bench.add_argument("--role", choices=("assist", "replace"), default="assist")
    bench.add_argument("--examples", type=Path, help="JSON object of example requests")
    bench.add_argument(
        "--hook-samples", type=int, default=0, help="time the hook command N times per model"
    )
    options(scan)
    scan.add_argument(
        "--native-codex", action="store_true", help="explicitly query live app-server inventory"
    )
    scan.add_argument("--only-custom", action="store_true")
    scan.add_argument("--rebuild", action="store_true")
    scan.add_argument("--reevaluate", action="store_true")
    search = commands.add_parser("search", help="browse and search the local catalog")
    options(search)
    filters(search)
    search.add_argument("query", nargs="?", default="")
    recall = commands.add_parser("recall", help="rank skills for a task without choosing them")
    options(recall)
    recall.add_argument("query")
    recall.add_argument("--model", choices=("off", "minilm", "e5", "onnx", "ollama"))
    recall.add_argument("--timeout", type=float)
    recall.add_argument("--explicit", metavar="ID")
    recall.add_argument("--role", choices=("assist", "replace"), default="assist")
    recall.add_argument("--limit", type=int, default=20)
    plan = commands.add_parser("plan", help="register or revise the ordered skills you chose")
    options(plan)
    plan.add_argument("--step", nargs=2, action="append", default=[], metavar=("ID", "FINGERPRINT"))
    plan.add_argument("--previous", metavar="PLAN_ID")
    plan.add_argument("--remove", action="append", default=[], metavar="ID")
    plan.add_argument("--add", nargs=2, action="append", default=[], metavar=("ID", "FINGERPRINT"))
    plan.add_argument("--cancel", action="store_true")
    mcp.add_argument("--role", choices=("assist", "replace"), default="assist")
    for interface in (recall, hook, mcp, setup):
        interface.add_argument("--mode", choices=("local", "hybrid", "jev"))
        interface.add_argument("--privacy", choices=("redacted", "full"))
        interface.add_argument(
            "--allow-external",
            action="store_true",
            help="authorize Jev calls for this invocation. Requires explicit mode and privacy",
        )
    calibrate = commands.add_parser(
        "calibrate", help="fit confidence on synthetic requests written by the host model"
    )
    options(calibrate)
    calibrate.add_argument("cases", nargs="?", type=Path, help="JSON array of labeled requests")
    calibrate.add_argument("--prompt", action="store_true", help="print the request-writing prompt")
    calibrate.add_argument("--count", type=int, default=80)
    examples = commands.add_parser(
        "examples", help="preview example requests, written by the host model, for semantic Recall"
    )
    options(examples)
    examples.add_argument("requests", nargs="?", type=Path, help="JSON object of skill requests")
    examples.add_argument("--prompt", action="store_true", help="print the request-writing prompt")
    examples.add_argument("--count", type=int, default=5)
    examples.add_argument(
        "--skill", action="append", default=[], help="with --prompt, rewrite this skill's examples"
    )
    read = commands.add_parser("read", help="read one approved skill at the given fingerprint")
    options(read)
    read.add_argument("id")
    read.add_argument("fingerprint")
    read.add_argument("--manual", action="store_true")
    read.add_argument("--plan-id")
    feedback = commands.add_parser("feedback", help="record a verified task outcome")
    options(feedback)
    feedback.add_argument("id")
    feedback.add_argument("fingerprint")
    feedback.add_argument("outcome", choices=("success", "failure"))
    config = commands.add_parser("config", help="inspect effective settings or preview an override")
    options(config)
    config.add_argument("--name", default="")
    config.add_argument("--scope", choices=("global", "project"), default="project")
    config.add_argument(
        "--set", metavar="JSON", help="JSON object or @file, null removes an override"
    )
    review = commands.add_parser("review", help="review suggestions and apply any approved preview")
    options(review)
    filters(review)
    review.add_argument(
        "action", choices=("list", "accept", "edit", "skip", "preview", "apply", "undo", "inspect")
    )
    review.add_argument("targets", nargs="*", help="skill IDs, operation ID or JSON array/@file")
    category = review.add_mutually_exclusive_group()
    category.add_argument("--set-category")
    category.add_argument(
        "--clear-category", action="store_true", help="keep the skill uncategorized"
    )
    effect = review.add_mutually_exclusive_group()
    effect.add_argument("--set-effect", choices=("read-only", "modifying"))
    effect.add_argument("--clear-effect", action="store_true", help="mark the Effect unknown")
    review.add_argument("--add", action="append", default=[])
    review.add_argument("--remove", action="append", default=[])
    args = parser.parse_args(argv)
    if args.command == "review" and args.action != "edit":
        if args.clear_category or args.set_effect or args.clear_effect:
            parser.error("--clear-category and effect flags require review edit")
    if getattr(args, "allow_external", False) and (
        args.mode not in ("hybrid", "jev") or not args.privacy
    ):
        parser.error("--allow-external requires --mode hybrid|jev and --privacy")
    return args


def _json(value):
    return json.loads(
        Path(value[1:]).read_text(encoding="utf-8-sig") if value.startswith("@") else value
    )


def command(args):
    from .service import Router

    router = Router(
        args.db,
        args.project,
        args.agent,
        args.tool,
        allow_external=getattr(args, "allow_external", False),
        external_mode=getattr(args, "mode", None),
        external_privacy=getattr(args, "privacy", None),
    )
    if args.command == "benchmark":
        from .benchmark import evaluate

        return evaluate(
            router.database,
            agent=router.agent,
            dataset=args.dataset,
            models=args.models,
            token_table=args.token_table,
            timeout=args.timeout,
            model_dir=args.model_dir,
            ollama_model=args.ollama_model,
            hook_samples=args.hook_samples,
            native_hook=args.native_hook,
            role=args.role,
            examples=args.examples and json.loads(args.examples.read_text(encoding="utf-8")),
        )
    if args.command == "dashboard":
        if not 0 <= args.port <= 65535:
            raise ValueError("invalid port")
        try:
            from .dashboard import serve
        except ImportError as exc:
            raise RuntimeError("install skill-router[dashboard]") from exc
        return serve(router, args.port)
    if args.command == "adapter":
        from .hooks import adapter

        return adapter(
            router,
            mcp_only=args.mcp_only,
            admin=args.admin,
            role=args.role,
            native_hook=args.native_hook,
        )
    if args.command == "mcp":
        try:
            from .mcp_server import serve
        except ImportError as exc:
            raise RuntimeError("install skill-router[mcp]") from exc
        return serve(router, admin=args.admin, role=args.role)
    if args.command == "recall":
        return router.recall(
            args.query,
            model=args.model,
            timeout=args.timeout,
            explicit=args.explicit,
            role=args.role,
            limit=args.limit,
        )
    if args.command == "plan":

        def pairs(values):
            return [{"id": key, "fingerprint": fingerprint} for key, fingerprint in values]

        return router.plan(
            pairs(args.step),
            previous=args.previous,
            remove=args.remove,
            add=pairs(args.add),
            cancel=args.cancel,
        )
    if args.command == "status":
        from .hooks import status

        return status(router, args.role)
    if args.command == "calibrate":
        from .calibrate import calibrate, prompt

        if args.prompt == bool(args.cases):
            raise ValueError("use --prompt or a cases file")
        if args.prompt:
            return prompt(router, args.count)
        return calibrate(router, json.loads(args.cases.read_text(encoding="utf-8")))
    if args.command == "examples":
        from .calibrate import examples, examples_prompt

        if args.prompt == bool(args.requests) or args.skill and not args.prompt:
            raise ValueError("use --prompt, with optional --skill, or a requests file")
        if args.prompt:
            return examples_prompt(router, args.count, args.skill)
        return examples(router, json.loads(args.requests.read_text(encoding="utf-8")))
    if args.command == "model-check":
        return router.model_check()
    if args.command == "read":
        return router.read_skill(
            args.id, args.fingerprint, manual=args.manual, plan_id=args.plan_id
        )
    if args.command == "feedback":
        return router.feedback(args.id, args.fingerprint, args.outcome == "success")
    if args.command == "scan":
        return router.scan(
            native_codex=args.native_codex,
            only_custom=args.only_custom,
            rebuild=args.rebuild,
            reevaluate=args.reevaluate,
        )
    if args.command == "config":
        if args.set is None:
            return router.config(args.name)
        return router.preview(
            [
                {
                    "action": "config",
                    "scope": args.scope,
                    "name": args.name,
                    "values": _json(args.set),
                }
            ]
        )
    if args.command == "search" or args.action == "list":
        return router.search(
            getattr(args, "query", ""),
            source=args.source,
            category=args.category,
            tag=args.tag,
            limit=args.limit,
            offset=args.offset,
            pending=args.command == "review",
        )
    if args.action in ("apply", "inspect", "undo", "preview"):
        if len(args.targets) != 1:
            raise ValueError("one operation ID or JSON array required")
        target = args.targets[0]
        if args.action == "preview":
            return router.preview(_json(target))
        if args.action == "undo":
            return router.preview([], undo=target)
        if args.action == "inspect":
            return router.inspect(target)
        return router.apply(target)
    changes = []
    for key in args.targets:
        change = {"action": args.action, "id": key}
        if args.action == "edit":
            change.update(add=args.add, remove=args.remove)
            if args.set_category is not None:
                change["category"] = args.set_category
            elif args.clear_category:
                change["clear_category"] = True
            if args.set_effect:
                change["effect"] = args.set_effect
            elif args.clear_effect:
                change["clear_effect"] = True
        changes.append(change)
    return router.preview(changes)


def main(argv: list[str] | None = None) -> int:
    args = arguments(argv)
    if args.command == "hook":
        from .hooks import run_hook

        print(json.dumps(run_hook(args, sys.stdin.buffer.read(256 * 1024 + 1))))
        return 0
    if args.command == "daemon":
        from . import daemon

        if not (args.status or args.stop):
            return daemon.main([])
        try:
            print(json.dumps(daemon.call({"op": "stop" if args.stop else "status"}, 5)))
        except daemon.Unavailable as exc:
            print(json.dumps({"running": False, "reason": str(exc)}))
        return 0
    if args.command == "probe":
        reports = [probe(name) for name in AGENTS if args.agent in (name, "all")]
        print(json.dumps(reports, indent=2))
        return int(any(r.get("error") or r["checks"]["cleanup"] is False for r in reports))
    try:
        result = command(args)
        if args.command in ("mcp", "dashboard"):
            return 0
    except (ValueError, RuntimeError, OSError, sqlite3.Error) as exc:
        message = str(exc) if isinstance(exc, ValueError | RuntimeError) else type(exc).__name__
        print(json.dumps({"error": message}), file=sys.stderr)
        return 2
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0
