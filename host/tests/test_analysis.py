import os
import unittest

from chronoscope.analysis import analyze, fmt_ns, histogram, latency_stats
from chronoscope.session import Session, load_text
from chronoscope.simulator import generate

US = 1000


def run(scenario, seconds=40, budget_us=250, seed=7):
    return analyze(load_text("\n".join(generate(scenario, seconds, seed=seed))), budget_us * US)


def ids(r):
    return {f["id"]: f["severity"] for f in r["findings"]}


class DetectorTest(unittest.TestCase):
    """Each simulated scenario must produce exactly the diagnosis it was built for."""

    def test_healthy(self):
        r = run("healthy")
        self.assertEqual(r["health"]["score"], 100)
        self.assertNotIn("critical", ids(r).values())
        self.assertNotIn("warning", ids(r).values())
        self.assertIn("healthy", ids(r))

    def test_unbounded_inversion(self):
        r = run("inversion")
        self.assertEqual(ids(r).get("priority-inversion"), "critical")
        f = next(f for f in r["findings"] if f["id"] == "priority-inversion")
        self.assertIn("control-high", f["title"])
        self.assertIn("PTHREAD_PRIO_INHERIT", " ".join(f["advice"]))

    def test_inheritance_is_not_an_inversion(self):
        r = run("inherit")
        self.assertNotIn("priority-inversion", ids(r))
        self.assertIn("priority-boost", ids(r))

    def test_message_passing_boost(self):
        r = run("msgpass")
        self.assertNotIn("ipc-inversion", ids(r))
        self.assertIn("priority-boost", ids(r))

    def test_fixed_priority_channel_stall(self):
        r = run("msgpass-fixed")
        self.assertEqual(ids(r).get("ipc-inversion"), "critical")

    def test_hog_breaks_latency_budget(self):
        r = run("hog")
        self.assertEqual(ids(r).get("latency-budget"), "critical")
        f = next(f for f in r["findings"] if f["id"] == "latency-budget")
        self.assertTrue(any("isr-storm-sim" in t for t in f["threads"]))

    def test_showcase_finds_everything(self):
        r = run("showcase", 60)
        found = ids(r)
        for key in ("priority-inversion", "latency-budget", "missed-deadlines"):
            self.assertIn(key, found)
        self.assertLessEqual(r["health"]["score"], 40)

    def test_budget_changes_verdict(self):
        loose = run("hog", 20, budget_us=20000)
        self.assertNotIn("latency-budget", ids(loose))
        missed = next(f for f in loose["findings"] if f["id"] == "missed-deadlines")
        self.assertTrue(any("isr-storm-sim" in t for t in missed["threads"]))

    def test_window_limits_analysis(self):
        s = load_text("\n".join(generate("showcase", 60, seed=7)))
        r = analyze(s, 250 * US, 10 * 10**9)
        self.assertLessEqual(r["meta"]["window_s"], 10.5)
        self.assertLessEqual(r["meta"]["snapshots"], 42)

    def test_empty_session(self):
        r = analyze(Session(), 250 * US)
        self.assertEqual(r["meta"]["snapshots"], 0)
        self.assertEqual(r["latency"]["stats"]["count"], 0)

    def test_output_shape(self):
        r = run("showcase", 20)
        for key in ("meta", "health", "latency", "cpu", "findings", "threads", "timeline"):
            self.assertIn(key, r)
        lane = r["timeline"]["lanes"][0]
        self.assertEqual(len(lane["segments"][0]), 5)
        for f in r["findings"]:
            self.assertIn(f["severity"], ("critical", "warning", "info", "ok"))


class HelperTest(unittest.TestCase):
    def test_fmt_ns(self):
        self.assertEqual(fmt_ns(500), "500 ns")
        self.assertEqual(fmt_ns(6600), "6.6 µs")
        self.assertEqual(fmt_ns(4_720_000), "4.72 ms")

    def test_latency_stats(self):
        st = latency_stats([1000] * 99 + [500_000], 250_000, missed=3)
        self.assertEqual(st["count"], 100)
        self.assertEqual(st["over_budget"], 1)
        self.assertEqual(st["missed"], 3)
        self.assertEqual(st["max"], 500_000)

    def test_histogram_buckets(self):
        h = histogram([1500, 3000, 7000, 300_000])
        self.assertEqual(sum(b["count"] for b in h), 4)


SAMPLES = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                       "samples")


def real(name, budget_us=250):
    with open(os.path.join(SAMPLES, name), encoding="utf-8") as fh:
        return analyze(load_text(fh.read()), budget_us * US)


def finding(r, fid):
    return next(f for f in r["findings"] if f["id"] == fid)


class RealTargetTest(unittest.TestCase):
    """Recordings from QNX OS 8.0 on QEMU x86_64 (mkqnximage under WSL 2), not simulated."""

    def test_recordings_are_real_qnx(self):
        for name in ("qemu-inversion.ndjson", "qemu-hog.ndjson"):
            r = real(name)
            self.assertFalse(r["meta"]["simulated"], name)
            self.assertEqual(r["meta"]["os"], "QNX", name)
            self.assertEqual(r["meta"]["release"], "8.0.0", name)

    def test_real_inversion(self):
        r = real("qemu-inversion.ndjson")
        self.assertEqual(ids(r).get("priority-inversion"), "critical")
        ev = " ".join(finding(r, "priority-inversion")["evidence"])
        for t in ("control-high", "logger-low", "planner-mid"):
            self.assertIn(t, ev)

    def test_real_hog_blames_the_hog_not_the_kernel_tick(self):
        r = real("qemu-hog.ndjson")
        ev = " ".join(finding(r, "latency-budget")["evidence"])
        self.assertIn("isr-storm-sim", ev)
        # procnto's clock_cpu_N / ipi_cpu_N run on every tick; they must never be blamed.
        self.assertNotIn("clock_cpu_", ev)
        self.assertNotIn("ipi_cpu_", ev)

    def test_real_cpu_load_from_qnx8_idle_threads(self):
        # QNX 8.0 idle threads are idle_cpu_N at priority 1; per-CPU load must still work
        # and they must not count as ordinary threads.
        r = real("qemu-hog.ndjson")
        self.assertEqual(len(r["cpu"]["avg"]), 2)
        self.assertGreater(r["cpu"]["avg"][0], 0.3)   # hog pinned to CPU 0, 5 ms of 10 ms
        idle = [t for t in r["threads"] if t["name"].startswith("idle_cpu_")]
        self.assertTrue(idle and all(t["idle"] for t in idle))


if __name__ == "__main__":
    unittest.main()
