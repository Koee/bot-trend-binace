"""Serve only a local HTML page and its immutable, prebuilt snapshot."""

import errno
import json
import socket
from secrets import token_urlsafe
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

LOOPBACK = "127.0.0.1"


class DashboardServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def open_dashboard(snapshot, port=8765, *, monitor=None):
    page = Path(__file__).with_suffix(".html").read_bytes()
    routes = {
        "/": ("text/html; charset=utf-8", page),
        "/snapshot.json": ("application/json; charset=utf-8", json.dumps(snapshot, allow_nan=False).encode()),
        "/favicon.ico": ("image/x-icon", b""),
    }
    token = token_urlsafe(32) if monitor is not None else None

    class Handler(BaseHTTPRequestHandler):
        def _host(self):
            return f"{LOOPBACK}:{self.server.server_port}"

        def do_GET(self):
            if self.headers.get_all("Host") != [self._host()]:
                self.send_error(403, "Loopback host required")
                return
            if monitor is not None and self.path == "/snapshot.json":
                self._monitor_response(200)
                return
            resource = routes.get(self.path)
            if resource is None:
                self.send_error(404, "Unknown dashboard resource")
                return
            content_type, body = resource
            self._respond(200 if body else 204, content_type, body)

        def do_POST(self):
            if monitor is None:
                self.send_error(501, "Monitor unavailable")
                return
            if (
                self.headers.get_all("Host") != [self._host()]
                or self.headers.get_all("Origin") != [f"http://{self._host()}"]
                or self.headers.get_all("X-Monitor-Token") != [token]
            ):
                self.send_error(403, "Control authorization required")
                return
            if self.headers.get_all("Transfer-Encoding") or self.headers.get_all("Content-Length") not in (None, ["0"]):
                self.send_error(400, "Control request must have no body")
                return
            commands = {"/monitor/start": "start", "/monitor/stop": "stop", "/monitor/refresh": "refresh"}
            command = commands.get(self.path)
            if command is None:
                self.send_error(404, "Unknown monitor command")
                return
            self._monitor_response(200 if monitor.command(command) else 409)

        def _monitor_response(self, status):
            payload = monitor.view()
            payload["monitor"]["control_token"] = token
            body = json.dumps(payload, allow_nan=False).encode()
            self._respond(status, "application/json; charset=utf-8", body)

        def _respond(self, status, content_type, body):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
                             "style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    try:
        return DashboardServer((LOOPBACK, port), Handler)
    except OSError as error:
        if not port or (error.errno != errno.EADDRINUSE and getattr(error, "winerror", None) != 10048):
            raise
        return DashboardServer((LOOPBACK, 0), Handler)
