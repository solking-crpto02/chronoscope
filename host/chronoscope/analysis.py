"""Analysis engine: statistics and plain-language findings.

``analyze(session, budget_ns, window_ns)`` turns a :class:`Session` into a
JSON-serialisable report used by the web UI, the text/Markdown/HTML reports
and ``chronoscope check``.

Detectors (each produces zero or more findings):

========================  ===================================================
latency-budget            wake-up latency above the budget the user set
missed-deadlines          whole probe periods skipped (overruns)
latency-culprit           threads above the probe's priority that were
                          running whenever latency spiked
priority-inversion        a high-priority thread blocked on a mutex/semaphore
                          while its (lower-priority) holder is preempted by a
                          medium-priority thread: *unbounded* inversion
ipc-inversion             a high-priority client SEND/REPLY-blocked on a QNX
                          server whose thread is preempted - the server is not
                          inheriting the client's priority
priority-boost            the kernel's priority inheritance in action (mutex
                          or message passing); bounded, but shows a low
                          priority thread on a high-priority critical path
starvation                runnable threads that got no CPU for a long time
cpu-hog                   real-time threads using most of a CPU
cpu-saturation            CPUs that are almost never idle
probe-not-realtime        the probe could not run at real-time priority
========================  ===================================================
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from math import sqrt
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .session import (BLK_CONNECT, F_BPID, F_CPU, F_POLICY, F_PID, F_PRIO,
                      F_BOBJ, F_RPRIO, F_STATE, F_SUTIME, F_TID, Session, Snapshot,
                      ThreadKey, state_category)

US = 1_000
MS = 1_000_000
S = 1_000_000_000

SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2, "ok": 3}
RT_POLICIES = ("FIFO", "RR", "SPORADIC")

# Histogram bin edges in microseconds (1-2-5 series, log scale).
HIST_EDGES_US = [0, 1, 2, 5, 10, 20, 50, 100, 200, 500,
                 1_000, 2_000, 5_000, 10_000, 20_000, 50_000, 100_000]


@dataclass
class Finding:
    id: str
    severity: str               # critical | warning | info | ok
    title: str
    summary: str
    evidence: List[str] = field(default_factory=list)
    advice: List[str] = field(default_factory=list)
    threads: List[str] = field(default_factory=list)
    t_start: Optional[float] = None   # seconds
    t_end: Optional[float] = None
    metric: Optional[float] = None

    def to_dict(self) -> dict:
        return asdict(self)


# ------------------------------------------------------------------ helpers --

def fmt_ns(ns: float) -> str:
    """Human-friendly duration: 850 ns, 42.3 µs, 1.20 ms, 2.5 s."""
    if ns < US:
        return f"{ns:.0f} ns"
    if ns < MS:
        v = ns / US
        return f"{v:.1f} µs" if v < 100 else f"{v:.0f} µs"
    if ns < S:
        v = ns / MS
        return f"{v:.2f} ms" if v < 10 else f"{v:.1f} ms"
    return f"{ns / S:.2f} s"


def percentile_sorted(xs: Sequence[int], q: float) -> float:
    if not xs:
        return 0.0
    if q <= 0:
        return float(xs[0])
    if q >= 1:
        return float(xs[-1])
    pos = q * (len(xs) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(xs) - 1)
    frac = pos - lo
    return xs[lo] + (xs[hi] - xs[lo]) * frac


def latency_stats(samples: Iterable[int], budget_ns: int, missed: int = 0) -> dict:
    xs = sorted(samples)
    n = len(xs)
    if n == 0:
        return {"count": 0, "min": 0, "mean": 0, "p50": 0, "p90": 0, "p99": 0,
                "p999": 0, "max": 0, "jitter": 0, "over_budget": 0,
                "over_rate": 0.0, "missed": missed, "budget": budget_ns}
    total = sum(xs)
    mean = total / n
    var = sum((x - mean) ** 2 for x in xs) / n if n > 1 else 0.0
    # count samples above the budget (xs is sorted: bisect)
    lo, hi = 0, n
    while lo < hi:
        mid = (lo + hi) // 2
        if xs[mid] > budget_ns:
            hi = mid
        else:
            lo = mid + 1
    over = n - lo
    return {
        "count": n,
        "min": xs[0],
        "mean": mean,
        "p50": percentile_sorted(xs, 0.50),
        "p90": percentile_sorted(xs, 0.90),
        "p99": percentile_sorted(xs, 0.99),
        "p999": percentile_sorted(xs, 0.999),
        "max": xs[-1],
        "jitter": sqrt(var),
        "over_budget": over,
        "over_rate": over / n,
        "missed": missed,
        "budget": budget_ns,
    }


def histogram(samples: Iterable[int]) -> List[dict]:
    edges = [e * US for e in HIST_EDGES_US]
    counts = [0] * len(edges)
    for x in samples:
        # linear scan is fine: 17 bins, most samples land in the first few
        i = len(edges) - 1
        for j in range(1, len(edges)):
            if x < edges[j]:
                i = j - 1
                break
        counts[i] += 1
    out = []
    for i, c in enumerate(counts):
        lo = HIST_EDGES_US[i]
        hi = HIST_EDGES_US[i + 1] if i + 1 < len(HIST_EDGES_US) else None
        out.append({"lo_us": lo, "hi_us": hi, "count": c})
    return out


def _is_idle_thread(key: ThreadKey, t: tuple, name: str = "") -> bool:
    """procnto's per-CPU idle threads. They run at priority 0 before QNX 8.0 and at
    priority 1 (named idle_cpu_N) on QNX 8.0."""
    return key[0] == 1 and (int(t[F_RPRIO]) == 0 or name.startswith("idle_cpu_"))


_KERNEL_TICK_THREADS = ("clock_cpu_", "ipi_cpu_")


def _is_kernel_tick_thread(key: ThreadKey, name: str) -> bool:
    """procnto's per-CPU clock and inter-processor-interrupt threads (QNX 8.0). They run
    for microseconds on every tick at priority 254-255, so they appear in every spike
    interval without causing it; they are never reported as a latency culprit."""
    return key[0] == 1 and name.startswith(_KERNEL_TICK_THREADS)


# ------------------------------------------------------------------ engine --

class _Analyzer:
    def __init__(self, s: Session, budget_ns: int, window_ns: Optional[int]):
        self.s = s
        self.budget = int(budget_ns)
        t_end = s.last_t
        self.t_end = t_end
        self.t_start = (t_end - window_ns) if window_ns else -1
        self.snaps: List[Snapshot] = [x for x in s.snaps if x.t >= self.t_start]
        self.batches = [b for b in s.batches if b.t > self.t_start]
        self.interval = self._interval()
        self.findings: List[Finding] = []
        self.flagged: Dict[ThreadKey, List[str]] = defaultdict(list)
        self.t0 = (s.hello or {}).get("t0_ns", 0)
        self.probe_prio = s.probe_priority
        self.probe_key = self._find_probe()

    def _idle(self, key: ThreadKey, t: tuple) -> bool:
        return _is_idle_thread(key, t, self.s.tnames.get(key, ""))

    # ---------------------------------------------------------------- utils
    def _interval(self) -> int:
        if self.s.hello and self.s.hello.get("interval_ns"):
            return int(self.s.hello["interval_ns"])
        if len(self.snaps) >= 2:
            return max(1, (self.snaps[-1].t - self.snaps[0].t) // (len(self.snaps) - 1))
        return 250 * MS

    def _find_probe(self) -> Optional[ThreadKey]:
        for key, name in self.s.tnames.items():
            if name == "cs-probe":
                return key
        return None

    def sec(self, t_ns: int) -> float:
        return round(t_ns / S, 3)

    def label(self, key: ThreadKey) -> str:
        return self.s.thread_label(key)

    def flag(self, key: ThreadKey, fid: str) -> None:
        if fid not in self.flagged[key]:
            self.flagged[key].append(fid)

    def cpu_delta(self, i: int, key: ThreadKey) -> float:
        """Fraction of one CPU the thread used between snapshot i-1 and i."""
        if i <= 0:
            return 0.0
        a = self.snaps[i - 1].threads.get(key)
        b = self.snaps[i].threads.get(key)
        if a is None or b is None:
            return 0.0
        dt = self.snaps[i].t - self.snaps[i - 1].t
        if dt <= 0:
            return 0.0
        return max(0.0, (int(b[F_SUTIME]) - int(a[F_SUTIME])) / dt)

    # ------------------------------------------------------------ latency
    def latency(self) -> dict:
        samples = []
        missed = 0
        dropped = 0
        series = []
        for b in self.batches:
            xs = sorted(self.s.batch_samples(b))
            samples.extend(xs)
            missed += b.missed
            dropped += b.dropped
            if xs:
                over = len(xs) - _bisect_right(xs, self.budget)
                series.append([self.sec(b.t), percentile_sorted(xs, .5),
                               percentile_sorted(xs, .99), xs[-1], over + b.missed])
            else:
                series.append([self.sec(b.t), 0, 0, 0, b.missed])
        stats = latency_stats(samples, self.budget, missed)
        stats["dropped"] = dropped
        self.lat_stats = stats
        return {"stats": stats, "histogram": histogram(samples), "series": series,
                "period_ns": self.s.probe_period_ns,
                "probe_priority": self.probe_prio,
                "enabled": bool(self.batches)}

    def detect_latency(self) -> None:
        st = self.lat_stats
        if st["count"] == 0:
            if self.s.hello and not (self.s.hello.get("probe") or {}).get("enabled", True):
                self.findings.append(Finding(
                    "probe-disabled", "info", "Latency probe is off",
                    "The agent ran with --no-probe, so only thread states were analyzed."))
            return
        b = self.budget
        lat_finding = None
        if st["over_budget"] == 0 and st["missed"] == 0:
            self.findings.append(Finding(
                "latency-ok", "ok", "Wake-up latency is within budget",
                f"Worst case {fmt_ns(st['max'])}, 99th percentile {fmt_ns(st['p99'])}, "
                f"against a budget of {fmt_ns(b)} over {st['count']:,} wake-ups.",
                metric=st["max"]))
        elif st["over_budget"]:
            rate = st["over_rate"]
            sev = "critical" if (rate >= 0.001 or st["max"] >= 4 * b or st["missed"]) else "warning"
            f = Finding(
                "latency-budget", sev,
                f"{st['over_budget']:,} wake-ups exceeded the {fmt_ns(b)} budget",
                f"A periodic task at priority {self.probe_prio} would have been late "
                f"{rate * 100:.2f}% of the time. Worst case {fmt_ns(st['max'])}, "
                f"99.9th percentile {fmt_ns(st['p999'])}.",
                evidence=[f"Median {fmt_ns(st['p50'])}, 99th percentile {fmt_ns(st['p99'])}, "
                          f"jitter (std. dev.) {fmt_ns(st['jitter'])}.",
                          f"{st['count']:,} samples at a {fmt_ns(self.s.probe_period_ns)} period."],
                metric=st["max"])
            self._latency_culprits(f)
            self.findings.append(f)
            lat_finding = f
        if st["missed"]:
            m = Finding(
                "missed-deadlines", "critical",
                f"{st['missed']:,} periods were skipped entirely",
                "The probe woke up more than a full period late, so whole deadlines passed "
                "with no chance to run. Any control loop at this priority would have lost cycles.",
                advice=["Find what runs above the probe's priority (see the latency culprit finding) "
                        "and shorten or lower it."],
                metric=st["missed"])
            if lat_finding is None:
                # Every wake-up that did happen was on time, but whole periods were
                # lost: the culprit search belongs on this finding instead.
                m.advice = []
                self._latency_culprits(m)
                if not m.advice:
                    m.advice = ["Find what runs above the probe's priority and shorten or "
                                "lower it."]
            self.findings.append(m)
        if self.s.hello and (self.s.hello.get("probe") or {}).get("enabled") and self.probe_prio == 0:
            self.findings.append(Finding(
                "probe-not-realtime", "warning", "The probe did not run at real-time priority",
                "The agent could not get SCHED_FIFO, so the latency numbers show ordinary "
                "time-sharing behaviour, not what a real-time task would see.",
                advice=["Run chronoscope-agent as root on the QNX target (or grant it "
                        "PROCMGR_AID_PRIORITY)."]))

    def _latency_culprits(self, f: Finding) -> None:
        """Correlate latency spikes with threads above the probe's priority."""
        spike_batches = [b for b in self.batches if b.hi > self.budget or b.missed]
        if not spike_batches or not self.snaps:
            return
        snap_t = [x.t for x in self.snaps]
        culprits: Counter = Counter()
        # CPU share used during spike intervals. Ranking by this rather than by how often a
        # thread was active keeps short periodic kernel threads (procnto's clock_cpu_N and
        # ipi_cpu_N run on every tick at priority 254-255) from outranking the thread that
        # actually held the CPU.
        cpu_used: Dict[ThreadKey, float] = defaultdict(float)
        examined = 0
        for b in spike_batches:
            i = _bisect_left(snap_t, b.t)
            if i >= len(self.snaps) or i == 0:
                continue
            if self.snaps[i].t - b.t > self.interval:
                continue
            examined += 1
            snap = self.snaps[i]
            for key, t in snap.threads.items():
                if (key == self.probe_key or self._idle(key, t)
                        or _is_kernel_tick_thread(key, self.s.tnames.get(key, ""))):
                    continue
                prev = self.snaps[i - 1].threads.get(key)
                peak = max(int(t[F_PRIO]), int(prev[F_PRIO]) if prev else 0)
                share = self.cpu_delta(i, key)
                if peak > self.probe_prio and share > 0.01:
                    culprits[key] += 1
                    cpu_used[key] += share
        if not examined:
            return
        ranked = sorted(culprits, key=lambda k: (cpu_used[k], culprits[k]), reverse=True)
        top = [(k, culprits[k]) for k in ranked[:3]]
        if top and top[0][1] / examined >= 0.5:
            key, n = top[0]
            t = self.snaps[-1].threads.get(key) or next(
                (x.threads[key] for x in reversed(self.snaps) if key in x.threads), None)
            prio = int(t[F_PRIO]) if t else 0
            f.evidence.append(
                f"{self.label(key)} (priority {prio}, above the probe's {self.probe_prio}) "
                f"was consuming CPU during {n} of {examined} spike intervals.")
            f.threads.append(self.label(key))
            self.flag(key, f.id)
            f.advice += [
                f"Everything at or below priority {prio} waits while {self.s.thread_name(key)} runs. "
                "Lower its priority, split its work into shorter bursts, or schedule it with "
                "SCHED_SPORADIC so its CPU use is budgeted.",
                "On a multicore target, keep it away from the CPU your control loop uses with a "
                "runmask (ThreadCtl(_NTO_TCTL_RUNMASK) or `on -C`).",
            ]
            for key2, n2 in top[1:]:
                if n2 / examined >= 0.3:
                    f.evidence.append(f"Also active during spikes: {self.label(key2)} ({n2} times).")
                    self.flag(key2, f.id)
        else:
            tick = (self.s.hello or {}).get("tick_ns") or 0
            f.evidence.append("No thread above the probe's priority was consistently active "
                              "during the spikes.")
            f.advice.append("Likely causes are interrupt handling, a driver running at high priority "
                            "for very short bursts, or the host scheduling a virtual CPU away "
                            "(QEMU/VM). Capture a kernel trace with tracelogger and use "
                            "--marker-us to find the spikes in it.")
            if tick and self.lat_stats["max"] > tick:
                f.advice.append(f"The kernel tick is {fmt_ns(tick)}; check that timers are not "
                                "being rounded to the tick.")

    # --------------------------------------------------------------- threads
    def thread_series(self) -> Dict[ThreadKey, List[Tuple[int, tuple]]]:
        series: Dict[ThreadKey, List[Tuple[int, tuple]]] = defaultdict(list)
        for i, snap in enumerate(self.snaps):
            for key, t in snap.threads.items():
                series[key].append((i, t))
        self.series = series
        return series

    def detect_inversion(self) -> None:
        episodes: Dict[ThreadKey, List[dict]] = defaultdict(list)
        for i in range(1, len(self.snaps)):
            snap = self.snaps[i]
            by_pid: Dict[int, List[Tuple[ThreadKey, tuple]]] = defaultdict(list)
            for key, t in snap.threads.items():
                by_pid[key[0]].append((key, t))
            for key, t in snap.threads.items():
                if t[F_STATE] not in ("MUTEX", "SEM"):
                    continue
                ph = int(t[F_PRIO])
                holders = [(k, x) for k, x in by_pid[key[0]]
                           if k != key and x[F_STATE] == "READY" and int(x[F_PRIO]) < ph]
                if not holders:
                    continue
                lp = max(int(x[F_PRIO]) for _, x in holders)
                mids = [k for k, x in snap.threads.items()
                        if lp < int(x[F_PRIO]) < ph and not self._idle(k, x)
                        and (x[F_STATE] == "RUNNING" or self.cpu_delta(i, k) > 0.2)]
                if mids:
                    episodes[key].append({"i": i, "holders": [k for k, _ in holders],
                                          "mids": mids})
        for hkey, eps in episodes.items():
            self._emit_inversion(hkey, eps, "priority-inversion")

    def detect_ipc_inversion(self) -> None:
        episodes: Dict[ThreadKey, List[dict]] = defaultdict(list)
        # Which channel each thread last waited on in RECEIVE: identifies the
        # server threads behind a client's connection.
        last_rx: Dict[ThreadKey, int] = {}
        for i in range(len(self.snaps)):
            snap = self.snaps[i]
            for key, t in snap.threads.items():
                if t[F_STATE] == "RECEIVE":
                    last_rx[key] = int(t[F_BOBJ])
            if i == 0:
                continue
            for key, t in snap.threads.items():
                if t[F_STATE] not in ("SEND", "REPLY") or int(t[F_BPID]) <= 0:
                    continue
                ph = int(t[F_PRIO])
                spid = int(t[F_BPID])
                chid = int(t[F_BOBJ])
                known = any(k[0] == spid and c == chid for k, c in last_rx.items())
                servers = [(k, x) for k, x in snap.threads.items()
                           if k[0] == spid and x[F_STATE] == "READY" and int(x[F_PRIO]) < ph
                           and k != key and (not known or last_rx.get(k) == chid)]
                if not servers:
                    continue
                lp = max(int(x[F_PRIO]) for _, x in servers)
                mids = [k for k, x in snap.threads.items()
                        if lp < int(x[F_PRIO]) < ph and not self._idle(k, x)
                        and (x[F_STATE] == "RUNNING" or self.cpu_delta(i, k) > 0.2)]
                if mids:
                    episodes[key].append({"i": i, "holders": [k for k, _ in servers],
                                          "mids": mids})
        for hkey, eps in episodes.items():
            self._emit_inversion(hkey, eps, "ipc-inversion")

    def _emit_inversion(self, hkey: ThreadKey, eps: List[dict], fid: str) -> None:
        # group consecutive snapshot indices into episodes
        runs: List[List[dict]] = []
        for e in eps:
            if runs and e["i"] == runs[-1][-1]["i"] + 1:
                runs[-1].append(e)
            else:
                runs.append([e])
        longest = max(len(r) for r in runs) * self.interval
        holders = Counter(k for e in eps for k in e["holders"]).most_common(1)[0][0]
        mid = Counter(k for e in eps for k in e["mids"]).most_common(1)[0][0]
        h = self.series_prio(hkey)
        lprio = self.series_rprio(holders)
        mprio = self.series_prio(mid)
        first = self.snaps[runs[0][0]["i"]].t
        last = self.snaps[runs[-1][-1]["i"]].t
        H, L, M = self.label(hkey), self.label(holders), self.label(mid)
        hn, ln, mn = (self.s.thread_name(hkey), self.s.thread_name(holders),
                      self.s.thread_name(mid))
        if fid == "priority-inversion":
            title = f"Unbounded priority inversion blocks {hn}"
            summary = (f"{hn} (priority {h}) was waiting for a lock held by {ln} (priority "
                       f"{lprio}), but {ln} could not run because {mn} (priority {mprio}) "
                       f"had the CPU. The high-priority thread was effectively running at "
                       f"priority {lprio}.")
            advice = [
                f"Create the shared mutex with PTHREAD_PRIO_INHERIT (the QNX default) so the "
                f"kernel boosts {ln} to {h} while it holds the lock; look for "
                "pthread_mutexattr_setprotocol(..., PTHREAD_PRIO_NONE).",
                f"Or use PTHREAD_PRIO_PROTECT with a ceiling of at least {h}.",
                f"Keep the critical section in {ln} short: copy data out and do slow work "
                "(logging, I/O) after unlocking.",
            ]
        else:
            title = f"{hn} is stuck behind a low-priority QNX server"
            summary = (f"{hn} (priority {h}) sent a message to {self.s.proc_name(holders[0])}, "
                       f"whose thread {ln} (priority {lprio}) was preempted by {mn} "
                       f"(priority {mprio}). The server did not inherit the client's priority, "
                       f"so the client waited on the medium-priority work.")
            advice = [
                "If the server's channel was created with _NTO_CHF_FIXED_PRIORITY, remove that "
                "flag: QNX then runs the receiving thread at the client's priority.",
                f"Or raise the server thread's base priority above {mprio}, or give the "
                "high-priority client its own server thread/channel.",
            ]
        f = Finding(
            fid, "critical", title, summary,
            evidence=[f"Caught in {len(eps)} of {len(self.snaps)} snapshots "
                      f"({len(eps) / max(1, len(self.snaps)) * 100:.0f}% of the time); the longest "
                      f"unbroken stretch was about {fmt_ns(longest)}.",
                      f"Blocked: {H}. Preempted holder: {L}. Interfering: {M}."],
            advice=advice, threads=[H, L, M],
            t_start=self.sec(first), t_end=self.sec(last), metric=longest)
        for k in (hkey, holders, mid):
            self.flag(k, fid)
        self.findings.append(f)

    def series_prio(self, key: ThreadKey) -> int:
        return max((int(t[F_PRIO]) for _, t in self.series.get(key, [])), default=0)

    def series_rprio(self, key: ThreadKey) -> int:
        vals = [int(t[F_RPRIO]) for _, t in self.series.get(key, [])]
        return min(vals) if vals else 0

    def detect_boosts(self) -> None:
        for key, seq in self.series.items():
            boosted = [(i, t) for i, t in seq if int(t[F_PRIO]) > int(t[F_RPRIO])]
            if not boosted or self._idle(key, seq[0][1]):
                continue
            share = len(boosted) / len(seq)
            sources: Counter = Counter()
            kind = Counter()
            for i, t in boosted:
                prio = int(t[F_PRIO])
                snap = self.snaps[i]
                found = False
                for k2, x in snap.threads.items():
                    if k2 == key:
                        continue
                    if (k2[0] == key[0] and x[F_STATE] in ("MUTEX", "SEM")
                            and int(x[F_PRIO]) == prio):
                        sources[k2] += 1
                        kind["mutex"] += 1
                        found = True
                        break
                    if (x[F_STATE] in ("SEND", "REPLY") and int(x[F_BPID]) == key[0]
                            and int(x[F_PRIO]) == prio):
                        sources[k2] += 1
                        kind["ipc"] += 1
                        found = True
                        break
                if not found:
                    kind["unknown"] += 1
            base = int(boosted[0][1][F_RPRIO])
            peak = max(int(t[F_PRIO]) for _, t in boosted)
            name = self.s.thread_name(key)
            src = sources.most_common(1)[0][0] if sources else None
            how = kind.most_common(1)[0][0]
            if how == "ipc":
                mech = "QNX message-passing priority inheritance"
                why = (f"it was serving a message from {self.s.thread_name(src)} "
                       f"({self.s.proc_name(src[0])})" if src else "it was serving a client")
            elif how == "mutex":
                mech = "mutex priority inheritance"
                why = (f"{self.s.thread_name(src)} was waiting for a lock it held"
                       if src else "a higher-priority thread wanted its lock")
            else:
                mech = "priority inheritance"
                why = "a higher-priority thread depended on it"
            sev = "warning" if share >= 0.25 else "info"
            f = Finding(
                "priority-boost", sev,
                f"{name} was boosted from priority {base} to {peak}",
                f"The kernel raised {name} because {why} ({mech}). This keeps the wait bounded, "
                f"but it shows a priority-{base} thread on a priority-{peak} critical path "
                f"({share * 100:.0f}% of samples).",
                evidence=[f"Boosted in {len(boosted)} of {len(seq)} snapshots."],
                advice=([] if sev == "info" else [
                    f"If {name} is routinely on the critical path, give it a base priority close "
                    f"to {peak} or move the shared work out of it."]),
                threads=[self.label(key)] + ([self.label(src)] if src else []),
                t_start=self.sec(self.snaps[boosted[0][0]].t),
                t_end=self.sec(self.snaps[boosted[-1][0]].t),
                metric=share)
            self.flag(key, "priority-boost")
            self.findings.append(f)

    def detect_starvation(self) -> None:
        need = max(4, int(1 * S / self.interval))
        for key, seq in self.series.items():
            run = 0
            best = 0
            best_end = 0
            for j, (i, t) in enumerate(seq):
                if t[F_STATE] == "READY" and self.cpu_delta(i, key) < 0.01:
                    run += 1
                    if run > best:
                        best, best_end = run, i
                else:
                    run = 0
            if best >= need and not self._idle(key, seq[0][1]):
                dur = best * self.interval
                name = self.s.thread_name(key)
                prio = int(seq[-1][1][F_RPRIO])
                self.findings.append(Finding(
                    "starvation", "warning", f"{name} was starved of CPU for {fmt_ns(dur)}",
                    f"{name} (priority {prio}) was ready to run but got no CPU time for about "
                    f"{fmt_ns(dur)} because higher-priority threads kept every CPU busy.",
                    advice=["Reduce the load above it, give it a higher priority, or use "
                            "SCHED_RR/SCHED_SPORADIC for the busy higher-priority threads so they "
                            "yield."],
                    threads=[self.label(key)],
                    t_start=self.sec(self.snaps[best_end].t - dur),
                    t_end=self.sec(self.snaps[best_end].t), metric=dur))
                self.flag(key, "starvation")

    def detect_hogs(self, rows: Dict[ThreadKey, dict]) -> None:
        if len(self.snaps) < 3:
            return
        span = self.snaps[-1].t - self.snaps[0].t
        if span < 2 * S:
            return
        for key, r in rows.items():
            if r["idle"] or key == self.probe_key:
                continue
            if r["policy"] in RT_POLICIES and r["rprio"] >= 10 and r["cpu_pct"] >= 0.6:
                name = self.s.thread_name(key)
                above = r["prio"] >= self.probe_prio > 0
                self.findings.append(Finding(
                    "cpu-hog", "warning",
                    f"{name} uses {r['cpu_pct'] * 100:.0f}% of a CPU at priority {r['prio']}",
                    f"A {r['policy']} thread at priority {r['prio']} that rarely blocks delays "
                    f"every thread below it on the same CPU"
                    + (", including the latency probe." if above else "."),
                    advice=["Check it is not polling or spinning; block on a pulse, message or "
                            "condition variable instead.",
                            "If it really needs the CPU, budget it with SCHED_SPORADIC or "
                            "confine it to its own core with a runmask."],
                    threads=[self.label(key)], metric=r["cpu_pct"]))
                self.flag(key, "cpu-hog")

    # ------------------------------------------------------------------ cpu
    def cpu(self) -> dict:
        series = []
        sums: List[float] = []
        n = 0
        for i in range(1, len(self.snaps)):
            a, b = self.snaps[i - 1], self.snaps[i]
            dt = b.t - a.t
            if dt <= 0 or not b.idle or len(a.idle) != len(b.idle):
                continue
            loads = [min(1.0, max(0.0, 1 - (y - x) / dt)) for x, y in zip(a.idle, b.idle)]
            series.append([self.sec(b.t)] + [round(v, 4) for v in loads])
            if not sums:
                sums = [0.0] * len(loads)
            for j, v in enumerate(loads):
                if j < len(sums):
                    sums[j] += v
            n += 1
        avg = [v / n for v in sums] if n else []
        self.cpu_avg = avg
        cost = [x.cost_ns for x in self.snaps if x.cost_ns]
        return {"series": series, "avg": avg,
                "overall": (sum(avg) / len(avg)) if avg else 0.0,
                "ncpu": len(avg) or self.s.ncpu,
                "agent_cost_ns": (sum(cost) / len(cost)) if cost else 0}

    def detect_saturation(self) -> None:
        for cpu, load in enumerate(getattr(self, "cpu_avg", [])):
            if load >= 0.9 and len(self.snaps) >= 8:
                self.findings.append(Finding(
                    "cpu-saturation", "warning", f"CPU {cpu} was {load * 100:.0f}% busy",
                    f"CPU {cpu} had almost no idle time, so any new work there competes with "
                    "what is already running and lower-priority threads may be starved.",
                    advice=["Spread threads across CPUs with runmasks, or reduce the work pinned "
                            "to this CPU."], metric=load))

    # --------------------------------------------------------------- tables
    def thread_rows(self) -> Dict[ThreadKey, dict]:
        rows: Dict[ThreadKey, dict] = {}
        for key, seq in self.series.items():
            first_i, first = seq[0]
            last_i, last = seq[-1]
            dt = self.snaps[last_i].t - self.snaps[first_i].t
            cpu_pct = ((int(last[F_SUTIME]) - int(first[F_SUTIME])) / dt) if dt > 0 else 0.0
            cats = Counter(state_category(t[F_STATE]) for _, t in seq)
            boosted = sum(1 for _, t in seq if int(t[F_PRIO]) > int(t[F_RPRIO]))
            # Recent CPU use (last ~2 s) for the live table
            k = max(0, len(seq) - max(2, int(2 * S / self.interval)))
            ri, rt = seq[k]
            rdt = self.snaps[last_i].t - self.snaps[ri].t
            recent = ((int(last[F_SUTIME]) - int(rt[F_SUTIME])) / rdt) if rdt > 0 else cpu_pct
            rows[key] = {
                "pid": key[0], "tid": key[1],
                "proc": self.s.proc_name(key[0]),
                "name": self.s.tnames.get(key, ""),
                "state": last[F_STATE], "cat": state_category(last[F_STATE]),
                "prio": int(last[F_PRIO]), "rprio": int(last[F_RPRIO]),
                "max_prio": max(int(t[F_PRIO]) for _, t in seq),
                "policy": last[F_POLICY], "cpu": int(last[F_CPU]),
                "cpu_pct": max(0.0, min(cpu_pct, 1.0)),
                "cpu_recent": max(0.0, min(recent, 1.0)),
                "states": {c: n / len(seq) for c, n in cats.items()},
                "boosted": boosted / len(seq),
                "alive": last_i == len(self.snaps) - 1,
                "idle": self._idle(key, last),
                "blk_pid": int(last[F_BPID]) if int(last[8]) == BLK_CONNECT else 0,
            }
        return rows

    def timeline(self, rows: Dict[ThreadKey, dict], max_lanes: int = 14) -> dict:
        def score(key: ThreadKey) -> tuple:
            r = rows[key]
            return (len(self.flagged.get(key, [])) > 0,
                    r["policy"] in RT_POLICIES and r["rprio"] >= 10 and r["cpu_pct"] > 0.001,
                    r["boosted"] > 0,
                    r["cpu_pct"], r["max_prio"])
        candidates = [k for k, r in rows.items() if not r["idle"]]
        candidates.sort(key=score, reverse=True)
        lanes = []
        for key in candidates[:max_lanes]:
            segs = []
            for i, t in self.series[key]:
                t0 = self.sec(self.snaps[i].t)
                t1 = self.sec(self.snaps[i].t + self.interval)
                st, pr, rp = t[F_STATE], int(t[F_PRIO]), int(t[F_RPRIO])
                if segs and segs[-1][2] == st and segs[-1][3] == pr and abs(segs[-1][1] - t0) < 1e-6:
                    segs[-1][1] = t1
                else:
                    segs.append([t0, t1, st, pr, rp])
            r = rows[key]
            lanes.append({"key": f"{key[0]}:{key[1]}", "label": self.label(key),
                          "proc": r["proc"], "name": r["name"] or f"tid {key[1]}",
                          "rprio": r["rprio"], "policy": r["policy"],
                          "flags": self.flagged.get(key, []), "segments": segs})
        return {"lanes": lanes,
                "t_start": self.sec(self.snaps[0].t) if self.snaps else 0,
                "t_end": self.sec(self.snaps[-1].t + self.interval) if self.snaps else 0}

    # ------------------------------------------------------------------ run
    def run(self) -> dict:
        lat = self.latency()
        cpu = self.cpu()
        self.thread_series()
        self.detect_latency()
        self.detect_inversion()
        self.detect_ipc_inversion()
        self.detect_boosts()
        self.detect_starvation()
        rows = self.thread_rows()
        self.detect_hogs(rows)
        self.detect_saturation()

        bad = [f for f in self.findings if f.severity in ("critical", "warning")]
        if not bad and (self.snaps or self.batches):
            self.findings.append(Finding(
                "healthy", "ok", "No scheduling problems detected",
                "No priority inversion, starvation, runaway real-time threads or latency "
                "budget violations were found in this window."))
        self.findings.sort(key=lambda f: (SEVERITY_ORDER[f.severity], -(f.metric or 0)))

        crit = sum(1 for f in self.findings if f.severity == "critical")
        warn = sum(1 for f in self.findings if f.severity == "warning")
        score = max(0, 100 - 30 * min(crit, 3) - 10 * min(warn, 4))
        if crit:
            verdict = "At risk: real-time deadlines are not safe"
        elif warn:
            verdict = "Needs attention: timing margins are thin"
        else:
            verdict = "Healthy: no timing problems found"

        hello = self.s.hello or {}
        timeline = self.timeline(rows)
        table = []
        for key, r in rows.items():
            r = dict(r)
            r["key"] = f"{key[0]}:{key[1]}"
            r["flags"] = self.flagged.get(key, [])
            table.append(r)
        table.sort(key=lambda r: (-len(r["flags"]), -r["prio"], -r["cpu_pct"]))

        return {
            "meta": {
                "os": hello.get("os", "?"), "release": hello.get("release", ""),
                "machine": hello.get("machine", ""), "host": hello.get("host", ""),
                "ncpu": self.s.ncpu, "agent_version": hello.get("agent_version", ""),
                "tick_ns": hello.get("tick_ns", 0),
                "interval_ns": self.interval,
                "simulated": bool(hello.get("simulated")),
                "scenario": hello.get("scenario"),
                "source": self.s.source_label,
                "ended": self.s.ended,
                "parse_errors": self.s.errors,
                "duration_s": self.sec(self.s.duration_ns),
                "window_s": self.sec(self.t_end - max(self.t_start, 0)) if self.t_start >= 0
                else self.sec(self.s.duration_ns),
                "t_end_s": self.sec(self.t_end),
                "snapshots": len(self.snaps),
                "processes": len({k[0] for k in rows}),
                "threads": sum(1 for r in rows.values() if r["alive"] and not r["idle"]),
                "version": self.s.version,
            },
            "health": {"score": score, "verdict": verdict, "critical": crit, "warning": warn},
            "latency": lat,
            "cpu": cpu,
            "findings": [f.to_dict() for f in self.findings],
            "threads": table,
            "timeline": timeline,
        }


def _bisect_left(xs: Sequence[int], v: int) -> int:
    lo, hi = 0, len(xs)
    while lo < hi:
        mid = (lo + hi) // 2
        if xs[mid] < v:
            lo = mid + 1
        else:
            hi = mid
    return lo


def _bisect_right(xs: Sequence[int], v: int) -> int:
    lo, hi = 0, len(xs)
    while lo < hi:
        mid = (lo + hi) // 2
        if xs[mid] > v:
            hi = mid
        else:
            lo = mid + 1
    return lo


def analyze(session: Session, budget_ns: int = 250 * US,
            window_ns: Optional[int] = None) -> dict:
    """Analyze a session (optionally only its last ``window_ns``)."""
    with session.lock:
        return _Analyzer(session, budget_ns, window_ns).run()
