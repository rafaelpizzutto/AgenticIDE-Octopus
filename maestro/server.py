"""Read only HTTP server for the AgenticIDE Octopus board.

Binds 127.0.0.1 only, serves GET and HEAD, checks the Host header against
DNS rebinding, refuses cross site requests (Origin, Sec-Fetch-Site), sends a
strict Content Security Policy on every response and never runs any agent
work. Static files come from a fixed allowlist, so no request path is ever
joined onto the filesystem.

Session adapters (which may start a fixed list command) are never run per
request: the session list is cached for SESSIONS_TTL seconds behind a single
flight lock, so at most one adapter run is in flight at any time.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BIND_HOST = "127.0.0.1"
WEB_DIR = Path(__file__).resolve().parent / "web"
MAX_STATIC_BYTES = 1024 * 1024

STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}

API_ROUTES = ("/api/board", "/api/sessions", "/api/version")

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'none'"
)

SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cache-Control": "no-store",
}

ALLOWED_METHODS = "GET, HEAD"
SESSIONS_TTL = 10.0
REQUEST_TIMEOUT = 10
MAX_CONNECTIONS = 32


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_static(name: str) -> bytes | None:
    """Read one allowlisted file from the web directory, refusing symlinks."""
    path = WEB_DIR / name
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        with os.fdopen(fd, "rb") as handle:
            data = handle.read(MAX_STATIC_BYTES + 1)
    except OSError:
        return None
    if len(data) > MAX_STATIC_BYTES:
        return None
    return data


def _version() -> str:
    try:
        from maestro import VERSION  # type: ignore

        return str(VERSION)
    except Exception:
        return "unknown"


def _config(home: Path) -> dict:
    try:
        from maestro import home as home_mod

        cfg = home_mod.config(home)
        return cfg if isinstance(cfg, dict) else {"adapters": []}
    except Exception:
        return {"adapters": []}


def _sessions(home: Path) -> tuple[list, list]:
    try:
        from maestro import sessions as sessions_mod

        sessions, problems = sessions_mod.list_sessions(_config(home))
        return list(sessions or []), [str(p) for p in (problems or [])]
    except Exception as exc:  # never leak a traceback to the browser
        return [], ["sessions unavailable: %s" % type(exc).__name__]


class SessionCache:
    """Caches the adapter output for `ttl` seconds; at most one refresh runs at a time."""

    def __init__(self, home: Path, ttl: float = SESSIONS_TTL, loader=None):
        self.home = home
        self.ttl = ttl
        self.loader = loader or _sessions
        self._lock = threading.Lock()
        self._value: tuple[list, list] | None = None
        self._stamp = 0.0
        self.runs = 0

    def get(self) -> tuple[list, list]:
        with self._lock:  # single flight: concurrent callers wait and reuse the result
            now = time.monotonic()
            if self._value is None or now - self._stamp >= self.ttl:
                self.runs += 1
                self._value = self.loader(self.home)
                self._stamp = time.monotonic()
            sessions, problems = self._value
            return list(sessions), list(problems)


def _board(home: Path) -> dict:
    """Board payload from ticket files only. Never runs a session adapter."""
    problems: list[str] = []
    try:
        from maestro import tickets as tickets_mod

        tickets, ticket_problems = tickets_mod.load_all(home)
        problems.extend(str(p) for p in (ticket_problems or []))
    except Exception as exc:
        tickets = []
        problems.append("tickets unavailable: %s" % type(exc).__name__)
    try:
        from maestro import board as board_mod

        result = board_mod.build(tickets)
        result = dict(result)
        result["problems"] = list(result.get("problems") or []) + problems
        return result
    except Exception as exc:
        problems.append("board unavailable: %s" % type(exc).__name__)
        return {"columns": {}, "problems": problems, "generated_at": _now_iso()}


class MaestroHandler(BaseHTTPRequestHandler):
    server_version = "AgentMaestro"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = REQUEST_TIMEOUT  # idle or half sent requests are dropped
    # Never answer in HTTP/0.9 (no headers): even a garbage request line gets
    # a status line plus the security headers.
    default_request_version = "HTTP/1.0"

    # ---- helpers -------------------------------------------------------
    def log_message(self, format: str, *args) -> None:  # noqa: A002
        if os.environ.get("MAESTRO_DEBUG"):
            sys.stderr.write("maestro: %s\n" % (format % args))

    def _allowed_hosts(self) -> set[str]:
        port = self.server.server_address[1]
        return {
            "127.0.0.1:%d" % port,
            "localhost:%d" % port,
        }

    def _host_ok(self) -> bool:
        values = self.headers.get_all("Host") or []
        if len(values) != 1:
            return False
        return values[0].strip().lower() in self._allowed_hosts()

    def _same_origin(self) -> bool:
        """Refuse requests a browser marks as coming from another site or origin."""
        fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if fetch_site and fetch_site not in ("same-origin", "none"):
            return False
        origins = self.headers.get_all("Origin") or []
        if len(origins) > 1:
            return False
        if origins:
            allowed = {"http://" + h for h in self._allowed_hosts()}
            if origins[0].strip().lower() not in allowed:
                return False
        return True

    def end_headers(self) -> None:
        # Every response, including errors produced by the standard library
        # parser, carries the security headers.
        for key, value in SECURITY_HEADERS.items():
            self.send_header(key, value)
        super().end_headers()

    def send_error(self, code, message=None, explain=None) -> None:  # noqa: D401
        """JSON errors with a fixed text; never echo the request back."""
        self.close_connection = True
        try:
            phrase = HTTPStatus(code).phrase
        except ValueError:
            phrase = "error"
        try:
            self._error(code, phrase.lower())
        except (BrokenPipeError, ConnectionResetError):
            pass  # the client already went away

    def _send(self, status: int, body: bytes, content_type: str, extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, status: int, payload: object, extra: dict | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=True, sort_keys=True).encode("ascii")
        self._send(status, body, "application/json; charset=utf-8", extra)

    def _error(self, status: int, message: str, extra: dict | None = None) -> None:
        self._send_json(status, {"error": message}, extra)

    # ---- dispatch ------------------------------------------------------
    def _handle_read(self) -> None:
        if not self._host_ok():
            self.close_connection = True
            self._error(HTTPStatus.FORBIDDEN, "host not allowed")
            return
        if not self._same_origin():
            self.close_connection = True
            self._error(HTTPStatus.FORBIDDEN, "cross site request refused")
            return
        raw = self.path
        path = raw.split("?", 1)[0].split("#", 1)[0]
        if path in STATIC_FILES:
            name, ctype = STATIC_FILES[path]
            data = _read_static(name)
            if data is None:
                self._error(HTTPStatus.NOT_FOUND, "not found")
                return
            self._send(HTTPStatus.OK, data, ctype)
            return
        if path in API_ROUTES:
            home = self.server.maestro_home  # type: ignore[attr-defined]
            try:
                if path == "/api/version":
                    payload = {"name": "agenticide-octopus", "version": _version(), "read_only": True}
                elif path == "/api/sessions":
                    sessions, problems = self.server.session_cache.get()  # type: ignore[attr-defined]
                    payload = {"sessions": sessions, "problems": problems, "generated_at": _now_iso()}
                else:
                    payload = _board(home)
            except Exception as exc:
                self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "internal error: %s" % type(exc).__name__)
                return
            self._send_json(HTTPStatus.OK, payload)
            return
        self._error(HTTPStatus.NOT_FOUND, "not found")

    def do_GET(self) -> None:  # noqa: N802
        self._handle_read()

    def do_HEAD(self) -> None:  # noqa: N802
        self._handle_read()

    def _method_not_allowed(self) -> None:
        # Never read a request body: close the connection instead.
        self.close_connection = True
        if not self._host_ok():
            self._error(HTTPStatus.FORBIDDEN, "host not allowed")
            return
        self._error(HTTPStatus.METHOD_NOT_ALLOWED, "method not allowed", {"Allow": ALLOWED_METHODS})

    def __getattr__(self, name: str):
        # BaseHTTPRequestHandler looks up do_<METHOD>; every method other
        # than GET and HEAD gets a 405 instead of the default 501.
        if name.startswith("do_"):
            return self._method_not_allowed
        raise AttributeError(name)


class MaestroServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    max_connections = MAX_CONNECTIONS

    def __init__(self, *args, **kwargs):
        self._slots = threading.BoundedSemaphore(self.max_connections)
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            try:
                body = b'{"error": "too many connections"}'
                head = (
                    "HTTP/1.1 503 Service Unavailable\r\nContent-Type: application/json; charset=utf-8\r\n"
                    "Content-Length: %d\r\nConnection: close\r\nRetry-After: 2\r\n" % len(body)
                )
                for key, value in SECURITY_HEADERS.items():
                    head += "%s: %s\r\n" % (key, value)
                request.settimeout(2)
                request.sendall(head.encode("ascii") + b"\r\n" + body)
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def handle_error(self, request, client_address):
        # A client dropping the connection is routine; keep stderr quiet unless debugging.
        if os.environ.get("MAESTRO_DEBUG"):
            super().handle_error(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


def make_server(home, port) -> ThreadingHTTPServer:
    """Create (but do not start) the read only server on 127.0.0.1:port."""
    if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535:
        raise ValueError("port must be an integer between 0 and 65535")
    server = MaestroServer((BIND_HOST, port), MaestroHandler)
    if server.server_address[0] != BIND_HOST:
        server.server_close()
        raise RuntimeError("refusing to bind anything other than %s" % BIND_HOST)
    server.maestro_home = Path(home)  # type: ignore[attr-defined]
    server.session_cache = SessionCache(Path(home))  # type: ignore[attr-defined]
    return server
