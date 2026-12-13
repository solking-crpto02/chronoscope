"""In-memory model of one telemetry session.

A session is fed record by record (``Session.feed``) from any source: a live
agent connection, a recording, stdin or the built-in simulator. It keeps

* the agent's ``hello`` metadata,
* every latency sample (compact ``array('I')``) grouped in batches,
* every thread snapshot,
* process and thread names.

All mutation happens under ``Session.lock`` so the web server can read while a
source thread writes. ``version`` increments on every change so views can be
cached.
"""

from __future__ import annotations

import json
import threading
from array import array
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple

from . import PROTOCOL_VERSION

NS = 1_000_000_000

# Thread tuple field indices, as sent by the agent in "snap" records.
F_PID, F_TID, F_STATE, F_PRIO, F_RPRIO, F_POLICY, F_CPU, F_SUTIME, F_BLK, F_BPID, F_BOBJ = range(11)

BLK_NONE, BLK_SYNC, BLK_CONNECT, BLK_CHANNEL, BLK_JOIN = range(5)

# How the UI groups kernel thread states.
STATE_CATEGORY = {
    "RUNNING": "run",
    "READY": "ready",
    "MUTEX": "lock",
    "SEM": "lock",
    "CONDVAR": "wait",
    "JOIN": "wait",
    "SEND": "ipc",
    "REPLY": "ipc",
    "RECEIVE": "wait",
    "NANOSLEEP": "wait",
    "SIGWAITINFO": "wait",
    "SIGSUSPEND": "wait",
    "INTR": "wait",
    "STOPPED": "wait",
    "WAITPAGE": "wait",
    "STACK": "wait",
    "WAITTHREAD": "wait",
    # added in QNX 8.0
    "RWLOCK_READ": "lock",
    "RWLOCK_WRITE": "lock",
    "MQ_SEND": "wait",
    "MQ_RECEIVE": "wait",
    "WAITCTX": "wait",
    "BARRIER": "wait",
    "PIPE": "wait",
    "DEAD": "wait",
}


def state_category(state: str) -> str:
    return STATE_CATEGORY.get(state, "wait")


ThreadKey = Tuple[int, int]


@dataclass
class LatencyBatch:
    t: int              # ns since agent start, end of the batch
    start: int          # index of first sample in Session.samples
    count: int
    missed: int
    dropped: int
    lo: int = 0
    hi: int = 0


@dataclass
class Snapshot:
    t: int
    cost_ns: int
    idle: Tuple[int, ...]
    threads: Dict[ThreadKey, tuple]


@dataclass
class Session:
    max_snapshots: int = 0           # 0 = unlimited (files); live sources cap it
    hello: Optional[dict] = None
    procs: Dict[int, str] = field(default_factory=dict)
    tnames: Dict[ThreadKey, str] = field(default_factory=dict)
    batches: List[LatencyBatch] = field(default_factory=list)
    samples: array = field(default_factory=lambda: array("I"))
    snaps: List[Snapshot] = field(default_factory=list)
    ended: bool = False
    errors: int = 0
    version: int = 0
    source_label: str = ""
    raw: Optional[List[str]] = None  # raw lines kept for export (bounded)

    def __post_init__(self) -> None:
        self.lock = threading.RLock()
        self._trim_base = 0  # samples removed from the front so far
        if self.raw is None:
            self.raw = []

    # ------------------------------------------------------------- ingest --
    def feed_line(self, line: str) -> bool:
        line = line.strip()
        if not line:
            return False
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            with self.lock:
                self.errors += 1
            return False
        if not isinstance(rec, dict):
            with self.lock:
                self.errors += 1
            return False
        ok = self.feed(rec)
        if ok and self.raw is not None and len(self.raw) < 200_000:
            self.raw.append(line)
        return ok

    def feed_lines(self, lines: Iterable[str]) -> int:
        n = 0
        for line in lines:
            if self.feed_line(line):
                n += 1
        return n

    def feed(self, rec: dict) -> bool:
        kind = rec.get("type")
        with self.lock:
            try:
                if kind == "hello":
                    self._on_hello(rec)
                elif kind == "lat":
                    self._on_lat(rec)
                elif kind == "snap":
                    self._on_snap(rec)
                elif kind == "names":
                    self._on_names(rec)
                elif kind == "bye":
                    self.ended = True
                else:
                    self.errors += 1
                    return False
            except (KeyError, TypeError, ValueError, IndexError):
                self.errors += 1
                return False
            self.version += 1
            return True

    def _on_hello(self, rec: dict) -> None:
        if int(rec.get("v", 1)) > PROTOCOL_VERSION:
            # Newer agent: keep going, unknown fields are ignored.
            rec = dict(rec, _newer_protocol=True)
        if self.hello is not None and rec.get("t0_ns") != self.hello.get("t0_ns"):
            # A different agent run: start a fresh session.
            self._reset_data()
        self.hello = rec

    def _reset_data(self) -> None:
        self.procs.clear()
        self.tnames.clear()
        self.batches.clear()
        self.samples = array("I")
        self.snaps.clear()
        self._trim_base = 0
        self.ended = False

    def _on_lat(self, rec: dict) -> None:
        s = rec["s"]
        start = len(self.samples) + self._trim_base
        self.samples.extend(int(x) for x in s)
        lo = min(s) if s else 0
        hi = max(s) if s else 0
        self.batches.append(LatencyBatch(int(rec["t"]), start, len(s),
                                         int(rec.get("missed", 0)),
                                         int(rec.get("dropped", 0)), lo, hi))

    def _on_names(self, rec: dict) -> None:
        for pid, tid, name in rec["n"]:
            if int(tid) == 0:
                self.procs[int(pid)] = str(name)
            else:
                self.tnames[(int(pid), int(tid))] = str(name)

    def _on_snap(self, rec: dict) -> None:
        th = {}
        for t in rec.get("th") or []:
            th[(int(t[F_PID]), int(t[F_TID]))] = tuple(t)
        self.snaps.append(Snapshot(int(rec["t"]), int(rec.get("cost_ns", 0)),
                                   tuple(int(x) for x in rec.get("idle", [])), th))
        if self.max_snapshots and len(self.snaps) > self.max_snapshots:
            self._trim()

    def _trim(self) -> None:
        """Drop the oldest quarter of history (live sessions only)."""
        cut = max(1, len(self.snaps) // 4)
        t_cut = self.snaps[cut].t
        self.snaps = self.snaps[cut:]
        keep = [b for b in self.batches if b.t > t_cut]
        if keep:
            first = keep[0].start - self._trim_base
            del self.samples[:first]
            self._trim_base += first
        else:
            self._trim_base += len(self.samples)
            self.samples = array("I")
        self.batches = keep

    # ------------------------------------------------------------- access --
    def batch_samples(self, b: LatencyBatch) -> array:
        i = b.start - self._trim_base
        return self.samples[i:i + b.count]

    def samples_between(self, t_from: int, t_to: int) -> array:
        """All samples of batches ending in (t_from, t_to]."""
        out = array("I")
        for b in self.batches:
            if t_from < b.t <= t_to:
                out.extend(self.batch_samples(b))
        return out

    def thread_label(self, key: ThreadKey) -> str:
        pid, tid = key
        proc = self.procs.get(pid, f"pid {pid}")
        name = self.tnames.get(key)
        return f"{proc} › {name}" if name else f"{proc} › tid {tid}"

    def thread_name(self, key: ThreadKey) -> str:
        return self.tnames.get(key) or f"tid {key[1]}"

    def proc_name(self, pid: int) -> str:
        return self.procs.get(pid, f"pid {pid}")

    @property
    def duration_ns(self) -> int:
        t1 = max(self.snaps[-1].t if self.snaps else 0,
                 self.batches[-1].t if self.batches else 0)
        t0 = min(self.snaps[0].t if self.snaps else t1,
                 (self.batches[0].t if self.batches else t1))
        return max(0, t1 - t0)

    @property
    def last_t(self) -> int:
        return max(self.snaps[-1].t if self.snaps else 0,
                   self.batches[-1].t if self.batches else 0)

    @property
    def probe_period_ns(self) -> int:
        if self.hello and self.hello.get("probe"):
            return int(self.hello["probe"].get("period_ns", 1_000_000))
        return 1_000_000

    @property
    def probe_priority(self) -> int:
        if self.hello and self.hello.get("probe"):
            return int(self.hello["probe"].get("priority", 0))
        return 0

    @property
    def ncpu(self) -> int:
        if self.hello:
            return int(self.hello.get("ncpu", 1))
        return max((len(s.idle) for s in self.snaps), default=1)


def load_file(path: str) -> Session:
    s = Session()
    s.source_label = path
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        s.feed_lines(f)
    return s


def load_text(text: str, label: str = "upload") -> Session:
    s = Session()
    s.source_label = label
    s.feed_lines(text.splitlines())
    return s
