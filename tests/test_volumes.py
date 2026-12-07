"""Docker data volumes: a stable compose name that survives a changed project id, and the protection against a lost database."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-home-"))
from services.agent import hosting as H   # noqa: E402
from services.agent import volumes as V   # noqa: E402

COMPOSE = """services:
  db:
    image: postgres:16
    volumes:
      - postgres_data:/var/lib/postgresql/data
  files:
    image: minio/minio
    volumes: ["minio_data:/data"]

volumes:
  postgres_data:
  minio_data:
    driver: local
"""


def proj(pid, d):
    return {"id": pid, "workDir": str(d), "title": pid}


def vol(name, project, key, created="2026-12-05T10:00:00Z", size=""):
    return {"Name": name, "CreatedAt": created, "Labels": {"com.docker.compose.project": project, "com.docker.compose.volume": key}}


class Names(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / ".immersa_cache" / "deploy").mkdir(parents=True)
        H.PINNED.clear()

    def test_name_survives_a_new_project_id(self):
        a = proj("dating-6a35", self.tmp)
        self.assertEqual(V.pin(a), "vrsb-dating-6a35")
        b = proj("dating-service-bas", self.tmp)  # same folder, project was re-created
        self.assertEqual(V.pin(b), "vrsb-dating-6a35")
        self.assertEqual(H.project_name("dating-service-bas"), "vrsb-dating-6a35")
        self.assertEqual(V.read_pin(b)["pid"], "dating-service-bas")

    def test_copied_folder_gets_its_own_name(self):
        other = Path(tempfile.mkdtemp())
        (other / ".immersa_cache" / "deploy").mkdir(parents=True)
        V.pin(proj("shop-1", self.tmp))
        (other / ".immersa_cache" / "deploy" / V.NAME_FILE).write_text((self.tmp / ".immersa_cache" / "deploy" / V.NAME_FILE).read_text())
        copy = proj("shop-copy", other)
        name = V.pin(copy, [{"id": "shop-1", "workDir": str(self.tmp)}, {"id": "shop-copy", "workDir": str(other)}])
        self.assertEqual(name, "vrsb-shop-copy")
        self.assertEqual(V.read_pin(copy)["copiedFrom"], "vrsb-shop-1")

    def test_no_deploy_folder_no_file(self):
        d = Path(tempfile.mkdtemp())
        self.assertEqual(V.pin(proj("fresh-1", d)), "vrsb-fresh-1")
        self.assertFalse((d / ".immersa_cache" / "deploy" / V.NAME_FILE).exists())

    def test_owned_names_include_pinned_and_derived(self):
        V.pin(proj("dating-6a35", self.tmp))
        self.assertIn("vrsb-dating-6a35", V.owned_names([proj("dating-service-bas", self.tmp)]))
        self.assertIn("vrsb-dating-service-bas", V.owned_names([proj("dating-service-bas", self.tmp)]))


class Declared(unittest.TestCase):
    def test_reads_top_level_volumes_only(self):
        d = Path(tempfile.mkdtemp())
        (d / "docker-compose.yml").write_text(COMPOSE)
        self.assertEqual(V.declared(d), ["postgres_data", "minio_data"])

    def test_no_compose(self):
        self.assertEqual(V.declared(Path(tempfile.mkdtemp())), [])


class Listing(unittest.TestCase):
    def rows(self):
        ins = json.dumps([vol("vrsb-old_postgres_data", "vrsb-old", "postgres_data"), vol("vrsb-old_minio_data", "vrsb-old", "minio_data"),
                          vol("vrsb-new_postgres_data", "vrsb-new", "postgres_data", created="2026-12-07T11:07:00Z"),
                          vol("vrsb-live_postgres_data", "vrsb-live", "postgres_data"), vol("random", "", "")])
        ps = "vrsb-new-db-1|vrsb-new_postgres_data|running\nother-1|vrsb-live_postgres_data,x|exited\n"
        df = json.dumps([{"Name": "vrsb-old_postgres_data", "Size": "120MB"}])
        return V.parse(ins, ps, df)

    def test_parse(self):
        r = {x["name"]: x for x in self.rows()}
        self.assertEqual(r["vrsb-old_postgres_data"]["size"], "120MB")
        self.assertTrue(r["vrsb-new_postgres_data"]["running"])
        self.assertEqual(r["vrsb-live_postgres_data"]["usedBy"], ["other-1"])
        self.assertFalse(r["vrsb-live_postgres_data"]["running"])

    def test_old_data_is_found_when_new_volumes_are_empty(self):
        rows = V.classify(self.rows(), "vrsb-new", {"vrsb-new", "vrsb-live"}, ["postgres_data", "minio_data"])
        owners = {x["name"]: x["owner"] for x in rows}
        self.assertEqual(owners["vrsb-new_postgres_data"], "this")
        self.assertEqual(owners["vrsb-live_postgres_data"], "other")
        self.assertEqual(owners["vrsb-old_postgres_data"], "orphan")
        self.assertEqual(owners["random"], "foreign")
        found = V.group(V.orphans(rows, []))
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["project"], "vrsb-old")
        # postgres_data already exists under the new name, so only the volume the app does not have yet counts as missing
        self.assertEqual([v["key"] for v in found[0]["volumes"]], ["minio_data"])

    def test_nothing_found_after_dismiss(self):
        rows = V.classify(self.rows(), "vrsb-new", {"vrsb-new"}, ["minio_data"])
        self.assertEqual(V.orphans(rows, ["vrsb-old"]), [])

    def test_old_database_found_when_this_project_has_none(self):
        ins = json.dumps([vol("vrsb-old_postgres_data", "vrsb-old", "postgres_data")])
        rows = V.classify(V.parse(ins, "", ""), "vrsb-new", {"vrsb-new"}, ["postgres_data"])
        self.assertEqual(V.group(V.orphans(rows, []))[0]["volumes"][0]["key"], "postgres_data")

    def test_other_keys_are_not_this_apps_data(self):
        ins = json.dumps([vol("vrsb-old_redis", "vrsb-old", "redis")])
        rows = V.classify(V.parse(ins, "", ""), "vrsb-new", {"vrsb-new"}, ["postgres_data"])
        self.assertEqual(V.orphans(rows, []), [])

    def test_sets_current_first_and_every_unclaimed_set_can_be_chosen(self):
        rows = V.classify(self.rows(), "vrsb-new", {"vrsb-new", "vrsb-live"}, ["postgres_data", "minio_data"])
        st = V.sets(rows, "vrsb-new")
        self.assertEqual([x["project"] for x in st], ["vrsb-new", "vrsb-old"])
        self.assertTrue(st[0]["current"] and not st[1]["current"])
        self.assertEqual({v["key"] for v in st[1]["volumes"]}, {"postgres_data", "minio_data"})
        self.assertNotIn("vrsb-live", [x["project"] for x in st])  # another project's data is never offered

    def test_current_set_is_listed_even_without_volumes(self):
        self.assertEqual(V.sets([], "vrsb-x"), [{"project": "vrsb-x", "current": True, "volumes": [], "created": ""}])

    def test_table_for_claude(self):
        rows = V.classify(self.rows(), "vrsb-new", {"vrsb-new"}, ["postgres_data", "minio_data"])
        t = V.table({"ok": True, "name": "vrsb-new", "keys": ["postgres_data", "minio_data"], "volumes": rows, "found": V.group(V.orphans(rows, []))})
        self.assertIn("vrsb-new_postgres_data", t)
        self.assertIn("Do not delete it", t)


class Safety(unittest.TestCase):
    def test_adopt_only_immersa_names(self):
        import asyncio
        d = Path(tempfile.mkdtemp()); (d / ".immersa_cache" / "deploy").mkdir(parents=True)
        p = proj("x-1", d)
        with self.assertRaises(ValueError):
            asyncio.run(V.adopt(p, "postgres"))
        with self.assertRaises(ValueError):
            asyncio.run(V.adopt(p, "vrsb-a; rm -rf /"))
        asyncio.run(V.adopt(p, "vrsb-old"))
        self.assertEqual(H.project_name("x-1"), "vrsb-old")
        asyncio.run(V.dismiss(p, "vrsb-other"))
        self.assertEqual(V.read_pin(p)["name"], "vrsb-old")
        self.assertIn("vrsb-other", V.read_pin(p)["ignored"])

    def test_remove_clears_stopped_containers_but_never_running_ones(self):
        import asyncio
        calls = []

        async def fake(target, *args, timeout=60):
            calls.append(args)
            if args[:2] == ("volume", "rm"):
                return (0, "") if any(c[0] == "rm" for c in calls) else (1, "Error: volume is in use - [abc]")
            if args[0] == "ps":
                return 0, self.ps
            return 0, ""
        old = V._docker
        V._docker = fake
        try:
            self.ps = "abc|old-db-1|exited\n"
            self.assertEqual(asyncio.run(V.remove({}, "local", "vrsb-x_pg")), "")
            self.assertIn(("rm", "abc"), calls)
            calls.clear()
            self.ps = "abc|old-db-1|running\n"
            msg = asyncio.run(V.remove({}, "local", "vrsb-x_pg"))
            self.assertIn("old-db-1", msg)
            self.assertNotIn(("rm", "abc"), calls)
        finally:
            V._docker = old

    def test_remove_rejects_bad_names(self):
        import asyncio
        self.assertEqual(asyncio.run(V.remove({}, "local", "a;b")), "bad volume name")


if __name__ == "__main__":
    unittest.main()
