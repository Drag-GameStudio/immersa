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
# From source Immersa writes into the repository folder, and IMMERSA_HOME only counts in the "installed" mode: without this line the tests
# wrote into the real data/vrsb.db (empty "Chats" projects appeared in the project list). Never remove it.
os.environ.setdefault("IMMERSA_FROZEN_TEST", "1")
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
        if self.path == "/openapi.json":
            return self._send(200, {"paths": {"/items": {"post": {"security": [{"b": []}], "requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Item"}}}},
                                                          "responses": {"201": {}, "422": {}}}}},
                                    "components": {"schemas": {"Item": {"required": ["name"], "properties": {"name": {"type": "string", "maxLength": 50}, "qty": {"type": "integer"}}}}}})
        if self.path == "/hdr":
            return self._send(200, {"token": self.headers.get("X-Immersa-Test", "")})
        if self.path == "/leak":
            return self._send(500, {"error": "Traceback (most recent call last): File /app/main.py"})
        if self.path == "/typed":
            return self._send(200, {"id": 7, "name": "x", "tags": [], "ok": True})
        if self.path == "/me":
            tok = self.headers.get("Authorization", "")
            return self._send(200, {"email": USERS[tok[7:]]}) if tok[7:] in USERS else self._send(401, {"error": "no"})
        self._send(404, {})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) or b"{}"
        try:
            b = json.loads(raw)
        except ValueError:
            return self._send(422, {"error": "invalid json"})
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
        res = self.run_suite_mode({"vars": {"email": "u-{{rand}}@example.com"}, "tests": [
            {"name": "home", "steps": [{"path": "/", "expect": 200, "contains": "<html"}]},
            {"name": "login then me", "mutates": True, "steps": [
                {"method": "POST", "path": "/login", "json": {"email": "{{email}}"}, "expect": 200, "save": {"token": "access_token"}},
                {"path": "/me", "auth": "Bearer {{token}}", "expect": 200, "check": {"email": "{{email}}"}}]}]}, "local", None)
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
        self.assertTrue(not res[0]["skipped"] and not res[0]["ok"] and "not checked" in res[0]["detail"])  # not run, and never shown as fine
        self.assertEqual(USERS, {})

    def test_only_local_or_public(self):
        suite = {"tests": [{"name": "a", "only": "local", "steps": [{"path": "/"}]}, {"name": "b", "only": "public", "steps": [{"path": "/"}]}]}
        self.assertEqual([r["tname"] for r in self.run_suite_mode(suite, "local", {})], ["a"])   # the other one runs at its own place: no "skipped" row
        self.assertEqual([r["tname"] for r in self.run_suite_mode(suite, "public", {})], ["b"])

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
        self.assertEqual(s["local"], {"mutate": True, "cleanup": True})
        self.assertEqual(s["public"], {"mutate": True, "cleanup": True})

    def test_malformed_json_must_be_rejected_not_crash(self):
        res = self.run_suite({"tests": [{"name": "bad json", "steps": [{"method": "POST", "path": "/login", "body": "{bad", "headers": {"Content-Type": "application/json"}, "expect": [400, 422]}]}]})
        self.assertTrue(res[0]["ok"], res)

    def test_not_contains_headers_and_types(self):
        ok = self.run_suite({"tests": [{"name": "typed", "steps": [{"path": "/typed", "types": {"id": "int", "name": "str", "tags": "list", "ok": "bool"},
                                                                    "expectHeader": {"content-type": "json", "x-powered-by": "absent"}, "notContains": ["Traceback"]}]}]})
        self.assertTrue(ok[0]["ok"], ok)
        bad = self.run_suite({"tests": [{"name": "a", "steps": [{"path": "/typed", "types": {"id": "str"}}]},
                                         {"name": "b", "steps": [{"path": "/leak", "expect": 500, "notContains": "Traceback"}]},
                                         {"name": "c", "steps": [{"path": "/typed", "expectHeader": {"content-type": "xml"}}]}]})
        self.assertEqual([r["ok"] for r in bad], [False, False, False])
        self.assertIn("expected str", bad[0]["detail"])
        self.assertIn("must not contain", bad[1]["detail"])

    def test_result_rows_carry_group_and_covers(self):
        res = self.run_suite({"tests": [{"name": "t", "group": "smoke", "covers": ["GET /"], "steps": [{"path": "/"}]}]})
        self.assertEqual((res[0]["group"], res[0]["covers"]), ("smoke", ["GET /"]))

    def test_results_are_kept_separately_for_this_pc_and_the_server(self):
        rows = [{"name": "scenario: a", "ok": True, "detail": "", "skipped": False}, {"name": "scenario: b", "ok": False, "detail": "x", "skipped": False}]
        d = {}
        DT.record_suite(d, "local", DT.suite_record(rows, "local", "http://127.0.0.1:1", "local"))
        DT.record_suite(d, "public", DT.suite_record(rows[:1], "oracle", "https://x", "public"))
        DT.record_suite(d, "local", DT.suite_record(rows[:1], "local", "http://127.0.0.1:1", "local"))
        self.assertFalse(d["suiteRuns"]["local"]["history"][0]["ok"])      # history: first run failed ...
        self.assertTrue(d["suiteRuns"]["local"]["ok"])                     # ... the latest passed
        self.assertEqual(len(d["suiteRuns"]["local"]["history"]), 2)
        self.assertEqual(len(d["suiteRuns"]["public"]["history"]), 1)
        self.assertTrue(d["suiteRuns"]["public"]["ok"] and d["lastSuite"]["mode"] == "local")

    def test_coverage_and_groups(self):
        w = Path(tempfile.mkdtemp())
        (w / "tests.json").write_text(json.dumps({"tests": [
            {"name": "a", "group": "crud", "covers": ["GET /api/items/{id}", "DELETE /api/items/{id}"], "steps": [{"path": "/api/items/{{id}}"}]},
            {"name": "b", "group": "auth", "covers": ["POST /api/login"], "steps": [{"method": "POST", "path": "/api/login"}]}]}), encoding="utf-8")
        eps = [{"method": "GET", "path": "/api/items/:id"}, {"method": "POST", "path": "/api/login"}, {"method": "DELETE", "path": "/api/items/:id"}]
        info = DT.suite_info(w, eps)
        self.assertEqual((info["coverage"]["covered"], info["coverage"]["total"]), (2, 3))
        self.assertEqual(info["coverage"]["uncovered"], ["DELETE /api/items/:id"])
        self.assertEqual(info["byGroup"], {"crud": 1, "auth": 1})

    def test_qa_prompt_has_the_standards(self):
        from services.agent.qaprompt import QA_PROMPT
        for needle in ("openapi", "authz", "validation", "cleanup", "covers", "Independent", "second time itself", "never 500", "NEVER 500"):
            self.assertIn(needle.lower(), QA_PROMPT.lower().replace("never 500", "never 500"))

    def test_shared_account_is_created_once_and_removed_at_the_end(self):
        logins = []
        orig = DT._steps

        async def spy(c, steps, env, lines, cleanup=False, exec_fn=None):
            logins.extend(1 for s in steps if s.get("path") == "/login" and not cleanup)
            return await orig(c, steps, env, lines, cleanup, exec_fn)
        DT._steps = spy
        try:
            suite = {"vars": {"email": "u-{{rand}}@example.com"}, "setup": self.SIGNUP,
                     "teardown": [{"path": "/me", "auth": "Bearer {{token}}", "expect": 200}],
                     "tests": [{"name": f"me {i}", "needsSetup": True, "steps": [{"path": "/me", "auth": "Bearer {{token}}", "check": {"email": "{{email}}"}}]} for i in range(5)]}
            res = self.run_suite_mode(suite, "public", {"mutate": True, "cleanup": True})
        finally:
            DT._steps = orig
        self.assertEqual(len(res), 7, [r["name"] for r in res])             # setup + 5 tests + teardown
        self.assertTrue(all(r["ok"] for r in res), res)
        self.assertEqual(len(logins), 1)                                    # one sign-up for all five tests
        self.assertTrue(res[-1]["name"].endswith("remove the shared test account"))

    def test_a_failed_setup_blocks_dependent_tests_and_they_count_as_failed(self):
        bad = {"setup": [{"method": "POST", "path": "/nope", "expect": 200}], "teardown": [{"method": "DELETE", "path": "/me", "expect": [200, 204, 404]}], "tests": [
            {"name": "needs it", "needsSetup": True, "steps": [{"path": "/me", "auth": "Bearer {{token}}"}]},
            {"name": "independent", "steps": [{"path": "/"}]}]}
        res = self.run_suite(bad)
        blocked = res[1]
        self.assertTrue(blocked["blocked"] and not blocked["ok"] and not blocked["skipped"])  # failed, not skipped
        self.assertIn("blocked", blocked["detail"])
        rec = DT.suite_record(res, "local", "http://x", "local")
        self.assertFalse(rec["ok"])
        self.assertTrue(any(r["blocked"] for r in rec["rows"]))
        ran = [r for r in rec["rows"] if not r["skipped"]]
        self.assertEqual(len(ran), len(rec["rows"]) - sum(1 for r in rec["rows"] if r["skipped"]))
        self.assertGreaterEqual(len(ran), 3)  # the setup, the blocked test and the independent one all count

    def test_failed_or_disabled_setup_never_looks_green(self):
        bad = {"setup": [{"method": "POST", "path": "/nope", "expect": 200}], "teardown": [{"method": "DELETE", "path": "/me", "expect": [200, 204, 404]}], "tests": [
            {"name": "needs it", "needsSetup": True, "steps": [{"path": "/me", "auth": "Bearer {{token}}"}]},
            {"name": "independent", "steps": [{"path": "/"}]}]}
        res = self.run_suite(bad)
        self.assertFalse(res[0]["ok"])
        self.assertTrue(res[1]["blocked"] and res[2]["ok"])  # the setup FAILED: the dependent test is blocked = failed
        off = self.run_suite_mode({**bad, "setup": self.SIGNUP}, "public", {"mutate": False, "cleanup": False})
        self.assertEqual([r["ok"] for r in off], [False, False, True])  # switched off on the site: not checked = not passed
        here = self.run_suite_mode({**bad, "vars": {"email": "a-{{rand}}@x.com"}, "setup": self.SIGNUP}, "local", {"mutate": False, "cleanup": False})
        self.assertTrue(here[0]["ok"] and here[1]["ok"], here)          # on this PC the old switch is ignored: everything runs

    def test_the_real_site_never_gets_test_data_that_nothing_removes(self):
        """The incident: scenarios created accounts/groups on the real database and nothing deleted them."""
        t = lambda **k: {"name": "makes a user", "mutates": True, "steps": self.SIGNUP + [{"path": "/me", "auth": "Bearer {{token}}", "expect": 200}], **k}
        suite = {"vars": {"email": "u-{{rand}}@example.com"}, "tests": [t()]}
        pub = self.run_suite_mode(suite, "public", None)
        self.assertTrue(not pub[0]["ok"] and not pub[0]["skipped"] and "no `cleanup`" in pub[0]["detail"])
        self.assertTrue(self.run_suite_mode(suite, "local", None)[0]["ok"])  # on this PC (a throwaway copy) it still runs
        self.assertTrue(self.run_suite_mode({**suite, "tests": [t(cleanup=self.CLEAN)]}, "public", None)[0]["ok"])
        own = t(steps=self.SIGNUP + [{"method": "DELETE", "path": "/me", "auth": "Bearer {{token}}", "expect": [200, 204, 404]}])
        self.assertTrue(self.run_suite_mode({**suite, "tests": [own]}, "public", None)[0]["ok"])  # deletes itself
        # a shared account without a teardown would stay on the real site
        res = self.run_suite_mode({**suite, "setup": self.SIGNUP, "tests": [{"name": "x", "needsSetup": True, "steps": [{"path": "/"}]}]}, "public", None)
        self.assertTrue(not res[0]["ok"] and "teardown" in res[0]["detail"] and not res[1]["ok"])
        # a failed cleanup stops further test data on the real site
        bad_clean = [{"method": "DELETE", "path": "/no-such-route", "expect": 200}]
        res = self.run_suite_mode({**suite, "tests": [t(name="first", cleanup=bad_clean), t(name="second", cleanup=self.CLEAN)]}, "public", None)
        self.assertTrue(res[0]["cleanup"].startswith("failed") and res[1]["blocked"] and not res[1]["ok"] and "earlier test" in res[1]["detail"])  # a cleanup failed: blocked = failed

    def test_test_token_is_stable_private_and_sent_with_every_request(self):
        w = Path(tempfile.mkdtemp()) / "a" / "b"
        tok = DT.test_token(w)
        self.assertEqual(tok, DT.test_token(w))
        self.assertGreaterEqual(len(tok), 24)
        self.assertIn("IMMERSA_TEST_TOKEN=" + tok, (w / ".env").read_text(encoding="utf-8"))
        self.assertIn("test-token.txt", (w / ".gitignore").read_text(encoding="utf-8"))
        res = asyncio.run(DT.run_suite(self.base, {"setup": [{"path": "/hdr", "check": {"token": tok}}],
                                                   "tests": [{"name": "t", "needsSetup": True, "steps": [{"path": "/hdr", "check": {"token": tok}}]}]},
                                       mode="local", headers=DT.test_headers(w)))
        self.assertTrue(all(r["ok"] for r in res), res)

    def test_each_expands_one_entry_into_many_tests(self):
        w = Path(tempfile.mkdtemp())
        (w / "tests.json").write_text(json.dumps({"tests": [
            {"name": "gate {{m}} {{p}}", "each": [{"m": "GET", "p": "/me"}, {"m": "GET", "p": "/me2"}, {"m": "POST", "p": "/login"}],
             "covers": ["{{m}} {{p}}"], "steps": [{"method": "{{m}}", "path": "{{p}}", "expect": "{{code}}"}]},
            {"name": "plain", "steps": []}]}), encoding="utf-8")
        s = DT.suite_cfg(w)
        self.assertEqual([x["name"] for x in s["tests"]], ["gate GET /me", "gate GET /me2", "gate POST /login", "plain"])
        self.assertEqual(s["tests"][2]["steps"][0]["method"], "POST")
        self.assertEqual(s["tests"][0]["covers"], ["GET /me"])
        self.assertEqual(DT.suite_info(w)["count"], 4)

    def test_ignored_tests_still_run_but_do_not_fail_the_suite(self):
        suite = {"tests": [{"name": "good", "steps": [{"path": "/"}]}, {"name": "bad one", "steps": [{"path": "/nope", "expect": 200}]}]}
        res = asyncio.run(DT.run_suite(self.base, suite, ignored={"bad one"}))
        self.assertEqual([(r["ok"], bool(r.get("ignored"))) for r in res], [(True, False), (False, True)])
        rec = DT.suite_record(res, "local", self.base, "local")
        self.assertTrue(rec["ok"])
        self.assertEqual(rec["rows"][1]["tname"], "bad one")
        self.assertTrue(rec["rows"][1]["ignored"])
        res2 = asyncio.run(DT.run_suite(self.base, suite))
        self.assertFalse(DT.suite_record(res2, "local", self.base, "local")["ok"])

    def test_ignore_list_roundtrip(self):
        w = Path(tempfile.mkdtemp())
        DT.set_ignored(w, ["a", "b"], True)
        DT.set_ignored(w, ["a"], True)
        self.assertEqual(DT.ignored_set(w), {"a", "b"})
        DT.set_ignored(w, ["a"], False)
        self.assertEqual(DT.ignored_set(w), {"b"})

    def test_openapi_digest_is_compact_and_has_the_contract(self):
        txt = asyncio.run(DT.openapi_digest(self.base))
        self.assertIn("POST /items AUTH", txt)
        self.assertIn("name*:string maxLength=50", txt)
        self.assertIn("qty:integer", txt)
        self.assertIn("201,422", txt)

    SPEC = {"paths": {
        "/api/items": {"post": {"security": [{"b": []}], "requestBody": {"content": {"application/json": {"schema": {"required": ["name"]}}}}, "responses": {}}},
        "/api/items/{item_id}": {"parameters": [{"name": "item_id", "in": "path", "schema": {"type": "integer"}}],
                                 "get": {"security": [{"b": []}], "responses": {}}, "delete": {"responses": {}}},
        "/api/auth/login": {"post": {"requestBody": {"content": {"application/json": {"schema": {"required": ["email"]}}}}, "responses": {}}}}}

    def test_auto_tests_come_from_the_openapi_contract(self):
        setup = [{"path": "/login", "save": {"token": "access_token"}}]
        names = [t["name"] for t in DT.auto_tests(self.SPEC, setup)]
        self.assertIn("auto authz: POST /api/items without a token is refused", names)
        self.assertIn("auto authz: GET /api/items/{item_id} without a token is refused", names)
        self.assertNotIn("auto authz: DELETE /api/items/{item_id} without a token is refused", names)   # public endpoint: no gate
        self.assertIn("auto errors: GET /api/items/{item_id} with an unknown id is a clean 4xx", names)
        self.assertIn("auto validation: POST /api/auth/login with an empty body is rejected", names)
        t = next(x for x in DT.auto_tests(self.SPEC, setup) if x["name"].startswith("auto errors: GET"))
        self.assertTrue(t["needsSetup"] and t["steps"][0]["path"] == "/api/items/999999" and t["steps"][0]["auth"] == "Bearer {{token}}")
        # no shared account: only the tests that need no sign-in are produced for the protected endpoints
        no_setup = [t["name"] for t in DT.auto_tests(self.SPEC, None)]
        self.assertNotIn("auto validation: POST /api/items with an empty body is rejected", no_setup)
        self.assertIn("auto authz: POST /api/items without a token is refused", no_setup)

    def test_auto_tests_are_merged_and_run(self):
        w = Path(tempfile.mkdtemp())
        (w / "tests.json").write_text(json.dumps({"tests": [{"name": "mine", "steps": []}]}), encoding="utf-8")
        self.assertEqual(DT.suite_info(w)["count"], 1)
        (w / DT.AUTO_FILE).write_text(json.dumps(self.SPEC), encoding="utf-8")
        info = DT.suite_info(w)
        self.assertGreater(info["count"], 5)
        self.assertTrue(DT.suite_cfg(w)["tests"][0]["name"] == "mine")
        (w / "tests.json").write_text(json.dumps({"auto": False, "tests": [{"name": "mine", "steps": []}]}), encoding="utf-8")
        self.assertEqual(DT.suite_info(w)["count"], 1)

    def test_skeleton_suite_is_a_working_first_draft(self):
        spec = {"paths": {
            "/api/auth/register": {"post": {"requestBody": {"content": {"application/json": {"schema": {"required": ["email", "password"], "properties": {"email": {"type": "string"}, "password": {"type": "string"}}}}}}}},
            "/api/auth/login": {"post": {"requestBody": {"content": {"application/json": {"schema": {"required": ["email", "password"], "properties": {"email": {"type": "string"}, "password": {"type": "string"}}}}}},
                                         "responses": {"200": {"content": {"application/json": {"schema": {"properties": {"token": {"type": "string"}}}}}}}}},
            "/api/users/me": {"delete": {"security": [{"b": []}]}},
            "/api/notes": {"get": {"security": [{"b": []}]}, "post": {"security": [{"b": []}], "requestBody": {"content": {"application/json": {"schema": {"required": ["title", "qty"], "properties": {
                "title": {"type": "string", "maxLength": 20}, "qty": {"type": "integer", "minimum": 2}}}}}}}},
            "/api/notes/{note_id}": {"get": {"security": [{"b": []}]}, "delete": {"security": [{"b": []}]}}}}
        s = DT.skeleton_suite(spec)
        self.assertEqual(s["setup"][0]["json"], {"email": "{{email}}", "password": "{{password}}"})
        self.assertEqual(s["setup"][1]["save"], {"token": "token"})
        self.assertEqual(s["teardown"][0]["path"], "/api/users/me")
        names = [t["name"] for t in s["tests"]]
        self.assertIn("crud: POST /api/notes works", names)
        post = next(t for t in s["tests"] if t["name"] == "crud: POST /api/notes works")
        self.assertEqual(post["steps"][0]["json"]["qty"], 2)
        self.assertLessEqual(len(post["steps"][0]["json"]["title"]), 20)
        self.assertEqual([x["path"] for x in post["steps"]], ["/api/notes", "/api/notes/{{id}}"])
        self.assertEqual(post["cleanup"][0]["path"], "/api/notes/{{id}}")
        self.assertTrue(post["needsSetup"] and post["mutates"])
        self.assertIn("smoke: GET /api/notes works", names)

    def test_code_snippets_find_the_handler(self):
        root = Path(tempfile.mkdtemp())
        (root / "app").mkdir()
        (root / "app" / "items.py").write_text("x = 1\n\n@router.get('/api/items/{item_id}')\ndef read(item_id):\n    return 1\n", encoding="utf-8")
        (root / "node_modules").mkdir()
        (root / "node_modules" / "skip.js").write_text("router.get('/api/items/x')", encoding="utf-8")
        txt = DT.code_snippets(str(root), ["GET /api/items/{item_id}"])
        self.assertIn("items.py", txt)
        self.assertIn("def read", txt)
        self.assertNotIn("node_modules", txt)

    def test_more_than_sixty_tests_are_run(self):
        res = self.run_suite({"tests": [{"name": f"t{i}", "steps": [{"path": "/"}]} for i in range(100)]})
        self.assertEqual(len(res), 100)

    def test_suite_file_roundtrip(self):
        w = Path(tempfile.mkdtemp())
        (w / "tests.json").write_text(json.dumps({"tests": [{"name": "a", "steps": []}, {"name": "b", "steps": []}]}), encoding="utf-8")
        info = DT.suite_info(w)
        self.assertEqual((info["count"], info["names"]), (2, ["a", "b"]))
        (w / "tests.json").write_text("{broken", encoding="utf-8")
        self.assertEqual(DT.suite_cfg(w), {})


if __name__ == "__main__":
    unittest.main()
