"""Export / import of Immersa's settings (JSON)."""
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
from shared import backup as BK   # noqa: E402


def use_data(d: Path):
    BK.DATA = d
    BK.SERVERS = d / "servers" / "servers.json"
    BK.OCI = d / "oracle"


def make_pc(d: Path) -> None:
    (d / "servers" / "ab12cd34").mkdir(parents=True)
    (d / "servers" / "ab12cd34" / "id_ed25519").write_text("PRIVATE-KEY-TEXT", encoding="utf-8")
    (d / "servers" / "ab12cd34" / "id_ed25519.pub").write_text("ssh-ed25519 AAAA test", encoding="utf-8")
    (d / "servers" / "servers.json").write_text(json.dumps({"ab12cd34": {
        "id": "ab12cd34", "name": "My VPS", "host": "203.0.113.7", "port": 22, "user": "ubuntu", "status": "ready", "trusted": True,
        "authMode": "password", "keyPath": str(d / "servers" / "ab12cd34" / "id_ed25519"), "log": ["x"], "report": {"a": 1}}}), encoding="utf-8")


PROJECTS = [{"title": "Shop", "workDir": "C:/p/shop"}]


class Backup(unittest.TestCase):
    def test_default_export_has_no_secrets(self):
        d = Path(tempfile.mkdtemp()); make_pc(d); use_data(d)
        doc = BK.build(include_secrets=False, ui={"vrsb-world": "hub", "vrsb-pin": "1234", "other": "x"}, projects=PROJECTS, projects_root="C:/p")
        text = json.dumps(doc)
        self.assertNotIn("PRIVATE-KEY-TEXT", text)
        self.assertNotIn("secrets", doc)
        self.assertEqual(doc["ui"], {"vrsb-world": "hub"})                   # the PIN and foreign keys never travel
        self.assertEqual(doc["servers"][0]["host"], "203.0.113.7")
        self.assertNotIn("log", doc["servers"][0])                           # runtime state is not exported
        self.assertEqual(doc["projects"], [{"title": "Shop", "path": "C:/p/shop"}])

    def test_export_with_keys_and_roundtrip_on_a_new_pc(self):
        old = Path(tempfile.mkdtemp()); make_pc(old); use_data(old)
        doc = BK.build(include_secrets=True, ui={}, projects=PROJECTS, projects_root="")
        self.assertIn("PRIVATE-KEY-TEXT", json.dumps(doc))
        doc = json.loads(json.dumps(doc))                                    # through real JSON, as the file is
        new = Path(tempfile.mkdtemp()); use_data(new)
        r = BK.apply_local(doc)
        self.assertEqual((r["servers"], r["sshKeys"]), (1, 1))
        s = json.loads((new / "servers" / "servers.json").read_text())["ab12cd34"]
        self.assertEqual(s["keyPath"], str(new / "servers" / "ab12cd34" / "id_ed25519"))   # the key path points into the NEW folder
        self.assertEqual((new / "servers" / "ab12cd34" / "id_ed25519").read_text(), "PRIVATE-KEY-TEXT")
        self.assertEqual(s["status"], "new")                                 # connection is re-checked on the new PC

    def test_existing_servers_are_never_overwritten(self):
        d = Path(tempfile.mkdtemp()); make_pc(d); use_data(d)
        doc = BK.build(include_secrets=False, ui={}, projects=[], projects_root="")
        doc["servers"][0]["name"] = "CHANGED"
        r = BK.apply_local(doc)
        self.assertEqual((r["servers"], r["serversSkipped"]), (0, 1))
        self.assertEqual(json.loads(BK.SERVERS.read_text())["ab12cd34"]["name"], "My VPS")

    def test_rejects_foreign_and_newer_files(self):
        for bad in ({}, [], {"format": "something"}, {"format": BK.FORMAT, "schema": 99}):
            with self.assertRaises(BK.BackupError):
                BK.check(bad)

    def test_hostile_file_names_and_ids_are_ignored(self):
        d = Path(tempfile.mkdtemp()); use_data(d)
        doc = {"format": BK.FORMAT, "schema": 1, "servers": [{"id": "../evil", "host": "h", "port": 22, "user": "u"},
                                                              {"id": "good1", "host": "h2", "port": 22, "user": "u"}],
               "secrets": {"ssh": {"good1": {"../../escape.txt": "x", "id_ed25519": "K"}}}}
        BK.apply_local(doc)
        self.assertFalse((d / "escape.txt").exists())
        self.assertFalse((d.parent / "evil").exists())
        self.assertEqual(list(json.loads(BK.SERVERS.read_text())), ["good1"])


if __name__ == "__main__":
    unittest.main()
