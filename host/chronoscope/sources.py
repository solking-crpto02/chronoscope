"""Data sources that feed a :class:`Session` from a background thread.

* ``AgentSource``  – TCP connection to ``chronoscope-agent --port N`` on the
  QNX target (reconnects automatically).
* ``CommandSource`` – runs a command and reads its stdout, e.g.
  ``ssh root@qnx-target chronoscope-agent --stdout``.
* ``StdinSource``  – reads NDJSON from standard input.
* ``DemoSource``   – the built-in simulator, paced in real time.
* ``ReplaySource`` – a recording, loaded at once or paced in real time.
"""

from __future__ import annotations

import io
import shlex
import socket
import subprocess
import sys
import threading
import time
from typing import IO, Iterable, Optional

from .session import Session
from .simulator import Simulator


class Source(threading.Thread):
    kind = "source"

    def __init__(self, session: Session, label: str, record: Optional[str] = None):
        super().__init__(daemon=True, name=f"source-{self.kind}")
        self.session = session
        self.label = label
        self.status = "starting"
        self.message = ""
        self._stop_evt = threading.Event()
        self._rec: Optional[IO[str]] = open(record, "a", encoding="utf-8") if record else None
        session.source_label = label

    def stop(self) -> None:
        self._stop_evt.set()

    @property
    def stopped(self) -> bool:
        return self._stop_evt.is_set()

    def _feed(self, line: str) -> None:
        if self.session.feed_line(line) and self._rec:
            self._rec.write(line.rstrip("\n") + "\n")

    def _feed_stream(self, lines: Iterable[str]) -> None:
        for line in lines:
            if self.stopped:
                break
            self._feed(line)
        if self._rec:
            self._rec.flush()

    def info(self) -> dict:
        return {"kind": self.kind, "label": self.label, "status": self.status,
                "message": self.message}

    def close(self) -> None:
        if self._rec:
            self._rec.close()
            self._rec = None


class AgentSource(Source):
    kind = "agent"

    def __init__(self, session: Session, host: str, port: int = 7878, **kw):
        super().__init__(session, f"{host}:{port}", **kw)
        self.host, self.port = host, int(port)

    def run(self) -> None:
        backoff = 0.5
        while not self.stopped:
            self.status = "connecting"
            try:
                with socket.create_connection((self.host, self.port), timeout=5) as sock:
                    sock.settimeout(2.0)
                    self.status = "live"
                    self.message = ""
                    backoff = 0.5
                    buf = b""
                    while not self.stopped:
                        try:
                            chunk = sock.recv(65536)
                        except socket.timeout:
                            continue
                        if not chunk:
                            break
                        buf += chunk
                        *lines, buf = buf.split(b"\n")
                        for ln in lines:
                            self._feed(ln.decode("utf-8", "replace"))
                self.message = "agent closed the connection"
            except OSError as e:
                self.message = f"cannot reach agent: {e}"
            self.status = "reconnecting"
            self._stop_evt.wait(backoff)
            backoff = min(backoff * 2, 5.0)
        self.status = "stopped"
        self.close()


class CommandSource(Source):
    kind = "command"

    def __init__(self, session: Session, command: str, **kw):
        super().__init__(session, command, **kw)
        self.command = command
        self.proc: Optional[subprocess.Popen] = None

    def run(self) -> None:
        try:
            self.proc = subprocess.Popen(shlex.split(self.command), stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, text=True, bufsize=1)
        except OSError as e:
            self.status, self.message = "error", str(e)
            return
        self.status = "live"
        assert self.proc.stdout is not None
        self._feed_stream(self.proc.stdout)
        if self.proc.poll() is None:
            self.proc.terminate()
        err = self.proc.stderr.read() if self.proc.stderr else ""
        self.status = "ended"
        self.message = err.strip().splitlines()[-1] if err.strip() else "command finished"
        self.session.ended = True
        self.close()

    def stop(self) -> None:
        super().stop()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


class StdinSource(Source):
    kind = "stdin"

    def __init__(self, session: Session, stream: Optional[IO[str]] = None, **kw):
        super().__init__(session, "stdin", **kw)
        self.stream = stream or sys.stdin

    def run(self) -> None:
        self.status = "live"
        self._feed_stream(self.stream)
        self.status = "ended"
        self.session.ended = True
        self.close()


class DemoSource(Source):
    kind = "demo"

    def __init__(self, session: Session, scenario: str = "showcase", speed: float = 1.0,
                 seed: int = 7, **kw):
        super().__init__(session, f"demo: {scenario}", **kw)
        self.scenario = scenario
        self.speed = max(0.1, float(speed))
        self.seed = seed

    def run(self) -> None:
        import json
        self.status = "live"
        sim = Simulator(self.scenario, self.seed)
        start = time.monotonic()
        for t_ns, rec in sim.records(None):
            if self.stopped:
                break
            due = start + t_ns / 1e9 / self.speed
            delay = due - time.monotonic()
            if delay > 0:
                if self._stop_evt.wait(delay):
                    break
            self._feed(json.dumps(rec, separators=(",", ":")))
        self.status = "stopped"
        self.close()


class ReplaySource(Source):
    kind = "replay"

    def __init__(self, session: Session, text: str, label: str, realtime: bool = False, **kw):
        super().__init__(session, label, **kw)
        self.text = text
        self.realtime = realtime

    def run(self) -> None:
        import json
        self.status = "replaying"
        if not self.realtime:
            self._feed_stream(io.StringIO(self.text))
        else:
            start = time.monotonic()
            for line in io.StringIO(self.text):
                if self.stopped:
                    break
                try:
                    t = json.loads(line).get("t", 0) / 1e9
                except ValueError:
                    t = 0
                delay = start + t - time.monotonic()
                if delay > 0 and self._stop_evt.wait(delay):
                    break
                self._feed(line)
        self.status = "ended"
        self.session.ended = True
        self.close()
