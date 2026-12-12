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


if __name__ == "__main__":
    unittest.main()
