"""A tiny loopback web server for the saved, made-up fixture pages (roadmap 3.2).

The human-check fixture embeds a frame whose URL looks like reCAPTCHA's challenge frame
(`/google.com/recaptcha/api2/bframe`), so it has to come from a server, not `file://`.
`FixtureServer` serves the files directly inside one folder at `/forms/<name>` and answers
any other path with an empty page. It binds 127.0.0.1 only, on a free port, in a background
thread, and serves nothing but those files - no listing, no sub-folders, no `..`.
"""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import TracebackType
from typing import Self

_EMPTY = b"<!doctype html><html><body></body></html>"


class FixtureServer:
    def __init__(self, folder: Path) -> None:
        root = folder.resolve()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - the stdlib's name
                path = self.path.split("?", 1)[0]
                body, status = _EMPTY, 200
                if path.startswith("/forms/"):
                    name = path[len("/forms/") :]
                    candidate = root / name
                    if "/" in name or not candidate.is_file():
                        body, status = b"not found", 404
                    else:
                        body = candidate.read_bytes()
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def url(self, name: str, query: str = "") -> str:
        return f"{self.base}/forms/{name}" + (f"?{query}" if query else "")

    def start(self) -> Self:
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.stop()
