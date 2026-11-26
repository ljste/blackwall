"""Serve a packaged plugin and timestamp its simulator bridge traffic locally."""
import json
import mimetypes
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from functools import partial
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from secrets import token_hex
from threading import Lock, Thread
from time import monotonic_ns
from typing import Any
from urllib.parse import quote, unquote, urlsplit

from .package import Plugin
from .scenario import Fault, Scenario


class Trace:
    def __init__(self) -> None:
        self.origin = monotonic_ns()
        self.lock = Lock()
        self.events: list[dict[str, Any]] = []
        self.pending: Fault | None = None

    def now(self) -> float:
        return round((monotonic_ns() - self.origin) / 1e6, 2)

    def arm(self, fault: Fault | None) -> None:
        with self.lock:
            self.pending = fault

    def record(self, event: dict[str, Any]) -> dict | None:
        with self.lock:
            self.events.append({**event, "ms": self.now()})
            if event.get("kind") == "request" and self.pending and self.pending.method == event.get("method"):
                fault, self.pending = self.pending, None
                return asdict(fault)
        return None

    def snapshot(self) -> list[dict]:
        with self.lock:
            return self.events.copy()


class Host(BaseHTTPRequestHandler):
    def __init__(
        self, *args: Any, assets: dict[str, bytes], trace: Trace, endpoint: str, **kwargs: Any
    ) -> None:
        self.assets, self.trace, self.endpoint = assets, trace, endpoint
        super().__init__(*args, **kwargs)

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def send_bytes(self, content: bytes, mime: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self) -> None:
        path = unquote(urlsplit(self.path).path).removeprefix("/")
        if path not in self.assets:
            self.send_error(404)
            return
        self.send_bytes(self.assets[path], mimetypes.guess_type(path)[0] or "application/octet-stream")

    def do_POST(self) -> None:
        if self.path != self.endpoint:
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 65536:
                raise ValueError("Invalid event length")
            event = json.loads(self.rfile.read(length))
            if not isinstance(event, dict) or not isinstance(event.get("kind"), str):
                raise TypeError("Invalid event")
        except (TypeError, ValueError):
            self.send_error(400)
            return
        self.send_bytes(json.dumps(self.trace.record(event)).encode(), "application/json")


@contextmanager
def serve(plugin: Plugin, scenario: Scenario, trace: Trace, fixture: Path | None) -> Iterator[str]:
    prefix = "__blackwall_" + token_hex(16)
    endpoint = "/" + prefix + "/event"
    words = sorted({word for word in (scenario.ready_text, *(s.expect_text for s in scenario.steps)) if word})
    assets = dict(plugin.assets)
    assets[prefix + "/bridge.js"] = Path(__file__).with_name("bridge.js").read_bytes()
    scripts = f'<script src="/{prefix}/bridge.js" data-endpoint="{endpoint}" data-words="{escape(json.dumps(words), quote=True)}"></script>'
    if fixture:
        assets[prefix + "/fixture.js"] = fixture.read_bytes()
        scripts += f'<script src="/{prefix}/fixture.js"></script>'
    page = assets[plugin.entry].decode("utf-8")
    head = re.search(r"<head(?:\s[^>]*)?>", page, re.IGNORECASE)
    position = head.end() if head else 0
    assets[plugin.entry] = (page[:position] + scripts + page[position:]).encode()
    handler = partial(Host, assets=assets, trace=trace, endpoint=endpoint)
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/{quote(plugin.entry)}"
        finally:
            server.shutdown()
            worker.join()
