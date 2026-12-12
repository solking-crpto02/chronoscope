import json
import unittest

from chronoscope.session import Session, load_text
from chronoscope.simulator import generate


class SessionTest(unittest.TestCase):
    def test_parses_simulated_stream(self):
        lines = generate("healthy", 5, seed=1)
        s = load_text("\n".join(lines))
        self.assertEqual(s.hello["os"], "QNX")
        self.assertTrue(s.hello["simulated"])
        self.assertGreater(len(s.snaps), 15)
        self.assertGreater(len(s.samples), 4000)
        self.assertTrue(s.ended)
        self.assertEqual(s.errors, 0)

    def test_bad_lines_are_counted_not_fatal(self):
        lines = generate("healthy", 2, seed=1)
        lines.insert(3, "{not json")
        lines.insert(5, '{"type":"lat","t":"oops"}')
        s = load_text("\n".join(lines))
        self.assertGreaterEqual(s.errors, 1)
        self.assertGreater(len(s.snaps), 3)

    def test_new_hello_resets_session(self):
        a = generate("healthy", 2, seed=1)
        b = generate("inversion", 2, seed=2)
        hb = json.loads(b[0])
        hb["t0_ns"] += 12345
        b[0] = json.dumps(hb)
        s = load_text("\n".join(a + b))
        self.assertEqual(s.hello["scenario"], "inversion")

    def test_thread_names(self):
        s = load_text("\n".join(generate("inversion", 2, seed=1)))
        labels = {s.thread_label(key) for key in s.snaps[-1].threads}
        self.assertIn("robot-ctl › control-high", labels)


if __name__ == "__main__":
    unittest.main()
