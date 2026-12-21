"""One local, browser-bound management session. Never expose this application on a LAN."""

import json
import secrets
import threading
import time
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool

from .settings import AGENT_NAMES, ENUMS
from .store import Conflict

_WEB = Path(__file__).parent / "web"
_PAGES = {
    "library": ("技能庫", "依用途找出技能，核對不同來源的版本與可用條件。"),
    "review": ("待確認", "檢查分類建議。你可以調整其中幾筆，再一次預覽整批異動。"),
    "simulate": ("路由模擬", "比較技能的選用順序和排除原因。只在本機模擬，不會執行技能。"),
    "settings": ("設定", "調整來源、分類與選版偏好。所有變更都要先預覽。"),
    "benchmark": ("Benchmark", "比較最近一次同組案例的準確度、Context 與延遲。"),
}
_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
        "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
    ),
}
_CONFIG = {"strategy", "mode", "privacy", "model", "classification", "order", "pin", "policies"}
_MAX_BODY = 512 * 1024


def _check(condition):
    if not condition:
        raise ValueError("invalid request")


def _same(supplied, expected):
    return (
        isinstance(supplied, str)
        and supplied.isascii()
        and secrets.compare_digest(supplied, expected)
    )


def _text(value, limit=256):
    _check(isinstance(value, str) and len(value) <= limit and "\0" not in value)
    return value


def _error(status):
    return JSONResponse({"error": status}, status_code=status)


def _preview(router, data):
    expected = data["revision"]
    _check(isinstance(expected, dict) and set(expected) == {"catalog", "settings", "review"})
    _check(all(type(value) is int and value >= 0 for value in expected.values()))
    changes = data.get("changes", [])
    undo = data.get("undo")
    if undo is not None:
        _check(not changes)
        # Do not authorize the inverse of an unrestricted CLI settings update.
        for diff in router.inspect(_text(undo))["changes"]:
            if "scope" in diff:
                _check((set(diff["before"]) | set(diff["after"])) <= _CONFIG)
    else:
        _check(isinstance(changes, list) and 1 <= len(changes) <= 500)
        for change in changes:
            _check(isinstance(change, dict))
            action = change["action"]
            if action == "config":
                values = change["values"]
                _check(isinstance(values, dict) and set(values) <= _CONFIG)
            elif action == "disable_source":
                # A browser can disable an existing custom source, never supply a path.
                key = _text(change["key"])
                sources = router.config()["values"]["sources"]
                _check(any(s["key"] == key and s.get("enabled", True) for s in sources))
                disabled = [dict(s, enabled=False) if s["key"] == key else s for s in sources]
                change.clear()
                change.update(action="config", scope="project", values={"sources": disabled})
            else:
                _check(action in ("accept", "edit", "skip"))
    return router.preview(changes, undo=undo, expected=expected)


def _execute(base, action, data, previews, lock):
    if action == "context":
        # Windows stores canonical paths case-folded. Keep the active path's spelling.
        projects = [str(base.project)]
        projects.extend(p for p in base.projects() if Path(p) != base.project)
        return {
            "project": str(base.project),
            "agent": base.agent,
            "projects": projects,
            "agents": AGENT_NAMES,
        }
    project = _text(data["project"], 4096)
    agent = _text(data["agent"])
    _check(agent in AGENT_NAMES)
    _check(project == str(base.project) or project in base.projects())
    # Context creation deliberately drops the CLI's external inference authorization.
    router = base.for_context(project, agent)
    if action == "search":
        filters = {k: _text(data.get(k, "")) for k in ("source", "category", "tag")}
        offset = data.get("offset", 0)
        pending = data.get("pending", False)
        _check(type(offset) is int and 0 <= offset < 10_000_000 and type(pending) is bool)
        return router.search(
            _text(data.get("query", ""), 1024), **filters, offset=offset, limit=25, pending=pending
        )
    if action == "read":
        return router.read_skill(_text(data["id"]), _text(data["fingerprint"]), manual=True)
    if action == "route":
        options = {}
        for field in ("mode", "privacy", "model"):
            option = data.get(field)
            _check(option is None or _text(option) in ENUMS[field])
            options[field] = option
        task = _text(data["query"], 8192).strip()
        _check(task)
        decision = router.route(task, **options, simulate=True)
        # Display a short ranked list, never retain a copy of the submitted task.
        candidates = decision.get("candidates", [])[:12]
        if candidates:
            catalog = router.search(limit=500)
            if catalog["revision"] != decision["revision"]:
                raise Conflict("catalog changed during simulation")
            matches = {i["id"]: i for i in catalog["items"]}
            decision["ranked"] = [
                {"id": key, "name": matches[key]["name"], "source": matches[key]["source"]}
                if key in matches
                else {"id": key}
                for key in candidates
            ]
        return decision
    if action == "config":
        return router.config(_text(data.get("name", "")))
    if action == "model-check":
        _check(set(data) == {"project", "agent"})
        result = router.model_check()
        if router.config()["revision"]["settings"] != result["revision"]["settings"]:
            raise Conflict("settings changed during model check")
        return result
    if action == "benchmark":
        return router.benchmark()
    if action == "preview":
        result = _preview(router, data)
        with lock:
            if len(previews) >= 128:
                previews.pop(next(iter(previews)))
            previews[result["operation"]] = (project, agent)
        return result
    if action in ("apply", "inspect"):
        operation = _text(data["operation"])
        if action == "inspect":
            return router.inspect(operation)
        with lock:
            if previews.get(operation) != (project, agent):
                raise PermissionError
            # On an ambiguous result the client must inspect the operation, never resend.
            del previews[operation]
        return router.apply(operation)
    raise ValueError("unknown command")


def create_app(router, token: str, port: int) -> FastAPI:
    """Exchange a URL fragment exactly once. Keep session credentials out of rendered pages."""
    _check(isinstance(token, str) and token and token.isascii() and 1 <= port <= 65535)
    host = f"127.0.0.1:{port}"
    origin = "http://" + host
    cookie = f"sr_local_{port}"
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, redirect_slashes=False)
    templates = Jinja2Templates(directory=_WEB / "templates")
    session, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    expires = None
    previews = {}
    lock = threading.Lock()

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        headers = request.headers
        if (
            not request.client
            or request.client.host != "127.0.0.1"
            or headers.getlist("host") != [host]
            or headers.getlist("origin") not in ([], [origin])
            or (request.method == "POST" and headers.getlist("origin") != [origin])
        ):
            response = _error(403)
        elif (
            request.method == "POST"
            and headers.get("content-type", "").split(";")[0] != "application/json"
        ):
            response = _error(415)
        else:
            response = await call_next(request)
        response.headers.update(_HEADERS)
        return response

    app.mount("/static", StaticFiles(directory=_WEB / "static"), name="static")

    @app.get("/")
    async def unlock(request: Request):
        return templates.TemplateResponse(request=request, name="unlock.html")

    @app.get("/{page}")
    async def shell(request: Request, page: str):
        if page not in _PAGES:
            return _error(404)
        return templates.TemplateResponse(
            request=request, name="shell.html", context={"page": page, "pages": _PAGES}
        )

    @app.post("/api/{action}")
    async def api(request: Request, action: str):
        nonlocal token, expires
        if action != "session" and (
            expires is None
            or time.monotonic() >= expires
            or not _same(request.cookies.get(cookie), session)
            or not _same(request.headers.get("x-csrf-token"), csrf)
        ):
            return _error(401)
        try:
            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > _MAX_BODY:
                    return _error(413)
                body.extend(chunk)
            data = json.loads(body.decode("utf-8"))
            _check(isinstance(data, dict))
            if action == "session":
                with lock:
                    if not token or not _same(data.get("token"), token):
                        return _error(401)
                    token = ""
                    expires = time.monotonic() + 8 * 3600
                response = JSONResponse({"csrf": csrf})
                response.set_cookie(
                    cookie, session, httponly=True, samesite="strict", max_age=8 * 3600
                )
                return response
            result = await run_in_threadpool(_execute, router, action, data, previews, lock)
            return JSONResponse(result)
        except Conflict:
            return _error(409)
        except PermissionError:
            return _error(403)
        except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
            return _error(400)
        except Exception:
            # Keep paths, task text and host errors out of responses and ASGI logs.
            return _error(500)

    return app


def serve(router, port: int = 8765):
    """Reserve the port before printing a URL so it can never target another listener."""
    import socket

    import uvicorn

    token = secrets.token_urlsafe(32)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", port))
        port = sock.getsockname()[1]
        app = create_app(router, token, port)
        config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            proxy_headers=False,
            access_log=False,
            server_header=False,
            log_level="warning",
        )
        print(f"http://127.0.0.1:{port}/#{token}", flush=True)
        uvicorn.Server(config).run(sockets=[sock])
