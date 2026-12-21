"""Shared resident process for hooks and MCP, so one embedding model serves every Session.

Clients find it through a private state file and authenticate with its token. While it
starts, clients answer with a lexical-only Recall instead of waiting. It exits once every
Session has been idle longer than its Idle window and no request is in flight.
"""

import hashlib
import hmac
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

DEFAULT_IDLE = 60  # minutes, independent of any host's prompt cache lifetime
_MAX_LINE = 1 << 20
_PACKAGE = Path(__file__).resolve().parent


class Unavailable(Exception):
    """No compatible daemon answered. The caller degrades to a lexical-only Recall."""


def home() -> Path:
    return Path(os.getenv("SKILL_ROUTER_STATE") or "~/.skill-router").expanduser()


def version() -> str:
    """Changes when the installed code changes, so an old daemon is replaced."""
    # Match the portable UTF-8 stamp in native/hook.go, including editable installs.
    fields = [str(_PACKAGE), sys.executable]
    for path in sorted(_PACKAGE.glob("*.py"), key=lambda p: p.name):
        fields.extend((path.name, str(path.stat().st_mtime_ns)))
    return hashlib.sha256("\0".join(fields).encode()).hexdigest()[:16]


def _state() -> dict:
    try:
        state = json.loads((home() / "daemon.json").read_text(encoding="utf-8"))
        if type(state["port"]) is not int or not isinstance(state["token"], str):
            raise TypeError
        return state
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise Unavailable("not running") from exc


def _read_line(conn, deadline: float) -> bytes:
    data = b""
    while not data.endswith(b"\n"):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        conn.settimeout(remaining)
        chunk = conn.recv(65536)
        if not chunk:
            break
        data += chunk
        if len(data) > _MAX_LINE:
            raise ValueError("oversized message")
    return data


def _proof(token: str, nonce: str) -> str:
    return hmac.new(token.encode(), nonce.encode(), hashlib.sha256).hexdigest()


def _exchange(state: dict, request: dict, timeout: float) -> dict:
    deadline = time.monotonic() + timeout
    try:
        with socket.create_connection(("127.0.0.1", state["port"]), timeout=timeout) as conn:
            # A stale state file can point at a port another process now holds. Verify the
            # daemon before sending the token or any task text.
            nonce = secrets.token_hex(16)
            conn.sendall(json.dumps({"nonce": nonce}).encode() + b"\n")
            try:
                greeting = json.loads(_read_line(conn, deadline))
            except ValueError as exc:
                raise Unavailable("unverified daemon") from exc
            proof = greeting.get("proof") if isinstance(greeting, dict) else None
            if not isinstance(proof, str) or not hmac.compare_digest(
                proof, _proof(state["token"], nonce)
            ):
                raise Unavailable("unverified daemon")
            conn.sendall(json.dumps({**request, "token": state["token"]}).encode() + b"\n")
            reply = json.loads(_read_line(conn, deadline))
    except (ConnectionRefusedError, ConnectionResetError) as exc:
        raise Unavailable("not running") from exc
    if not isinstance(reply, dict) or ("result" not in reply and "error" not in reply):
        raise Unavailable("invalid reply")
    if "error" in reply:
        if reply["error"] == "forbidden":
            raise Unavailable("stale token")
        raise RuntimeError(reply["error"])
    return reply["result"]


def call(request: dict, timeout: float) -> dict:
    """Send one request. Raises Unavailable when no current daemon is running."""
    state = _state()
    if state.get("version") != version():
        try:
            _exchange(state, {"op": "stop"}, min(timeout, 0.5))
        except (Unavailable, OSError, RuntimeError, ValueError):
            pass
        raise Unavailable("outdated")
    return _exchange(state, request, timeout)


def start(warm: dict | None = None) -> None:
    """Start a detached daemon. A second concurrent start exits on the lock."""
    command = [
        sys.executable,
        "-I",
        "-c",
        "import sys;sys.path.insert(0,sys.argv.pop(1));from skill_router.daemon import main;main()",
        str(_PACKAGE.parent),
    ]
    if warm:
        command.append(json.dumps(warm))
    options = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        try:
            # Outlive a host that runs hooks inside a kill-on-close job.
            subprocess.Popen(
                command, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **options
            )
            return
        except OSError:
            subprocess.Popen(command, creationflags=flags, **options)
            return
    subprocess.Popen(command, start_new_session=True, **options)


@contextmanager
def _exclusive(path: Path):
    """Hold an OS lock for the daemon's lifetime. The OS releases it if the process dies."""
    handle = open(path, "a+b")  # noqa: SIM115
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        handle.close()


def _private_write(path: Path, text: str) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.unlink(missing_ok=True)
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(text)
    temporary.replace(path)


class Daemon:
    def __init__(self, *, clock=time.monotonic, idle_default=DEFAULT_IDLE):
        self.clock = clock
        self.idle_default = idle_default * 60
        self.started = clock()
        self.sessions = {}
        self.in_flight = 0
        self.native_events = 0
        self.lock = threading.Lock()
        self.stopping = threading.Event()
        self.token = secrets.token_hex(32)

    def _router(self, request):
        from .service import Router

        if not isinstance(request.get("tools", []), list):
            raise ValueError("invalid tools")
        return Router(
            Path(request["db"]),
            Path(request["project"]),
            request["agent"],
            request.get("tools", []),
            allow_external=request.get("allow_external") is True,
            external_mode=request.get("mode"),
            external_privacy=request.get("privacy"),
        )

    def touch(self, router, session):
        """Record activity for a Session with its agent's Idle window."""
        minutes = router.config()["values"]["idle_minutes"].get(router.agent, DEFAULT_IDLE)
        key = (router.agent, session if isinstance(session, str) and session else "")
        with self.lock:
            self.sessions[key] = (self.clock(), minutes * 60)

    @contextmanager
    def busy(self):
        with self.lock:
            self.in_flight += 1
        try:
            yield
        finally:
            with self.lock:
                self.in_flight -= 1

    def idle(self) -> bool:
        now = self.clock()
        with self.lock:
            if self.in_flight:
                return False
            if not self.sessions:
                return now - self.started > self.idle_default
            return all(now - last > window for last, window in self.sessions.values())

    def status(self) -> dict:
        with self.lock:
            return {
                "pid": os.getpid(),
                "version": version(),
                "uptime": round(self.clock() - self.started, 3),
                "sessions": len(self.sessions),
                "in_flight": self.in_flight,
                "native_events": self.native_events,
            }

    def handle(self, request: dict):
        op = request.get("op")
        if op == "hook_event":
            from .hooks import native_request

            request = native_request(request["flags"], request["event"])
            if request is None:
                return {"hook": {}}
            with self.lock:
                self.native_events += 1
            op = request["op"]
        if op == "status":
            return self.status()
        if op == "stop":
            self.stopping.set()
            return {"stopping": True}
        if op not in ("hook", "recall", "heartbeat"):
            raise ValueError("unknown operation")
        router = self._router(request)
        self.touch(router, request.get("session"))
        if op == "heartbeat":
            return {}
        with self.busy():
            result = router.recall(
                request["query"],
                role=request.get("role", "assist"),
                timeout=request.get("timeout"),
                limit=request.get("limit", 20),
            )
        if op == "hook":
            from .hooks import response

            return {"hook": response(result)}
        return result

    def _serve_one(self, conn):
        with conn:
            try:
                deadline = time.monotonic() + 30
                greeting = json.loads(_read_line(conn, deadline))
                nonce = greeting.get("nonce") if isinstance(greeting, dict) else None
                if not isinstance(nonce, str) or not 16 <= len(nonce) <= 64:
                    raise ValueError("missing nonce")
                conn.sendall(json.dumps({"proof": _proof(self.token, nonce)}).encode() + b"\n")
                request = json.loads(_read_line(conn, deadline))
                token = request.pop("token", "") if isinstance(request, dict) else ""
                if not isinstance(token, str) or not hmac.compare_digest(token, self.token):
                    reply = {"error": "forbidden"}
                else:
                    reply = {"result": self.handle(request)}
            except (ValueError, TypeError, KeyError):
                reply = {"error": "invalid_request"}
            except Exception:
                reply = {"error": "unavailable"}
            try:
                conn.sendall(json.dumps(reply, ensure_ascii=False).encode() + b"\n")
            except OSError:
                pass

    def serve(self, server: socket.socket, poll=1.0):
        server.settimeout(poll)
        while not self.stopping.is_set() and not self.idle():
            try:
                conn, _ = server.accept()
            except TimeoutError:
                continue
            threading.Thread(target=self._serve_one, args=(conn,), daemon=True).start()


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    folder = home()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        lock = _exclusive(folder / "daemon.lock")
        lock.__enter__()
    except OSError:
        return 0  # another daemon owns the lock
    try:
        daemon = Daemon()
        with socket.create_server(("127.0.0.1", 0)) as server:
            port = server.getsockname()[1]
            state = {"port": port, "token": daemon.token, "pid": os.getpid(), "version": version()}
            _private_write(folder / "daemon.json", json.dumps(state))
            if argv:
                # Load the starting client's model before its next request arrives.
                warm = json.loads(argv[0])
                threading.Thread(
                    target=lambda: _quiet(
                        daemon.handle, {**warm, "op": "recall", "query": "warm up"}
                    ),
                    daemon=True,
                ).start()
            try:
                daemon.serve(server)
            finally:
                try:
                    if _state().get("token") == daemon.token:
                        (folder / "daemon.json").unlink(missing_ok=True)
                except Unavailable:
                    pass
    finally:
        lock.__exit__(None, None, None)
    return 0


def _quiet(function, *args):
    try:
        function(*args)
    except Exception:
        pass


def _context(router, role, session):
    return {
        "db": str(router.database.resolve()),
        "project": str(router.project.resolve()),
        "agent": router.agent,
        "tools": sorted(router.tools),
        "mode": router.external_mode,
        "privacy": router.external_privacy,
        "allow_external": router.allow_external,
        "role": role,
        "session": session,
    }


def recall(router, query, *, role="assist", limit=20, session=None, timeout=10.0):
    """Recall through the daemon. While it starts, answer lexically in this process.

    With SKILL_ROUTER_DAEMON=off the caller's own process runs the full Recall.
    """
    if os.environ.get("SKILL_ROUTER_DAEMON") == "off":
        return router.recall(query, role=role, limit=limit)
    context = _context(router, role, session)
    try:
        return call({**context, "op": "recall", "query": query, "limit": limit}, timeout)
    except Unavailable:
        start(warm=context)
        return router.recall(query, role=role, limit=limit, model="off")


def activity(router, session) -> None:
    """Report Session activity without starting a daemon or waiting for one."""
    if os.environ.get("SKILL_ROUTER_DAEMON") == "off":
        return

    def send():
        try:
            call({**_context(router, "assist", session), "op": "heartbeat"}, 1)
        except (Unavailable, OSError, RuntimeError, ValueError):
            pass

    threading.Thread(target=send, daemon=True).start()
