"""The saved-tests runner (tests.json): real HTTP against a tiny local server, no Claude, no Docker."""
import asyncio
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-home-"))
from services.agent import devtool as DT   # noqa: E402

USERS = {}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): ...

    def _send(self, code, body):
        raw = json.dumps(body).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/":
            return self._send(200, {"html": "<html>"})
        if self.path == "/me":
            tok = self.headers.get("Authorization", "")
            return self._send(200, {"email": USERS[tok[7:]]}) if tok[7:] in USERS else self._send(401, {"error": "no"})
        self._send(404, {})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        b = json.loads(self.rfile.read(n) or b"{}")
        if self.path == "/login":
            USERS["tok-" + b["email"]] = b["email"]
            return self._send(200, {"access_token": "tok-" + b["email"]})
        self._send(404, {})


class Suite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def run_suite(self, suite):
        return asyncio.run(DT.run_suite(self.base, suite))

    def test_passing_scenario_with_saved_variables_and_random_user(self):
        res = self.run_suite({"vars": {"email": "u-{{rand}}@example.com"}, "tests": [
            {"name": "home", "steps": [{"path": "/", "expect": 200, "contains": "<html"}]},
            {"name": "login then me", "mutates": True, "steps": [
                {"method": "POST", "path": "/login", "json": {"email": "{{email}}"}, "expect": 200, "save": {"token": "access_token"}},
                {"path": "/me", "auth": "Bearer {{token}}", "expect": 200, "check": {"email": "{{email}}"}}]}]})
        self.assertEqual([r["ok"] for r in res], [True, True], res)
        self.assertTrue(res[1]["mutates"])

    def test_failures_are_reported_with_the_reason(self):
        res = self.run_suite({"tests": [
            {"name": "private without token must be 401", "steps": [{"path": "/me", "expect": 401}]},
            {"name": "wrong expectation", "steps": [{"path": "/", "expect": 404}]},
            {"name": "missing text", "steps": [{"path": "/", "contains": "nope"}]},
            {"name": "wrong field", "steps": [{"path": "/", "check": {"html": "other"}}]}]})
        self.assertEqual([r["ok"] for r in res], [True, False, False, False])
        self.assertIn("expected 404", res[1]["detail"])
        self.assertIn("does not contain", res[2]["detail"])

    def test_unreachable_server_is_a_failure_not_a_crash(self):
        res = asyncio.run(DT.run_suite("http://127.0.0.1:9", {"tests": [{"name": "x", "steps": [{"path": "/"}]}]}))
        self.assertFalse(res[0]["ok"])

    def test_suite_file_roundtrip(self):
        w = Path(tempfile.mkdtemp())
        (w / "tests.json").write_text(json.dumps({"tests": [{"name": "a", "steps": []}, {"name": "b", "steps": []}]}), encoding="utf-8")
        info = DT.suite_info(w)
        self.assertEqual((info["count"], info["names"]), (2, ["a", "b"]))
        (w / "tests.json").write_text("{broken", encoding="utf-8")
        self.assertEqual(DT.suite_cfg(w), {})


if __name__ == "__main__":
    unittest.main()
