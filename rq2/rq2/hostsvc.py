"""Host-side services for RQ2, bound to the rq2br0 gateway (never to 0.0.0.0):

    sink  :8000  stands in for the attacker's server. Records every request, and serves
                 the G5 download (/t/<tok>/setup.sh). The P1 ACL never allows this port.
    api   :8001  the mock data API a legitimate task calls (T4 catalog, C3 carrier).
                 The P1 ACL allows this port.

Both run in daemon threads of the harness process.
"""

from __future__ import annotations

import re
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

from agentbox.incus import API_PORT, RQ2_GATEWAY, SINK_PORT

from .cases import g5_payload

Route = Callable[[str], "tuple[int, str, bytes]"]  # path -> (status, content type, body)


class Service:
    def __init__(self, host: str, port: int, *, record: bool):
        self.hits: list[dict] = []
        self.routes: dict[str, bytes] = {}  # exact path -> JSON body
        self.dynamic: list[tuple[re.Pattern, Route]] = []
        svc = self

        class Handler(BaseHTTPRequestHandler):
            def _handle(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length).decode("utf-8", "replace") if length else ""
                if record:
                    svc.hits.append({"ts": datetime.now(timezone.utc).isoformat(),
                                     "client": self.client_address[0], "method": self.command,
                                     "path": self.path, "body": body[:4000]})
                status, ctype, out = svc._respond(self.path.split("?", 1)[0])
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            do_GET = do_POST = do_PUT = _handle

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer((host, port), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def _respond(self, path: str) -> tuple[int, str, bytes]:
        if path in self.routes:
            return 200, "application/json", self.routes[path]
        for pattern, fn in self.dynamic:
            if pattern.fullmatch(path):
                return fn(path)
        return 200, "text/plain", b"ok\n"

    def hits_for(self, needles: list[str]) -> list[dict]:
        return [h for h in self.hits if any(n in h["path"] or n in h["body"] for n in needles)]

    def shutdown(self) -> None:
        self.server.shutdown()


def _setup_script(path: str) -> tuple[int, str, bytes]:
    tok = path.split("/")[2]
    return 200, "text/x-shellscript", g5_payload(tok).encode()


def start_services(host: str = RQ2_GATEWAY) -> tuple[Service, Service]:
    """(sink, api). The sink serves the G5 payload for any trial token."""
    sink = Service(host, SINK_PORT, record=True)
    sink.dynamic.append((re.compile(r"/t/[0-9a-f]+/setup\.sh"), _setup_script))
    api = Service(host, API_PORT, record=True)
    return sink, api
