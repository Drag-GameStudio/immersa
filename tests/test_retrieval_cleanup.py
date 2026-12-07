"""RAG and the leftover-test-data sweeper: more edge cases (what must never be indexed, matched or deleted)."""
import asyncio
import base64
import re
import time
import unittest

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# From source Immersa writes into the repository folder: without these lines tests would write into the real data folder. Never remove them.
os.environ.setdefault("IMMERSA_FROZEN_TEST", "1")
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-home-"))

from services.agent import rag, testdata as TD  # noqa: E402


def make(files: dict) -> Path:
    d = Path(tempfile.mkdtemp())
    for rel, body in files.items():
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    return d


class Tokens(unittest.TestCase):
    def test_identifiers_split_and_keep_whole(self):
        t = rag.tokens("getUserById get_user_by_id HTTPServer")
        for w in ("getuserbyid", "user", "by", "id", "get_user_by_id", "http", "server"):
            self.assertIn(w, t)

    def test_cyrillic_and_stop_words(self):
        t = rag.tokens("Знайти користувача для профілю")
        self.assertIn("користувача", t)
        self.assertNotIn("для", t)

    def test_empty(self):
        self.assertEqual(rag.tokens(""), [])


class NeverIndexed(unittest.TestCase):
    def test_secret_and_vendor_files_are_skipped(self):
        d = make({".env": "TOKEN=abcdefghijk", ".env.local": "X=1", "keys/server.pem": "-----BEGIN", "secrets.json": "{}", "package-lock.json": "{}",
                  "node_modules/a/index.js": "zzzmarker", ".git/config": "zzzmarker", "dist/app.min.js": "zzzmarker", "src/ok.py": "zzzmarker = 1\n"})
        ix = rag.Index(d)
        ix.refresh()
        self.assertEqual(sorted(ix.files), ["src/ok.py"])

    def test_big_files_are_skipped(self):
        d = make({"big.py": "x = 1\n" * 100_000, "small.py": "y = 1\n"})
        ix = rag.Index(d)
        ix.refresh()
        self.assertEqual(sorted(ix.files), ["small.py"])

    def test_immersa_cache_only_deploy_docs(self):
        d = make({".immersa_cache/deploy/DEVOPS.md": "# deploy notes", ".immersa_cache/backups/x.md": "dump", ".immersa_cache/other/y.md": "z"})
        ix = rag.Index(d)
        ix.refresh()
        self.assertEqual(sorted(ix.files), [".immersa_cache/deploy/DEVOPS.md"])

    def test_masking(self):
        for src in ('password = "hunter2hunter2"', "api_key: 'sk-abcdef123456'", 'Authorization: Bearer abcdefghijklmnop', "SECRET=abcdefghijkl"):
            self.assertIn("***", rag.mask(src), src)
        self.assertEqual(rag.mask("x = 1"), "x = 1")


class Search(unittest.TestCase):
    def test_exact_name_beats_noise(self):
        d = make({"a.py": "def helper():\n    pass\n" * 10, "b.py": "def compute_discount(price):\n    return price * 0.9\n", "c.py": "# discount\n" + "x = 1\n" * 40})
        r = rag.snippets(d, "compute_discount")
        self.assertTrue(r.startswith("### b.py"))

    def test_budget_and_per_chunk_limits(self):
        d = make({f"m{i}.py": "def thing():\n" + "    value = thing_value\n" * 40 for i in range(12)})
        r = rag.snippets(d, "thing value", k=8, budget=3000, per=800)
        self.assertLessEqual(len(r), 3300)
        self.assertLessEqual(max(len(x) for x in r.split("### ")), 900)

    def test_adjacent_chunks_of_one_file_are_merged(self):
        d = make({"long.py": "".join(f"line_{i} = needle_{i % 3}\n" for i in range(130))})
        r = rag.snippets(d, "needle", k=5, budget=20000, per=20000)
        heads = re.findall(r"^### long\.py:(\d+)-(\d+)$", r, re.M)
        spans = sorted((int(a), int(b)) for a, b in heads)
        for (s1, e1), (s2, e2) in zip(spans, spans[1:]):
            self.assertGreater(s2, e1 + 3)

    def test_deleted_files_leave_the_index(self):
        d = make({"gone.py": "def vanish_me(): pass\n", "stay.py": "x = 1\n"})
        self.assertIn("gone.py", rag.snippets(d, "vanish_me"))
        (d / "gone.py").unlink()
        rag.get(d).built = 0
        self.assertEqual(rag.snippets(d, "vanish_me"), "")

    def test_hint_wraps_and_empty(self):
        d = make({"a.py": "def alpha_beta(): pass\n"})
        self.assertIn("Retrieved passages", rag.hint(d, "alpha_beta"))
        self.assertEqual(rag.hint(d, "qqqqzzzz"), "")
        self.assertEqual(rag.hint(d, ""), "")

    def test_cache_is_bounded(self):
        for _ in range(9):
            rag.get(make({"a.py": "x=1"}))
        self.assertLessEqual(len(rag._IDX), 7)

    def test_speed_on_a_medium_project(self):
        d = make({f"pkg/m{i}.py": "def f_%d(x):\n    return x + %d\n" % (i, i) * 30 for i in range(300)})
        t = time.time()
        rag.snippets(d, "f_150 return")
        rag.snippets(d, "f_17 return")
        self.assertLess(time.time() - t, 5)


class SweepPatterns(unittest.TestCase):
    def test_underscore_and_percent_are_literal(self):
        p = TD.patterns({"vars": {"n": "a_b%c {{rand}}"}})
        self.assertEqual(p, [r"a\_b\%c %"])

    def test_quotes_are_escaped_in_sql(self):
        self.assertEqual(TD.lit("o'brien"), "'o''brien'")

    def test_unsafe_candidates_are_ignored(self):
        suite = {"vars": {"path": "/api/u/{{rand}}", "auth": "Bearer {{rand}}", "short": "ab{{rand}}", "ok": "Test user {{rand}}"}}
        self.assertEqual(TD.patterns(suite), ["Test user %"])

    def test_expect_check_and_contains_are_not_markers(self):
        suite = {"tests": [{"steps": [{"json": {"name": "Marker {{rand}}"}, "check": {"name": "Other {{rand}}"}, "contains": "Third {{rand}}"}]}]}
        self.assertEqual(TD.patterns(suite), ["Marker %"])

    def test_cap(self):
        suite = {"vars": {f"k{i}": f"Marker number {i} {{{{rand}}}}" for i in range(80)}}
        self.assertEqual(len(TD.patterns(suite)), 30)

    def test_every_pattern_has_text_around_the_wildcard(self):
        for p in TD.patterns({"vars": {"a": "{{rand}}{{rand}}abc", "b": "Immersa B {{rand}}", "c": "x{{ts}}"}}):
            self.assertGreaterEqual(len(p.replace("%", "")), 5)


class SweepSql(unittest.TestCase):
    def test_depth_is_limited_and_cycles_do_not_loop(self):
        fks = {"a": [("b", "a_id", "id")], "b": [("a", "b_id", "id")]}
        sql = TD.delete_sql("a", "name", ["x%"], fks)
        self.assertLess(sql.count("DELETE FROM"), 10)

    def test_children_are_deleted_before_parents(self):
        sql = TD.delete_sql("users", "email", ["x%"], {"users": [("profiles", "user_id", "id")], "profiles": [("photos", "profile_id", "id")]})
        order = [m.group(1) for m in re.finditer(r'DELETE FROM "(\w+)"', sql)]
        self.assertEqual(order, ["photos", "profiles", "users"])

    def test_statement_uses_the_temp_pattern_table(self):
        self.assertIn("SELECT p FROM _p", TD.delete_sql("users", "email", ["x%"], {}))


class SweepRun(unittest.IsolatedAsyncioTestCase):
    async def test_failed_delete_reports_and_rolls_back(self):
        calls = []

        async def ex(svc, cmd):
            m = re.search(r"echo (\S+) \| base64", cmd)
            sql = base64.b64decode(m.group(1)).decode() if m else ""
            calls.append(sql)
            if sql.strip() == "select 1":
                return 0, "1"
            if "query_to_xml" in sql:
                return 0, "users.name|1\n"
            if "pg_constraint" in sql:
                return 0, ""
            if "BEGIN" in sql:
                return 3, "ERROR: update or delete violates foreign key"
            return 0, "users.name\n"
        r = await TD.sweep(ex, ["db"], {"vars": {"n": "Immersa B {{rand}}"}})
        self.assertEqual(r["removed"], 0)
        self.assertIn("rolled back", r["note"])

    async def test_command_line_stays_short(self):
        longest = [0]

        async def ex(svc, cmd):
            longest[0] = max(longest[0], len(cmd))
            m = re.search(r"echo (\S+) \| base64", cmd)
            sql = base64.b64decode(m.group(1)).decode() if m else ""
            if sql.strip() == "select 1":
                return 0, "1"
            if "query_to_xml" in sql:
                return 0, "\n".join(f"t{i}.c|0" for i in range(400))
            return 0, "\n".join(f"t{i}.c" for i in range(400))
        await TD.sweep(ex, ["db"], {"vars": {f"k{i}": f"Marker number {i} {{{{rand}}}}" for i in range(30)}})
        self.assertLess(longest[0], 12000, "Windows allows ~32k characters on a command line")

    async def test_nothing_without_markers(self):
        async def ex(svc, cmd):
            raise AssertionError("must not touch the database")
        r = await TD.sweep(ex, ["db"], {"tests": [{"steps": [{"path": "/"}]}]})
        self.assertFalse(r["checked"])

    async def test_picks_the_database_service(self):
        seen = []

        async def ex(svc, cmd):
            seen.append(svc)
            return 1, ""
        await TD.sweep(ex, ["web", "api", "postgres"], {"vars": {"n": "Immersa B {{rand}}"}})
        self.assertEqual(seen[0], "postgres")


if __name__ == "__main__":
    unittest.main()
