"""Deterministic QNX-like workload simulator.

Produces the exact NDJSON stream ``chronoscope-agent`` emits, so the whole
host app (UI, reports, CI checks) can be explored and tested without QNX
hardware. Data it produces is always labelled as simulated (``"simulated":
true`` in the hello record and a badge in the UI).

The model is a small fixed-priority preemptive scheduler for one CPU (CPU 0,
where the demo threads and the probe are pinned) with 1 ms resolution. It
implements the QNX semantics the analyzer reasons about:

* FIFO scheduling by priority,
* mutexes with PTHREAD_PRIO_NONE or PTHREAD_PRIO_INHERIT,
* synchronous message passing (MsgSend/MsgReceive/MsgReply) where the
  receiving thread inherits the client's priority unless the channel has
  _NTO_CHF_FIXED_PRIORITY,
* a latency probe at priority 60 that is delayed by anything above it.

Background processes (procnto, io-sock, devb, slogger2, ...) run on the other
CPUs with seeded random activity.
"""

from __future__ import annotations

import json
import math
import random
from dataclasses import dataclass, field
from typing import Callable, Dict, Generator, Iterator, List, Optional, Tuple

MS = 1_000_000
S = 1_000_000_000

SCENARIOS = {
    "showcase": "Robot controller: healthy start, then a CPU-heavy interrupt storm and an "
                "unbounded priority inversion (default demo)",
    "healthy": "Well-behaved robot controller: priority inheritance on, no overload",
    "inversion": "Unbounded priority inversion on a PTHREAD_PRIO_NONE mutex",
    "inherit": "Same workload with PTHREAD_PRIO_INHERIT: bounded by kernel boosting",
    "msgpass": "QNX message passing with priority inheritance (server boosted)",
    "msgpass-fixed": "Server channel with _NTO_CHF_FIXED_PRIORITY: client stalls",
    "hog": "Priority-62 thread burns 50% of CPU 0, delaying the probe",
}

PROBE_PRIO = 60


# --------------------------------------------------------------- kernel ----

class Mutex:
    _next_addr = 0x8049a40

    def __init__(self, inherit: bool):
        self.inherit = inherit
        self.owner: Optional["Task"] = None
        self.waiters: List["Task"] = []
        self.addr = Mutex._next_addr
        Mutex._next_addr += 0x40


class Channel:
    def __init__(self, fixed: bool, chid: int = 1):
        self.fixed = fixed
        self.chid = chid
        self.receivers: List["Task"] = []
        self.senders: List["Task"] = []
        self.servers: List["Task"] = []


Script = Generator[tuple, None, None]


@dataclass
class Task:
    pid: int
    tid: int
    name: str
    base: int
    script_fn: Callable[["Task"], Script]
    policy: str = "FIFO"
    prio: int = 0
    state: str = "READY"
    blk: Tuple[int, int, int] = (0, 0, 0)
    remaining: int = 0          # ms left of the current 'run'
    wake_at: int = 0
    client: Optional["Task"] = None
    server_pid: int = 0
    sutime: int = 0
    script: Optional[Script] = None
    held: List[Mutex] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.prio = self.base
        self.script = self.script_fn(self)


class Kernel:
    """1 ms-resolution fixed-priority scheduler for a single CPU."""

    def __init__(self, rng: Optional[random.Random] = None) -> None:
        self.rng = rng or random.Random(1)
        self.tasks: List[Task] = []
        self.now = 0  # ms
        self.running: Optional[Task] = None

    def add(self, t: Task) -> Task:
        self.tasks.append(t)
        return t

    # -- priority inheritance helpers
    def _recompute_mutex_prio(self, t: Task) -> None:
        p = t.base
        if t.client is not None and t.server_pid and t.prio > p:
            p = t.prio  # keep message-passing boost while serving
        for m in t.held:
            if m.inherit and m.waiters:
                p = max(p, max(w.prio for w in m.waiters))
        t.prio = p

    # -- actions; return True if the task can keep running this tick
    def _do(self, t: Task, act: tuple) -> bool:
        kind = act[0]
        if kind in ("run", "sleep"):
            # ("run", ms) or ("run", lo_ms, hi_ms) for seeded jitter
            ms = int(act[1]) if len(act) == 2 else self.rng.randint(int(act[1]), int(act[2]))
            if kind == "run":
                t.remaining = max(1, ms)
                return True
            t.state = "NANOSLEEP"
            t.blk = (0, 0, 0)
            t.wake_at = self.now + max(1, ms)
            return False
        if kind == "lock":
            m: Mutex = act[1]
            if m.owner is None:
                m.owner = t
                t.held.append(m)
                return True
            t.state = "MUTEX"
            t.blk = (1, 0, m.addr)
            m.waiters.append(t)
            if m.inherit:
                self._recompute_mutex_prio(m.owner)
            return False
        if kind == "unlock":
            m = act[1]
            if m in t.held:
                t.held.remove(m)
            m.owner = None
            if m.waiters:
                m.waiters.sort(key=lambda w: -w.prio)
                w = m.waiters.pop(0)
                m.owner = w
                w.held.append(m)
                w.state = "READY"
                w.blk = (0, 0, 0)
                self._recompute_mutex_prio(w)
            self._recompute_mutex_prio(t)
            return True
        if kind == "receive":
            ch: Channel = act[1]
            if t not in ch.servers:
                ch.servers.append(t)
            if ch.senders:
                ch.senders.sort(key=lambda c: -c.prio)
                c = ch.senders.pop(0)
                self._accept(t, c, ch)
                return True
            if t not in ch.servers:
                ch.servers.append(t)
            t.state = "RECEIVE"
            t.blk = (3, 0, ch.chid)
            if t.client is None and not ch.fixed:
                t.prio = t.base
            ch.receivers.append(t)
            return False
        if kind == "send":
            ch = act[1]
            server_pid = act[2]
            t.server_pid = server_pid
            if ch.receivers:
                s = ch.receivers.pop(0)
                s.state = "READY"
                s.blk = (0, 0, 0)
                self._accept(s, t, ch)
            else:
                t.state = "SEND"
                t.blk = (2, server_pid, ch.chid)
                ch.senders.append(t)
                if not ch.fixed:
                    # QNX boosts the channel's busy server threads to the
                    # priority of the highest blocked client.
                    for srv in ch.servers:
                        if srv.prio < t.prio and srv.state in ("READY", "RUNNING"):
                            srv.prio = t.prio
            return False
        if kind == "reply":
            c = t.client
            if c is not None:
                c.state = "READY"
                c.blk = (0, 0, 0)
            t.client = None
            t.server_pid = 0
            if not act[1].fixed:
                t.prio = t.base
                self._recompute_mutex_prio(t)
            return True
        raise ValueError(kind)

    def _accept(self, server: Task, client: Task, ch: Channel) -> None:
        server.client = client
        server.server_pid = server.pid
        client.state = "REPLY"
        client.blk = (2, server.pid, ch.chid)
        if not ch.fixed and client.prio > server.prio:
            server.prio = client.prio  # QNX: receiver runs at the sender's priority

    def _advance(self, t: Task) -> bool:
        """Step a task's script until it has CPU work or blocks."""
        for _ in range(64):
            if t.remaining > 0:
                return True
            try:
                act = next(t.script)
            except StopIteration:
                t.state = "DEAD"
                return False
            if not self._do(t, act):
                return False
        return True

    def tick(self) -> Optional[Task]:
        """Run one millisecond. Returns the task that ran (or None = idle)."""
        for t in self.tasks:
            if t.state == "NANOSLEEP" and t.wake_at <= self.now:
                t.state = "READY"
        for _ in range(16):
            ready = [t for t in self.tasks if t.state in ("READY", "RUNNING")]
            if not ready:
                chosen = None
                break
            top = max(t.prio for t in ready)
            cands = [t for t in ready if t.prio == top]
            # FIFO: the running thread keeps the CPU against equal priority
            chosen = self.running if self.running in cands else cands[0]
            if self._advance(chosen):
                break
        else:
            chosen = None
        for t in self.tasks:
            if t.state == "RUNNING" and t is not chosen:
                t.state = "READY"
        if chosen is not None:
            chosen.state = "RUNNING"
            chosen.remaining -= 1
            chosen.sutime += MS
        self.running = chosen
        self.now += 1
        return chosen


# ---------------------------------------------------------- workloads -------

def _loop(*acts: tuple, start_delay: int = 0) -> Callable[[Task], Script]:
    def fn(_t: Task) -> Script:
        if start_delay:
            yield ("sleep", start_delay)
        while True:
            for a in acts:
                yield a
    return fn


@dataclass
class Workload:
    kernel: Kernel
    rng: random.Random
    hog_windows: List[Tuple[int, int]] = field(default_factory=list)  # ms ranges


def build(scenario: str, seed: int = 7) -> Workload:
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown scenario {scenario!r}; choose from {', '.join(SCENARIOS)}")
    rng = random.Random(seed)
    k = Kernel(random.Random(seed * 7 + 3))
    w = Workload(k, rng)
    app = 53260

    if scenario in ("healthy", "inversion", "inherit", "showcase", "hog"):
        m = Mutex(inherit=scenario in ("healthy", "inherit", "hog"))
        heavy = scenario in ("inversion", "inherit", "showcase")
        k.add(Task(app, 1, "main", 10, _loop(("sleep", 1000))))
        k.add(Task(app, 2, "logger-low", 10,
                   _loop(("lock", m), ("run", 12, 17) if heavy else ("run", 1, 3),
                         ("unlock", m), ("sleep", 3, 7) if heavy else ("sleep", 30, 50))))
        k.add(Task(app, 3, "control-high", 50,
                   _loop(("lock", m), ("run", 1), ("unlock", m), ("sleep", 8, 10))))
        if heavy:
            mid = _loop(("run", 180, 230), ("sleep", 250, 350))
        else:
            mid = _loop(("run", 10, 14), ("sleep", 80, 95))
        if scenario == "showcase":
            # planner only goes heavy after 25 s
            def mid_fn(t: Task) -> Script:
                while True:
                    if k.now % 60_000 < 28_000:
                        yield ("run", 10, 14)
                        yield ("sleep", 80, 95)
                    else:
                        yield ("run", 180, 230)
                        yield ("sleep", 250, 350)
            mid = mid_fn
        k.add(Task(app, 4, "planner-mid", 30, mid))

    if scenario in ("msgpass", "msgpass-fixed"):
        srv = 61450
        ch = Channel(fixed=scenario == "msgpass-fixed")
        k.add(Task(srv, 1, "main", 10, _loop(("sleep", 1000))))
        k.add(Task(srv, 2, "sensor-server", 10,
                   _loop(("receive", ch), ("run", 6, 10), ("reply", ch))))
        k.add(Task(app, 1, "main", 10, _loop(("sleep", 1000))))
        k.add(Task(app, 2, "brake-client", 50,
                   _loop(("send", ch, srv), ("run", 1), ("sleep", 17, 21), start_delay=20)))
        k.add(Task(app, 3, "planner-mid", 30, _loop(("run", 180, 230), ("sleep", 250, 350),
                                                     start_delay=40)))

    if scenario in ("hog", "showcase"):
        storm = 70120

        def hog_fn(t: Task) -> Script:
            while True:
                if scenario == "hog" or _in_windows(k.now, w.hog_windows):
                    yield ("run", 5)
                    yield ("sleep", 5)
                else:
                    yield ("sleep", 50)
        if scenario == "showcase":
            # bursts between 12-20 s of every 60 s cycle
            w.hog_windows = [(12_000 + c * 60_000, 20_000 + c * 60_000) for c in range(200)]
        k.add(Task(storm, 1, "storm-worker", 62, hog_fn))
    return w


def _in_windows(t: int, wins: List[Tuple[int, int]]) -> bool:
    return any(a <= t < b for a, b in wins)


# ---------------------------------------------------- background system ----

BACKGROUND = [
    # pid, process, [(tid, name, prio, policy, typical state, cpu share)]
    (1, "procnto-smp-instr", [(5, "timer", 255, "FIFO", "RECEIVE", 0.002),
                              (6, "kernel-work", 10, "RR", "RECEIVE", 0.001)]),
    (4098, "slogger2", [(1, "main", 10, "RR", "RECEIVE", 0.001)]),
    (8199, "io-sock", [(1, "main", 21, "RR", "RECEIVE", 0.002),
                       (2, "if_rx", 21, "FIFO", "INTR", 0.006),
                       (3, "sock_tx", 21, "RR", "CONDVAR", 0.003)]),
    (12300, "devb-virtio", [(1, "main", 21, "RR", "RECEIVE", 0.001),
                            (2, "blk_io", 21, "RR", "INTR", 0.002)]),
    (16397, "pipe", [(1, "main", 10, "RR", "RECEIVE", 0.0005)]),
    (20494, "devc-pty", [(1, "main", 10, "RR", "RECEIVE", 0.0005)]),
    (24591, "sshd", [(1, "main", 10, "RR", "SIGWAITINFO", 0.0008)]),
    (28688, "ksh", [(1, "main", 10, "RR", "SIGSUSPEND", 0.0)]),
    (32785, "random", [(1, "main", 10, "RR", "RECEIVE", 0.0006)]),
    (36882, "qconn", [(1, "main", 10, "RR", "RECEIVE", 0.0003),
                      (2, "worker", 10, "RR", "CONDVAR", 0.0)]),
]

AGENT_PID = 40961


# ---------------------------------------------------------------- engine ---

class Simulator:
    """Yields agent records in time order (``(t_ns, record_dict)``)."""

    def __init__(self, scenario: str = "showcase", seed: int = 7, ncpu: int = 4,
                 interval_ms: int = 250, period_us: int = 1000):
        self.scenario = scenario
        self.seed = seed
        self.ncpu = ncpu
        self.interval_ms = interval_ms
        self.period_us = period_us
        self.wl = build(scenario, seed)
        self.rng = random.Random(seed * 31 + 1)
        self.t0_ns = 1_000_000_000_000 + seed
        self.idle = [0] * ncpu
        self.bg_sutime: Dict[Tuple[int, int], int] = {}
        self.agent_sutime = {1: 0, 2: 0}

    def hello(self) -> dict:
        return {
            "type": "hello", "v": 1, "agent": "chronoscope-agent", "agent_version": "1.0.0",
            "os": "QNX", "release": "8.0.0", "machine": "x86_64", "host": "qnx-qemu-sim",
            "ncpu": self.ncpu, "cycles_per_sec": 2_400_000_000, "tick_ns": 1_000_000,
            "interval_ns": self.interval_ms * MS, "t0_ns": self.t0_ns,
            "probe": {"enabled": True, "period_ns": self.period_us * 1000,
                      "priority": PROBE_PRIO, "requested_priority": PROBE_PRIO,
                      "policy": "FIFO", "marker_ns": 0, "cpu": 0},
            "pid_filter": 0, "simulated": True, "scenario": self.scenario,
        }

    def _noise_ns(self) -> int:
        r = self.rng.random()
        base = int(self.rng.lognormvariate(math.log(6_500), 0.35))
        if r < 0.0015:
            base += self.rng.randint(30_000, 110_000)   # interrupt / cache miss burst
        elif r < 0.02:
            base += self.rng.randint(4_000, 18_000)
        return base

    def names(self, t: int, first: bool) -> Optional[dict]:
        if not first:
            return None
        n = []
        for pid, proc, threads in BACKGROUND:
            n.append([pid, 0, proc])
            for tid, name, *_ in threads:
                n.append([pid, tid, name])
        n.append([AGENT_PID, 0, "chronoscope-agent"])
        n.append([AGENT_PID, 1, "sampler"])
        n.append([AGENT_PID, 2, "cs-probe"])
        procs = {
            53260: "robot-ctl", 61450: "sensor-srv", 70120: "isr-storm-sim",
        }
        seen = set()
        for task in self.wl.kernel.tasks:
            if task.pid not in seen:
                seen.add(task.pid)
                n.append([task.pid, 0, procs.get(task.pid, f"app-{task.pid}")])
            n.append([task.pid, task.tid, task.name])
        for c in range(self.ncpu):
            n.append([1, c + 1, f"idle-{c}"])
        return {"type": "names", "t": t, "n": n}

    def records(self, duration_s: Optional[float] = None) -> Iterator[Tuple[int, dict]]:
        k = self.wl.kernel
        yield 0, self.hello()
        interval = self.interval_ms
        total_ms = int(duration_s * 1000) if duration_s else None
        first = True
        pending_lat: List[int] = []
        busy0 = 0
        hi_remaining = 0
        missed_acc = 0
        while total_ms is None or k.now < total_ms:
            ran = k.tick()
            if ran is not None:
                busy0 += 1
            above = ran is not None and ran.prio > PROBE_PRIO
            # Probe: one deadline per ms. If something above the probe owns the
            # CPU, the probe waits until that burst ends.
            if above:
                hi_remaining += 1
            elif hi_remaining:
                # The probe's deadline fell inside the burst: it wakes once,
                # late by the rest of the burst, and skips the periods it lost.
                pending_lat.append(hi_remaining * MS - self.rng.randint(0, 400_000)
                                   + self._noise_ns())
                missed_acc += max(0, hi_remaining - 1)
                hi_remaining = 0
            else:
                pending_lat.append(self._noise_ns())
            if k.now % interval == 0:
                t = k.now * MS
                yield t, {"type": "lat", "t": t, "missed": missed_acc, "dropped": 0,
                          "s": [max(800, int(x)) for x in pending_lat]}
                pending_lat = []
                missed_acc = 0
                nm = self.names(t, first)
                if nm:
                    yield t, nm
                first = False
                yield t, self._snap(t, busy0)
                busy0 = 0

    def _snap(self, t: int, busy0_ms: int) -> dict:
        k = self.wl.kernel
        rng = self.rng
        dt = self.interval_ms * MS
        th = []
        # CPU idle: CPU0 from the scheduler, others random background load
        loads = [busy0_ms / self.interval_ms] + [
            min(0.95, max(0.01, rng.gauss(0.07, 0.025))) for _ in range(self.ncpu - 1)]
        for c, load in enumerate(loads):
            self.idle[c] += int(dt * (1 - min(1.0, load)))
            th.append([1, c + 1, "RUNNING" if load < 0.5 else "READY", 0, 0, "FIFO", c,
                       self.idle[c], 0, 0, 0])
        for pid, _proc, threads in BACKGROUND:
            for tid, _name, prio, pol, st, share in threads:
                key = (pid, tid)
                inc = int(dt * share * rng.uniform(0.3, 1.7))
                self.bg_sutime[key] = self.bg_sutime.get(key, 0) + inc
                state = st
                if share > 0.001 and rng.random() < share * 40:
                    state = "RUNNING" if rng.random() < 0.5 else "READY"
                cpu = rng.randint(1, self.ncpu - 1) if self.ncpu > 1 else 0
                blk = (3, 0, 1) if state == "RECEIVE" else (0, 0, 0)
                th.append([pid, tid, state, prio, prio, pol, cpu, self.bg_sutime[key],
                           blk[0], blk[1], blk[2]])
        # the agent itself
        self.agent_sutime[1] += int(dt * 0.004)
        self.agent_sutime[2] += int(dt * 0.006)
        th.append([AGENT_PID, 1, "RUNNING", 10, 10, "RR", 1, self.agent_sutime[1], 0, 0, 0])
        th.append([AGENT_PID, 2, "RECEIVE", PROBE_PRIO, PROBE_PRIO, "FIFO", 0,
                   self.agent_sutime[2], 3, 0, 2])
        for task in k.tasks:
            kind, bpid, bobj = task.blk
            th.append([task.pid, task.tid, task.state, task.prio, task.base, task.policy, 0,
                       task.sutime, kind, bpid, bobj])
        return {"type": "snap", "t": t, "cost_ns": int(rng.gauss(310_000, 40_000)),
                "nthreads": len(th),
                "idle": list(self.idle), "th": th}


def generate(scenario: str = "showcase", duration_s: float = 60.0, seed: int = 7) -> List[str]:
    sim = Simulator(scenario, seed)
    lines = [json.dumps(rec, separators=(",", ":")) for _, rec in sim.records(duration_s)]
    lines.append(json.dumps({"type": "bye", "t": int(duration_s * S)}))
    return lines
