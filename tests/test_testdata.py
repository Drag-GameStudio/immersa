import asyncio
import unittest

from services.agent import testdata as TD

SUITE = {"vars": {"email": "immersa-test-{{rand}}@example.com", "password": "Immersa-{{rand}}-Pass1"},
         "setup": [{"method": "POST", "path": "/api/auth/register", "json": {"email": "{{email}}", "name": "Immersa B {{rand}}"}}],
         "tests": [{"name": "x", "steps": [{"method": "PUT", "path": "/api/me/{{rand}}", "json": {"name": "Renamed {{rand}}", "city": "Kyiv", "id": "{{id}}"}}]}]}


class Patterns(unittest.TestCase):
    def test_markers_only(self):
        p = TD.patterns(SUITE)
        self.assertIn("immersa-test-%@example.com", p)
        self.assertTrue(any(x.startswith("Immersa B ") for x in p))
        self.assertTrue(any(x.startswith("Renamed ") for x in p))
        self.assertFalse(any("/" in x or x == "%" for x in p))
        self.assertNotIn("Kyiv", p)

    def test_needs_rand_and_literal_text(self):
        self.assertEqual(TD.patterns({"vars": {"a": "{{rand}}", "b": "Kyiv", "c": "x{{rand}}"}}), [])

    def test_delete_children_first(self):
        sql = TD.delete_sql("users", "email", ["a%"], {"users": [("likes", "user_id", "id")], "likes": [("notes", "like_id", "id")]})
        self.assertLess(sql.index('FROM "notes"'), sql.index('DELETE FROM "likes"'))
        self.assertTrue(sql.rstrip().endswith(';') and 'DELETE FROM "users" WHERE "email" LIKE ANY' in sql)


class Sweep(unittest.IsolatedAsyncioTestCase):
    async def test_no_postgres(self):
        async def ex(s, c):
            return 1, ""
        r = await TD.sweep(ex, ["api", "web"], SUITE)
        self.assertFalse(r["checked"])
        self.assertTrue(r["na"])

    async def test_a_postgres_that_does_not_answer_is_not_called_missing(self):
        async def ex(s, c):
            return (0, "has-postgres\n") if "has-postgres" in c else (2, "FATAL: password authentication failed")
        r = await TD.sweep(ex, ["db"], SUITE)
        self.assertFalse(r.get("na"))
        self.assertIn("password authentication failed", r["note"])

    async def test_nothing_to_find(self):
        async def ex(s, c):
            import base64, re
            m = re.search(r"echo (\S+) \| base64", c)
            sql = base64.b64decode(m.group(1)).decode() if m else ""
            if sql.strip() == "select 1":
                return 0, "1"
            if "query_to_xml" in sql:
                return 0, "users.email|0\nusers.name|0\n"
            return 0, "users.email\nusers.name\n"
        r = await TD.sweep(ex, ["db"], SUITE)
        self.assertEqual((r["checked"], r["removed"]), (True, 0))

    async def test_removes(self):
        import base64, re
        seen = []

        async def ex(s, c):
            m = re.search(r"echo (\S+) \| base64", c)
            sql = base64.b64decode(m.group(1)).decode() if m else ""
            seen.append(sql)
            if sql.strip() == "select 1":
                return 0, "1"
            if "query_to_xml" in sql:
                self.assertIn("%%", sql)  # a % inside format() must be doubled
                self.assertLess(len(sql), 4000)
                return 0, "users.name|2\n"
            if "information_schema" in sql:
                return 0, "users.name\n"
            if "pg_constraint" in sql:
                return 0, "likes|user_id|users|id\n"
            return 0, "DELETE 5\nDELETE 2\n"
        r = await TD.sweep(ex, ["db"], SUITE)
        self.assertEqual((r["removed"], r["tables"]), (7, ["users"]))
        self.assertTrue(any("BEGIN;" in s and 'DELETE FROM "likes"' in s for s in seen))


if __name__ == "__main__":
    unittest.main()
