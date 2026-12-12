import io
import json
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr, redirect_stdout

from chronoscope.analysis import analyze
from chronoscope.cli import main
from chronoscope.report import to_html, to_junit, to_markdown, to_text
from chronoscope.session import load_text
from chronoscope.simulator import generate


class CliTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.good = os.path.join(cls.tmp.name, "good.ndjson")
        cls.bad = os.path.join(cls.tmp.name, "bad.ndjson")
        with open(cls.good, "w") as f:
            f.write("\n".join(generate("healthy", 20, seed=3)) + "\n")
        with open(cls.bad, "w") as f:
            f.write("\n".join(generate("inversion", 20, seed=3)) + "\n")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def call(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def test_check_passes_healthy(self):
        rc, out, _ = self.call("check", self.good, "--budget-us", "250")
        self.assertEqual(rc, 0, out)
        self.assertIn("PASS", out)

    def test_check_fails_inversion_and_writes_junit(self):
        junit = os.path.join(self.tmp.name, "j.xml")
        rc, out, _ = self.call("check", self.bad, "--junit", junit)
        self.assertEqual(rc, 1)
        self.assertIn("FAIL", out)
        suite = ET.parse(junit).getroot()
        self.assertGreaterEqual(int(suite.get("failures")), 1)

    def test_check_p99_gate(self):
        rc, _, _ = self.call("check", self.good, "--p99-us", "1")
        self.assertEqual(rc, 1)

    def test_check_empty_file(self):
        empty = os.path.join(self.tmp.name, "empty.ndjson")
        open(empty, "w").close()
        rc, _, _ = self.call("check", empty)
        self.assertEqual(rc, 2)

    def test_analyze_formats(self):
        for fmt in ("text", "md", "html", "json"):
            rc, out, _ = self.call("analyze", self.bad, "-f", fmt)
            self.assertEqual(rc, 0)
            self.assertIn("control-high", out)
        rc, out, _ = self.call("analyze", self.bad, "-f", "json")
        self.assertIn("findings", json.loads(out))

    def test_simulate(self):
        path = os.path.join(self.tmp.name, "sim.ndjson")
        rc, _, _ = self.call("simulate", "hog", "-d", "3", "-o", path)
        self.assertEqual(rc, 0)
        with open(path) as f:
            first = json.loads(f.readline())
        self.assertEqual(first["type"], "hello")
        self.assertTrue(first["simulated"])


class ReportTest(unittest.TestCase):
    def setUp(self):
        self.r = analyze(load_text("\n".join(generate("showcase", 40, seed=1))), 250_000)

    def test_html_is_self_contained_and_escaped(self):
        h = to_html(self.r)
        self.assertTrue(h.lstrip().lower().startswith("<!doctype html"))
        self.assertNotIn("<script", h.lower())
        self.assertNotIn("http://", h)
        self.assertIn("SIMULATED", h.upper())

    def test_markdown_and_text(self):
        self.assertIn("# Chronoscope", to_markdown(self.r))
        self.assertIn("health", to_text(self.r).lower())

    def test_hostile_names_are_escaped(self):
        lines = generate("inversion", 5, seed=1)
        lines = [ln.replace("control-high", "<img src=x onerror=alert(1)>") for ln in lines]
        r = analyze(load_text("\n".join(lines)), 250_000)
        h = to_html(r)
        self.assertNotIn("<img src=x", h)
        self.assertIn("&lt;img", h)

    def test_junit(self):
        x = to_junit(self.r, ["priority-inversion"])
        root = ET.fromstring(x)
        self.assertEqual(root.tag, "testsuite")


if __name__ == "__main__":
    unittest.main()
