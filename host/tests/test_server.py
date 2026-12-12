import json
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from chronoscope.server import App, make_handler
from chronoscope.simulator import generate


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = App(budget_us=250)
        cls.app.sample("inversion")
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(cls.app))
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        for _ in range(50):
            if cls.get("/api/state")["meta"]["snapshots"] > 0:
                break
            time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.app.stop() if hasattr(cls.app, "stop") else None

    @classmethod
    def get(cls, path, raw=False):
        with urllib.request.urlopen(cls.base + path, timeout=10) as r:
            body = r.read()
            return (r, body) if raw else json.loads(body)

    def post(self, path, data, headers=None):
        req = urllib.request.Request(self.base + path, data=data, headers=headers or {}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_info(self):
        info = self.get("/api/info")
        self.assertIn("showcase", info["scenarios"])
        self.assertEqual(info["categories"]["RUNNING"], "run")

    def test_state(self):
        st = self.get("/api/state?window=30&budget_us=100")
        self.assertIn("priority-inversion", {f["id"] for f in st["findings"]})
        self.assertEqual(st["latency"]["stats"]["budget"], 100_000)

    def test_static_and_csp(self):
        r, body = self.get("/", raw=True)
        self.assertIn(b"Chronoscope", body)
        self.assertIn("default-src 'self'", r.headers["Content-Security-Policy"])
        for p in ("/app.js", "/styles.css", "/logo.svg"):
            r, _ = self.get(p, raw=True)
            self.assertEqual(r.status, 200)

    def test_path_traversal_blocked(self):
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.get("/../server.py", raw=True)
        self.assertEqual(cm.exception.code, 404)

    def test_reports(self):
        _, html = self.get("/api/report?format=html", raw=True)
        self.assertIn(b"<html", html.lower())
        _, md = self.get("/api/report?format=md", raw=True)
        self.assertIn(b"# Chronoscope", md)

    def test_source_validation(self):
        code, body = self.post("/api/source", b'{"kind":"demo","scenario":"nope"}', {"Content-Type": "application/json"})
        self.assertEqual(code, 400)
        code, body = self.post("/api/source", b"not json", {"Content-Type": "application/json"})
        self.assertEqual(code, 400)
        code, body = self.post("/api/source", b'{"kind":"agent","host":"","port":7878}', {"Content-Type": "application/json"})
        self.assertEqual(code, 400)

    def test_upload(self):
        data = ("\n".join(generate("healthy", 5, seed=2)) + "\n").encode()
        code, body = self.post("/api/upload", data, {"X-Filename": "run.ndjson"})
        self.assertEqual(code, 200)
        st = self.get("/api/state")
        self.assertIn("run.ndjson", st["source"]["label"])
        code, body = self.post("/api/upload", b"hello world\nnot telemetry\n", {"X-Filename": "x.txt"})
        self.assertEqual(code, 400)
        self.app.sample("inversion")
        time.sleep(0.3)



class PublicModeTest(unittest.TestCase):
    def test_post_is_refused(self):
        app = App(public=True)
        app.sample("healthy")
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        try:
            with urllib.request.urlopen(base + "/api/info", timeout=10) as r:
                self.assertTrue(json.loads(r.read())["public"])
            req = urllib.request.Request(base + "/api/source", data=b'{"kind":"agent","host":"10.0.0.1"}',
                                         method="POST")
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(req, timeout=10)
            self.assertEqual(cm.exception.code, 403)
        finally:
            httpd.shutdown()
            httpd.server_close()
if __name__ == "__main__":
    unittest.main()
