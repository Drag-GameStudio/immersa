"""Docker data volumes: a stable compose name that survives a changed project id, and the protection against a lost database."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# From source Immersa writes into the repository folder, and IMMERSA_HOME only counts in the "installed" mode: without this line the tests
# wrote into the real data/vrsb.db (empty "Chats" projects appeared in the project list). Never remove it.
os.environ.setdefault("IMMERSA_FROZEN_TEST", "1")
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


class Identity(unittest.TestCase):
    """A project that gets a new id keeps its server address, port and folder (the incident: a second EMPTY copy was published next to the real app)."""
    def setUp(self):
        H.PINNED.clear()
        self.saved, self.cmds = {}, []
        self.state = {"ip": "1.2.3.4", "ports": {"old-app-6a35": 18082, "other": 18083, "new-app": 18085},
                      "domains": {"old-app-6a35": {"host": "my-site.nip.io", "mode": "nip", "name": "my-site"}}}
        self.o = (V.O.state, V.O.save_state, V.O.ssh, V.O.home)
        V.O.state = lambda: self.state
        V.O.save_state = lambda **kv: self.state.update(kv)

        async def ssh(run, cmd, timeout=0, **k):
            self.cmds.append(cmd)
            return 0, "__OK__"
        V.O.ssh, V.O.home = ssh, lambda: "/home/deploy"

    def tearDown(self):
        V.O.state, V.O.save_state, V.O.ssh, V.O.home = self.o

    def test_port_domain_and_folder_follow_the_new_id(self):
        import asyncio
        H.PINNED["new-app"] = H.derive_name("old-app-6a35")
        note = asyncio.run(V.reconcile({"id": "new-app"}))
        self.assertEqual(self.state["ports"], {"new-app": 18082, "other": 18083})
        self.assertEqual(list(self.state["domains"]), ["new-app"])
        cmd = self.cmds[0]
        self.assertIn("label=com.docker.compose.project=vrsb-new-app", cmd)  # the empty copy's containers go
        self.assertIn("mv old-app-6a35 new-app", cmd)
        self.assertIn("old-app-6a35.caddy", cmd)
        self.assertIn("kept", note)
        self.assertEqual(asyncio.run(V.reconcile({"id": "new-app"})), "")  # second run: nothing left to do... name differs but no old key remains

    def test_nothing_to_do_when_name_matches_id(self):
        import asyncio
        self.assertEqual(asyncio.run(V.reconcile({"id": "plain"})), "")
        self.assertEqual(self.cmds, [])


class ReusedId(unittest.TestCase):
    def test_reimported_folder_gets_its_old_id_back(self):
        from services.projects import app as PA
        d = Path(tempfile.mkdtemp()); (d / ".immersa_cache" / "deploy").mkdir(parents=True)
        self.assertIsNone(PA.previous_id(d))
        (d / ".immersa_cache" / "deploy" / V.NAME_FILE).write_text(json.dumps({"name": "vrsb-x", "pid": "old-app-6a35"}))
        self.assertEqual(PA.previous_id(d), "old-app-6a35")
        (d / ".immersa_cache" / "deploy" / V.NAME_FILE).write_text(json.dumps({"name": "vrsb-x", "pid": "../etc"}))
        self.assertIsNone(PA.previous_id(d))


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


class CaddyDuplicateSites(unittest.TestCase):
    """The same address in two files made Caddy refuse everything ("ambiguous site definition"): publishing moves the older file aside."""

    def test_older_file_with_the_same_address_is_moved_not_deleted(self):
        import shutil
        import subprocess
        import tempfile
        from services.agent import oracle as O
        if os.name == "nt" or not shutil.which("bash"):
            self.skipTest("the command runs on the Linux server: needs bash and POSIX paths")
        host = "be-friends-together.38-45-82-88.nip.io"
        with tempfile.TemporaryDirectory() as t:
            home = Path(t)
            sites = home / "vrsb-edge" / "sites"
            sites.mkdir(parents=True)
            (sites / "old-id.caddy").write_text(f"{host} {{\n\treverse_proxy 127.0.0.1:1\n}}\n")
            (sites / "other.caddy").write_text("other.example.org {\n\treverse_proxy 127.0.0.1:2\n}\n")
            (sites / "similar.caddy").write_text(f"x.{host} {{\n\treverse_proxy 127.0.0.1:3\n}}\n")  # another address ending the same: stays
            bin_ = home / "bin"
            bin_.mkdir()
            (bin_ / "sudo").write_text("#!/bin/sh\nexit 0\n")  # the Caddy reload
            (bin_ / "sudo").chmod(0o755)
            old_home = O.home
            O.home = lambda: str(home)
            try:
                cmd = O.publish_script(host, "new-id", 8001, f"{host} {{\\n\\treverse_proxy 127.0.0.1:8001\\n}}\\n")
            finally:
                O.home = old_home
            r = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, env={**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}"})
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertFalse((sites / "old-id.caddy").exists())
            self.assertEqual(len(list((home / "vrsb-edge" / "sites-old").glob("old-id.caddy.*"))), 1)  # kept, outside the imported folder
            self.assertTrue((sites / "other.caddy").exists() and (sites / "similar.caddy").exists())
            self.assertIn("127.0.0.1:8001", (sites / "new-id.caddy").read_text())
            r = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, env={**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}"})
            self.assertEqual(r.returncode, 0, r.stderr)  # publishing again rewrites its own file and touches nothing else
            self.assertTrue((sites / "new-id.caddy").exists())


if __name__ == "__main__":
    unittest.main()
