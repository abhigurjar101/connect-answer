"""Health endpoints for processes that serve no HTTP of their own (workers, scheduler).

Blueprint 08 §7 and 20 §5.1: `/health/live` answers while the process runs; `/health/ready`
and `/health/startup` answer 200 only while `ready()` is true (the control plane and the
platform database can be reached). A tenant database is never checked.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import structlog

log = structlog.get_logger()


class _Server(ThreadingHTTPServer):
    # Address reuse would let two local processes bind the same port silently.
    allow_reuse_address = False
    daemon_threads = True


def start_health_server(port: int, ready: Callable[[], bool]) -> ThreadingHTTPServer | None:
    """Serve the probes on `port`. On a machine running several hosts at once (local
    development) the port may be taken: the process then runs without probes."""
    try:
        return _start(port, ready)
    except OSError:
        log.warning("health.port_in_use", port=port)
        return None


def _start(port: int, ready: Callable[[], bool]) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/health/live":
                ok = True
            elif self.path in ("/health/ready", "/health/startup"):
                try:
                    ok = ready()
                except Exception:
                    ok = False
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200 if ok else 503)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}' if ok else b'{"status":"unavailable"}')

        def log_message(self, format: str, *args: object) -> None:
            return  # probes every few seconds would flood the logs

    server = _Server(("0.0.0.0", port), Handler)
    threading.Thread(target=server.serve_forever, name="health", daemon=True).start()
    log.info("health.listening", port=port)
    return server
