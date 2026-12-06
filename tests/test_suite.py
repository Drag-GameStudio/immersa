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

    def do_DELETE(self):
        tok = self.headers.get("Authorization", "")[7:]
        if self.path == "/me" and tok in USERS:
            del USERS[tok]
            return self._send(204, {})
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

    def run_suite_mode(self, suite, mode, settings):
        return asyncio.run(DT.run_suite(self.base, suite, mode=mode, settings=settings))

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

    SIGNUP = [{"method": "POST", "path": "/login", "json": {"email": "{{email}}"}, "expect": 200, "save": {"token": "access_token"}}]
    CLEAN = [{"method": "DELETE", "path": "/me", "auth": "Bearer {{token}}", "expect": [200, 204, 404]}]

    def one(self, **kw):
        t = {"name": "private area", "mutates": True, "steps": self.SIGNUP + [{"path": "/me", "auth": "Bearer {{token}}", "expect": 200}],
             "cleanup": self.CLEAN, **kw}
        return {"vars": {"email": "u-{{rand}}@example.com"}, "tests": [t]}

    def test_cleanup_deletes_the_test_user_on_the_public_site(self):
        USERS.clear()
        res = self.run_suite_mode(self.one(), "public", {"mutate": True, "cleanup": True})
        self.assertTrue(res[0]["ok"], res)
        self.assertEqual(res[0]["cleanup"], "done")
        self.assertEqual(USERS, {})                                   # the user created by the test is gone

    def test_cleanup_off_leaves_the_user_locally(self):
        USERS.clear()
        res = self.run_suite_mode(self.one(), "local", {"mutate": True, "cleanup": False})
        self.assertTrue(res[0]["ok"])
        self.assertEqual(res[0]["cleanup"], "off")
        self.assertEqual(len(USERS), 1)

    def test_cleanup_runs_even_when_the_test_fails_after_signup(self):
        USERS.clear()
        res = self.run_suite_mode(self.one(steps=self.SIGNUP + [{"path": "/", "expect": 500}]), "public", {"mutate": True, "cleanup": True})
        self.assertFalse(res[0]["ok"])
        self.assertEqual(USERS, {})

    def test_cleanup_is_skipped_when_signup_never_happened(self):
        USERS.clear()
        res = self.run_suite_mode(self.one(steps=[{"path": "/nope", "expect": 200}]), "public", {"mutate": True, "cleanup": True})
        self.assertFalse(res[0]["ok"])
        self.assertEqual(res[0]["cleanup"], "done")                   # nothing to delete: the step was skipped, not sent with a literal {{token}}

    def test_data_creating_tests_can_be_switched_off(self):
        USERS.clear()
        res = self.run_suite_mode(self.one(), "public", {"mutate": False, "cleanup": True})
        self.assertTrue(res[0]["skipped"])
        self.assertEqual(USERS, {})

    def test_only_local_or_public(self):
        suite = {"tests": [{"name": "a", "only": "local", "steps": [{"path": "/"}]}, {"name": "b", "only": "public", "steps": [{"path": "/"}]}]}
        self.assertEqual([r["skipped"] for r in self.run_suite_mode(suite, "local", {})], [False, True])
        self.assertEqual([r["skipped"] for r in self.run_suite_mode(suite, "public", {})], [True, False])

    def test_exec_cleanup_step(self):
        calls = []

        async def fake(service, command):
            calls.append((service, command))
            return 0, ""
        suite = self.one(cleanup=[{"exec": {"service": "db", "command": "delete from users where email='{{email}}'"}}])
        res = asyncio.run(DT.run_suite(self.base, suite, mode="public", settings={"mutate": True, "cleanup": True}, exec_fn=fake))
        self.assertEqual(res[0]["cleanup"], "done")
        self.assertEqual(calls[0][0], "db")
        self.assertIn("@example.com", calls[0][1])                    # variables are filled in

    def test_exec_is_not_allowed_in_normal_steps(self):
        res = self.run_suite({"tests": [{"name": "x", "steps": [{"exec": {"service": "db", "command": "rm -rf /"}}]}]})
        self.assertNotIn("exec", res[0]["detail"].lower().replace("expect", ""))   # treated as a plain GET /, never executed

    def test_settings_defaults(self):
        w = Path(tempfile.mkdtemp())
        s = DT.test_settings(w)
        self.assertTrue(s["preDeploy"])
        self.assertEqual(s["local"], {"mutate": True, "cleanup": False})
        self.assertEqual(s["public"], {"mutate": True, "cleanup": True})

    def test_suite_file_roundtrip(self):
        w = Path(tempfile.mkdtemp())
        (w / "tests.json").write_text(json.dumps({"tests": [{"name": "a", "steps": []}, {"name": "b", "steps": []}]}), encoding="utf-8")
        info = DT.suite_info(w)
        self.assertEqual((info["count"], info["names"]), (2, ["a", "b"]))
        (w / "tests.json").write_text("{broken", encoding="utf-8")
        self.assertEqual(DT.suite_cfg(w), {})


if __name__ == "__main__":
    unittest.main()
