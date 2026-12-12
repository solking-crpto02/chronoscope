"""Runs the browser app against a fake DOM with real analysis output (needs node)."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

from chronoscope.analysis import analyze
from chronoscope.session import STATE_CATEGORY, Session, load_text
from chronoscope.simulator import SCENARIOS, generate

HERE = os.path.dirname(__file__)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class WebSmokeTest(unittest.TestCase):
    def run_app(self, state):
        info = {"version": "test", "scenarios": SCENARIOS, "budget_us": 250, "categories": STATE_CATEGORY}
        with tempfile.TemporaryDirectory() as d:
            sp, ip = os.path.join(d, "s.json"), os.path.join(d, "i.json")
            with open(sp, "w") as f:
                json.dump(state, f)
            with open(ip, "w") as f:
                json.dump(info, f)
            p = subprocess.run(["node", os.path.join(HERE, "web", "smoke.js"), sp, ip],
                               capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        return p.stdout

    def test_every_scenario_renders(self):
        for sc in SCENARIOS:
            r = analyze(load_text("\n".join(generate(sc, 15, seed=4))), 250_000)
            r["source"] = {"kind": "demo", "label": f"demo: {sc}", "status": "live", "message": ""}
            self.assertIn("ok;", self.run_app(r))

    def test_empty_and_error_states_render(self):
        r = analyze(Session(), 250_000)
        r["source"] = {"kind": "agent", "label": "agent 10.0.0.2:7878", "status": "error", "message": "refused"}
        self.assertIn("ok;", self.run_app(r))


if __name__ == "__main__":
    unittest.main()
