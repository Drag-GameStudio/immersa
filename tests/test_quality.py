"""The quality gate of the saved tests: measured coverage, tests that prove nothing, nothing skipped, a stack like production."""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# From source Immersa writes into the repository folder: without these lines tests would write into the real data folder. Never remove them.
os.environ.setdefault("IMMERSA_FROZEN_TEST", "1")
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-home-"))
from services.agent import devtool as DT   # noqa: E402
from services.agent import quality as Q   # noqa: E402

EPS = [{"method": m, "path": p} for m, p in (("GET", "/api/items"), ("POST", "/api/items"), ("GET", "/api/items/{id}"), ("DELETE", "/api/items/:id"), ("GET", "/api/items/stats"))]


def tc(name, *steps, **kw):
    return {"name": name, "steps": [dict(zip(("method", "path", "expect"), s)) if isinstance(s, tuple) else s for s in steps], **kw}


def rules(suite):
    return {(x["test"], x["rule"]) for x in Q.audit(suite)}


class Coverage(unittest.TestCase):
    def test_only_a_successful_request_counts(self):
        s = {"tests": [tc("gate", ("POST", "/api/items", [401, 403]), covers=["POST /api/items"]), tc("list", ("GET", "/api/items?limit=5", 200))]}
        c = Q.coverage(s, EPS)
        self.assertEqual((c["covered"], c["total"], c["pct"], c["negative"], c["ok"]), (1, 5, 20, 1, False))
        self.assertIn("POST /api/items", c["uncovered"])

    def test_labels_are_not_trusted(self):
        self.assertEqual(Q.coverage({"tests": [tc("liar", covers=["GET /api/items", "POST /api/items"])]}, EPS)["covered"], 0)

    def test_success_or_failure_proves_nothing(self):
        self.assertEqual(Q.coverage({"tests": [tc("x", ("GET", "/api/items", [200, 404]))]}, EPS)["covered"], 0)

    def test_a_literal_route_wins_over_a_parameter(self):
        c = Q.coverage({"tests": [tc("x", ("GET", "/api/items/stats", 200))]}, EPS)
        self.assertNotIn("GET /api/items/stats", c["uncovered"])
        self.assertIn("GET /api/items/{id}", c["uncovered"])
        c = Q.coverage({"tests": [tc("x", ("GET", "/api/items/{{id}}", 200))]}, EPS)
        self.assertNotIn("GET /api/items/{id}", c["uncovered"])

    def test_setup_teardown_and_strict_cleanup_count(self):
        s = {"setup": [{"method": "POST", "path": "/api/items", "expect": 201}], "tests": [tc("a", ("GET", "/api/items", 200), cleanup=[{"method": "DELETE", "path": "/api/items/7", "expect": 204}])]}
        self.assertEqual(Q.coverage(s, EPS)["covered"], 3)
        s["tests"][0]["cleanup"][0]["expect"] = [204, 404]
        self.assertEqual(Q.coverage(s, EPS)["covered"], 2)

    def test_the_border_is_exactly_eighty_percent(self):
        eps = [{"method": "GET", "path": f"/p{i}"} for i in range(10)]
        full = [tc(str(i), ("GET", f"/p{i}", 200)) for i in range(8)]
        self.assertTrue(Q.coverage({"tests": full}, eps)["ok"])
        self.assertFalse(Q.coverage({"tests": full[:7]}, eps)["ok"])
        eps200 = [{"method": "GET", "path": f"/p{i}"} for i in range(200)]
        c = Q.coverage({"tests": [tc(str(i), ("GET", f"/p{i}", 200)) for i in range(159)]}, eps200)
        self.assertFalse(c["ok"], "79.5% is rounded to 80 on the screen but is still below the gate")

    def test_the_same_endpoint_in_two_spellings_is_one(self):
        self.assertEqual(Q.coverage({"tests": []}, [{"method": "get", "path": "/A/{x}/"}, {"method": "GET", "path": "/a/:id"}])["total"], 1)

    def test_no_endpoints_and_garbage(self):
        self.assertIsNone(Q.coverage({"tests": []}, [])["pct"])
        self.assertEqual(Q.coverage({"tests": [None, "x", {"steps": [None, 5]}]}, EPS)["covered"], 0)
        self.assertEqual(Q.spec_endpoints(None), [])
        self.assertEqual(Q.spec_endpoints({"paths": {"/a": None, "/b": {"get": {}, "parameters": []}}}), [{"method": "GET", "path": "/b"}])


class Audit(unittest.TestCase):
    def test_a_good_suite_has_no_findings(self):
        s = {"setup": [("x")], "teardown": [{"path": "/me"}], "tests": [
            tc("crud", {"method": "POST", "path": "/api/items", "expect": 201, "save": {"id": "id"}}, {"path": "/api/items/{{id}}", "check": {"id": "{{id}}"}}, mutates=True,
               cleanup=[{"method": "DELETE", "path": "/api/items/{{id}}"}]),
            tc("refused", ("GET", "/api/items", 401)), tc("sign in", {"method": "POST", "path": "/api/auth/login", "expect": 200, "save": {"t": "token"}})]}
        self.assertEqual(Q.audit(s), [])

    def test_every_way_to_cheat_is_found(self):
        s = {"setup": [{"path": "/"}], "tests": [
            tc("off", ("GET", "/", 200), skip=True), tc("off2", {"path": "/", "contains": "x"}, enabled=False), tc("empty"), tc("any", ("GET", "/x", [200, 404])),
            tc("crash", ("GET", "/x", 500)), tc("mock", {"path": "/api/mock/users", "contains": "x"}), tc("code", ("GET", "/x", 200)),
            tc("hidden write", {"method": "POST", "path": "/api/items", "expect": 201, "contains": "id"}),
            tc("dirty", {"method": "POST", "path": "/api/items", "expect": 201, "contains": "id"}, mutates=True), tc("empty")]}
        r = rules(s)
        for want in (("off", "disabled"), ("off2", "disabled"), ("empty", "empty"), ("empty", "duplicate"), ("any", "anything-goes"), ("crash", "accepts-crash"), ("mock", "mock"),
                     ("code", "status-only"), ("hidden write", "unmarked-write"), ("dirty", "no-cleanup"), ("setup", "no-teardown")):
            self.assertIn(want, r)

    def test_words_that_only_look_like_a_mock(self):
        self.assertNotIn(("ok", "mock"), rules({"tests": [tc("ok", {"path": "/api/hammocks/stubborn", "contains": "x"})]}))

    def test_generated_contract_tests_are_not_judged(self):
        spec = {"paths": {"/api/items": {"post": {"security": [{}], "requestBody": {"content": {"application/json": {"schema": {"required": ["a"]}}}}}}}}
        self.assertEqual(Q.audit({"tests": DT.auto_tests(spec, None)}), [])

    def test_the_first_draft_of_immersa_has_no_serious_problem_of_its_own(self):
        spec = {"paths": {"/notes": {"get": {"responses": {}}, "post": {"requestBody": {"content": {"application/json": {"schema": {"required": ["t"], "properties": {"t": {"type": "string"}}}}}}}},
                          "/notes/{id}": {"get": {"responses": {}}, "delete": {"responses": {}}}}}
        self.assertEqual([x for x in Q.audit(DT.skeleton_suite(spec)) if x["level"] == "bad"], [])


class Parity(unittest.TestCase):
    def w(self, **files):
        d = Path(tempfile.mkdtemp())
        for n, t in files.items():
            (d / n.replace("__", ".").replace("_yml", ".yml")).write_text(t, encoding="utf-8")
        return d

    def test_development_signs_are_found_with_their_place(self):
        d = Path(tempfile.mkdtemp())
        (d / "docker-compose.yml").write_text("services:\n  api:\n    command: uvicorn app:app --reload\n    environment:\n      NODE_ENV: development\n  web:\n    command: npm run dev\n", encoding="utf-8")
        (d / ".env").write_text("DEBUG=True\nUSE_MOCKS=1\nSECRET_KEY=topsecretvalue\n", encoding="utf-8")
        got = Q.parity(d)
        self.assertEqual({(x["file"], x["line"]) for x in got}, {("docker-compose.yml", 3), ("docker-compose.yml", 5), ("docker-compose.yml", 7), (".env", 1), (".env", 2)})
        self.assertNotIn("topsecretvalue", json.dumps(got))

    def test_a_production_stack_is_clean(self):
        d = Path(tempfile.mkdtemp())
        (d / "docker-compose.yml").write_text("# NODE_ENV=development is only for the IDE\nservices:\n  api:\n    command: uvicorn app:app --workers 2\n    environment:\n      NODE_ENV: production\n      DEBUG: \"false\"\n", encoding="utf-8")
        (d / "Dockerfile.web").write_text("RUN npm run build\nRUN npm install --include=dev\n", encoding="utf-8")
        self.assertEqual(Q.parity(d), [])
        self.assertEqual(Q.parity(d / "missing"), [])


class Gate(unittest.TestCase):
    def test_empty_suite_is_never_good(self):
        self.assertFalse(Q.gate({"tests": []}, [])["ok"])
        self.assertFalse(Q.gate({}, [])["ok"])

    def test_todo_names_what_is_missing_and_is_empty_when_good(self):
        g = Q.gate({"tests": [tc("a", {"path": "/api/items", "contains": "x"}), tc("bad", ("GET", "/x", [200, 500]))]}, EPS)
        t = Q.todo_text(g)
        self.assertIn("20%", t)
        self.assertIn("DELETE /api/items/:id", t)
        self.assertIn("bad:", t)
        self.assertEqual(Q.todo_text(Q.gate({"tests": [tc("a", {"path": "/", "contains": "x"})]}, [{"path": "/"}])), "")

    def test_suite_info_carries_the_verdict_and_uses_the_contract(self):
        w = Path(tempfile.mkdtemp())
        (w / "tests.json").write_text(json.dumps({"auto": False, "tests": [tc("a", {"path": "/a", "contains": "x"})]}), encoding="utf-8")
        (w / DT.AUTO_FILE).write_text(json.dumps({"paths": {"/a": {"get": {}}, "/b": {"get": {}}}}), encoding="utf-8")
        i = DT.suite_info(w, [{"method": "GET", "path": "/a"}])
        self.assertEqual((i["coverage"]["covered"], i["coverage"]["total"]), (1, 2))  # /b is known from the site itself, the architecture missed it
        self.assertFalse(i["quality"]["ok"])

    def test_nothing_ran_is_not_a_success(self):
        self.assertFalse(DT.suite_record([], "local", "http://x", "local")["ok"])

    def test_a_test_without_steps_fails(self):
        r = asyncio.run(DT.run_suite("http://127.0.0.1:9", {"tests": [tc("nothing")]}))
        self.assertFalse(r[0]["ok"])
        self.assertIn("no steps", r[0]["detail"])

    def test_old_switch_does_not_leave_tests_out_on_this_pc(self):
        w = Path(tempfile.mkdtemp())
        DT.save(w, testSettings={"local": {"mutate": False}, "public": {"mutate": False}})
        s = DT.test_settings(w)
        self.assertTrue(s["local"]["mutate"])
        self.assertFalse(s["public"]["mutate"])  # the real site is the user's decision


class Rounds(unittest.TestCase):
    """The loop that sends Claude back to work (a fake Claude edits the file)."""
    def setUp(self):
        import importlib
        self.A = importlib.import_module("services.agent.app")
        self.w = Path(tempfile.mkdtemp())
        self.p = {"id": "p", "title": "T", "workDir": str(self.w), "board": {"cards": [], "links": [], "endpoints": [{"method": "GET", "path": f"/p{i}"} for i in range(5)]}, "meta": {}}
        self.calls = []
        self.keep = (self.A.run_claude, self.A.activity)

        async def act(*a):
            return None
        self.A.activity = act

    def tearDown(self):
        self.A.run_claude, self.A.activity = self.keep

    def suite(self, n):
        (self.w / "tests.json").write_text(json.dumps({"tests": [tc(str(i), {"path": f"/p{i}", "contains": "x"}) for i in range(n)]}), encoding="utf-8")

    def go(self, edit, rounds=2):
        async def fake(run, p, prompt, *a, **k):
            self.calls.append(prompt)
            edit(len(self.calls))
            return "done"
        self.A.run_claude = fake

        class T:
            w = self.w

            def describe(self):
                return "x"
        return asyncio.run(self.A.raise_quality(self.A.Run("p", "tests", "t"), self.p, T(), "local", rounds))

    def test_repeats_until_good(self):
        self.suite(1)
        self.go(lambda n: self.suite(3 if n == 1 else 4))
        self.assertEqual(len(self.calls), 2)
        self.assertIn("GET /p4", self.calls[0])

    def test_good_tests_cost_nothing(self):
        self.suite(4)
        self.go(lambda n: None)
        self.assertEqual(self.calls, [])

    def test_stops_when_a_round_changes_nothing(self):
        self.suite(1)
        self.go(lambda n: None, rounds=5)
        self.assertEqual(len(self.calls), 1)

    def test_a_file_broken_by_the_round_does_not_crash(self):
        self.suite(1)
        self.go(lambda n: (self.w / "tests.json").write_text("{oops", encoding="utf-8"))
        self.assertLessEqual(len(self.calls), 2)


if __name__ == "__main__":
    unittest.main()
