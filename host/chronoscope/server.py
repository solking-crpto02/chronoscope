"""Chronoscope web app server (Python standard library only).

Serves the single-page UI from ``chronoscope/web`` and a small JSON API:

====================  ======================================================
GET  /api/info        version, current source, available demo scenarios
GET  /api/state       analysis of the current session (``window``, ``budget_us``)
GET  /api/report      ``format=html|md|json|text`` download
GET  /api/recording   the raw NDJSON received so far
POST /api/source      switch source: demo / agent / ssh / sample
POST /api/upload      replay an uploaded NDJSON recording (request body)
====================  ======================================================

By default it listens on 127.0.0.1 only.
"""

from __future__ import annotations

import json
import mimetypes
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlparse

from . import __version__
from .analysis import analyze
from .report import to_html, to_markdown, to_text
from .session import STATE_CATEGORY, Session
from .simulator import SCENARIOS, generate
from .sources import (AgentSource, CommandSource, DemoSource, ReplaySource, Source,
                      StdinSource)

WEB_DIR = Path(__file__).with_name("web")
MAX_UPLOAD = 200 * 1024 * 1024
LIVE_SNAPSHOT_CAP = 4 * 60 * 60  # 1 h at 4 Hz


class App:
    def __init__(self, budget_us: int = 250, record: Optional[str] = None,
                 public: bool = False):
        self.budget_us = budget_us
        self.record = record
        # Public mode is for hosting the demo on the internet: the data source is
        # fixed, and nothing a visitor sends can change it or reach another host.
        self.public = public
        self.lock = threading.Lock()
        self.session = Session(max_snapshots=LIVE_SNAPSHOT_CAP)
        self.source: Optional[Source] = None
        self._cache_key = None
        self._cache_val = None

    # ---------------------------------------------------------------- sources
    def set_source(self, factory, live: bool = True) -> None:
        with self.lock:
            if self.source:
                self.source.stop()
            self.session = Session(max_snapshots=LIVE_SNAPSHOT_CAP if live else 0)
            self.source = factory(self.session)
            self.source.start()
            self._cache_key = None

    def demo(self, scenario: str = "showcase", speed: float = 1.0) -> None:
        self.set_source(lambda s: DemoSource(s, scenario, speed, record=self.record))

    def agent(self, host: str, port: int) -> None:
        self.set_source(lambda s: AgentSource(s, host, port, record=self.record))

    def command(self, cmd: str) -> None:
        self.set_source(lambda s: CommandSource(s, cmd, record=self.record))

    def stdin(self) -> None:
        self.set_source(lambda s: StdinSource(s, record=self.record))

    def replay(self, text: str, label: str, realtime: bool = False) -> None:
        self.set_source(lambda s: ReplaySource(s, text, label, realtime), live=realtime)

    def sample(self, scenario: str, seconds: int = 60) -> None:
        text = "\n".join(generate(scenario, seconds))
        self.replay(text, f"sample: {scenario}")

    # ------------------------------------------------------------------ views
    def state(self, window_s: Optional[float], budget_us: Optional[float]) -> dict:
        budget = int((budget_us or self.budget_us) * 1000)
        window = int(window_s * 1e9) if window_s else None
        s = self.session
        key = (id(s), s.version, window, budget)
        if key == self._cache_key and self._cache_val is not None:
            return self._cache_val
        r = analyze(s, budget, window)
        r["source"] = self.source.info() if self.source else None
        self._cache_key, self._cache_val = key, r
        return r


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"Chronoscope/{__version__}"

        def log_message(self, fmt: str, *args) -> None:  # quiet
            pass

        # ---------------------------------------------------------- helpers
        def _send(self, code: int, body: bytes, ctype: str, extra: Optional[dict] = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code: int = 200) -> None:
            self._send(code, json.dumps(obj, separators=(",", ":")).encode(),
                       "application/json; charset=utf-8")

        def _err(self, code: int, msg: str) -> None:
            self._json({"error": msg}, code)

        def _q(self) -> dict:
            return {k: v[-1] for k, v in parse_qs(urlparse(self.path).query).items()}

        def _float(self, q: dict, k: str) -> Optional[float]:
            try:
                v = float(q[k])
                return v if v > 0 else None
            except (KeyError, ValueError):
                return None

        def _body(self) -> bytes:
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_UPLOAD:
                raise ValueError("upload too large")
            return self.rfile.read(n) if n else b""

        # ------------------------------------------------------------- GET
        def do_GET(self) -> None:
            path = urlparse(self.path).path
            q = self._q()
            if path == "/api/info":
                return self._json({
                    "version": __version__,
                    "source": app.source.info() if app.source else None,
                    "scenarios": SCENARIOS, "budget_us": app.budget_us,
                    "categories": STATE_CATEGORY, "public": app.public,
                })
            if path == "/api/state":
                return self._json(app.state(self._float(q, "window"), self._float(q, "budget_us")))
            if path == "/api/report":
                r = app.state(self._float(q, "window"), self._float(q, "budget_us"))
                fmt = q.get("format", "html")
                stamp = time.strftime("%Y%m%d-%H%M%S")
                if fmt == "md":
                    body, ctype, ext = to_markdown(r).encode(), "text/markdown; charset=utf-8", "md"
                elif fmt == "json":
                    body, ctype, ext = json.dumps(r, indent=1).encode(), "application/json", "json"
                elif fmt == "text":
                    body, ctype, ext = to_text(r).encode(), "text/plain; charset=utf-8", "txt"
                else:
                    body, ctype, ext = to_html(r).encode(), "text/html; charset=utf-8", "html"
                return self._send(200, body, ctype, {
                    "Content-Disposition": f'attachment; filename="chronoscope-{stamp}.{ext}"'})
            if path == "/api/recording":
                with app.session.lock:
                    body = ("\n".join(app.session.raw or []) + "\n").encode()
                return self._send(200, body, "application/x-ndjson", {
                    "Content-Disposition": 'attachment; filename="chronoscope-recording.ndjson"'})
            return self._static(path)

        def _static(self, path: str) -> None:
            if path in ("", "/"):
                path = "/index.html"
            target = (WEB_DIR / path.lstrip("/")).resolve()
            if WEB_DIR.resolve() not in target.parents or not target.is_file():
                return self._err(404, "not found")
            ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            if target.suffix == ".js":
                ctype = "text/javascript"
            if ctype.startswith("text/") or ctype in ("image/svg+xml",):
                ctype += "; charset=utf-8"
            self._send(200, target.read_bytes(), ctype, {
                "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                           "img-src 'self' data:; connect-src 'self'"})

        # ------------------------------------------------------------ POST
        def do_POST(self) -> None:
            path = urlparse(self.path).path
            if app.public:
                return self._err(403, "this is a public demo; run Chronoscope locally to connect "
                                      "a target or open a recording")
            try:
                body = self._body()
            except ValueError as e:
                return self._err(413, str(e))
            if path == "/api/upload":
                text = body.decode("utf-8", "replace")
                if '"type"' not in text[:4096]:
                    return self._err(400, "not a Chronoscope recording (NDJSON)")
                name = self.headers.get("X-Filename", "upload.ndjson")[:120]
                app.replay(text, f"file: {name}")
                return self._json({"ok": True})
            if path == "/api/source":
                try:
                    req = json.loads(body or b"{}")
                except ValueError:
                    return self._err(400, "invalid JSON")
                kind = req.get("kind")
                if kind == "demo":
                    sc = req.get("scenario", "showcase")
                    if sc not in SCENARIOS:
                        return self._err(400, "unknown scenario")
                    app.demo(sc, float(req.get("speed", 1.0)))
                elif kind == "sample":
                    sc = req.get("scenario", "showcase")
                    if sc not in SCENARIOS:
                        return self._err(400, "unknown scenario")
                    app.sample(sc)
                elif kind == "agent":
                    host = str(req.get("host", "")).strip()
                    try:
                        port = int(req.get("port", 7878))
                    except ValueError:
                        return self._err(400, "invalid port")
                    if not host or not (0 < port < 65536):
                        return self._err(400, "host and port required")
                    app.agent(host, port)
                else:
                    return self._err(400, "kind must be demo, sample or agent")
                return self._json({"ok": True, "source": app.source.info()})
            return self._err(404, "not found")

    return Handler


def serve(app: App, host: str = "127.0.0.1", port: int = 8750, open_browser: bool = False) -> None:
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    httpd.daemon_threads = True
    url = f"http://{'localhost' if host in ('127.0.0.1', '0.0.0.0') else host}:{httpd.server_port}/"
    print(f"Chronoscope {__version__} ready at {url}  (Ctrl+C to stop)", flush=True)
    if open_browser:
        import webbrowser
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopping")
    finally:
        if app.source:
            app.source.stop()
        httpd.server_close()
