"""Small core modules that had no tests: the project cache folder, project memory, hosting catalog, Claude lookup, no-window patch."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("IMMERSA_FROZEN_TEST", "1")
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-home-"))  # never the real data folder

from shared import nowindow, projcache, winpath  # noqa: E402


def tmp() -> Path:
    return Path(tempfile.mkdtemp())


def project(wd: Path, **kw) -> dict:
    return {"id": "p1", "title": "Demo", "workDir": str(wd), "board": {"cards": []}, "meta": {}, **kw}


class ProjCache(unittest.TestCase):
    def test_ensure_creates_folder_readme_and_gitignore(self):
        wd = tmp()
        d = projcache.ensure(wd)
        self.assertEqual(d, wd / projcache.NAME)
        self.assertTrue((d / "README.md").exists())
        self.assertIn("deploy/.env", (d / ".gitignore").read_text())

    def test_ensure_without_project_folder_is_none(self):
        self.assertIsNone(projcache.ensure(tmp() / "missing"))

    def test_ensure_keeps_a_hand_edited_gitignore(self):
        wd = tmp()
        d = projcache.ensure(wd)
        (d / ".gitignore").write_text("custom\n")
        projcache.ensure(wd)
        self.assertEqual((d / ".gitignore").read_text(), "custom\n")

    def test_export_then_read_roundtrip(self):
        wd = tmp()
        p = project(wd, board={"cards": [{"id": "a"}], "kind": "bot"}, meta={"prompt": {"text": "BUILD IT"}})
        self.assertTrue(projcache.export(p, [{"role": "user", "text": "hi"}]))
        got = projcache.read(wd)
        self.assertEqual(got["id"], "p1")
        self.assertEqual(got["board"]["kind"], "bot")
        self.assertEqual(got["chat"], [{"role": "user", "text": "hi"}])
        self.assertEqual((wd / projcache.NAME / "BUILD_PROMPT.md").read_text(), "BUILD IT")
        self.assertGreater(projcache.mtime(wd), 0)

    def test_export_into_a_missing_folder_reports_false(self):
        self.assertFalse(projcache.export(project(tmp() / "nope"), []))

    def test_read_survives_missing_and_broken_files(self):
        wd = tmp()
        self.assertIsNone(projcache.read(wd))
        self.assertEqual(projcache.mtime(wd), 0.0)
        d = projcache.ensure(wd)
        (d / "project.json").write_text("{not json")
        self.assertIsNone(projcache.read(wd))
        (d / "project.json").write_text(json.dumps({"board": "nope"}))
        self.assertIsNone(projcache.read(wd))

    def test_broken_chat_gives_an_empty_list(self):
        wd = tmp()
        projcache.export(project(wd), [])
        (wd / projcache.NAME / "chat.json").write_text("garbage")
        self.assertEqual(projcache.read(wd)["chat"], [])
        (wd / projcache.NAME / "chat.json").write_text('{"a": 1}')
        self.assertEqual(projcache.read(wd)["chat"], [])

    def test_export_leaves_no_temp_files(self):
        wd = tmp()
        projcache.export(project(wd), [])
        self.assertEqual([f.name for f in (wd / projcache.NAME).glob("*.tmp")], [])

    def test_old_vrsb_folder_is_moved_in(self):
        wd = tmp()
        (wd / ".vrsb").mkdir()
        (wd / ".vrsb" / "chat.json").write_text("[]")
        d = projcache.ensure(wd)
        self.assertTrue((d / "chat.json").exists())
        self.assertFalse((wd / ".vrsb").exists())

    def test_old_deploy_folder_moves_and_compose_paths_are_fixed(self):
        wd = tmp()
        (wd / "deploy").mkdir()
        (wd / "deploy" / "docker-compose.yml").write_text("build:\n  context: ..\n  dockerfile: deploy/api.Dockerfile\n")
        (wd / "deploy" / "api.dockerignore").write_text("node_modules\n")
        projcache.ensure(wd)
        new = wd / projcache.NAME / "deploy"
        self.assertFalse((wd / "deploy").exists())
        t = (new / "docker-compose.yml").read_text()
        self.assertIn("context: ../..", t)
        self.assertIn(f"dockerfile: {projcache.NAME}/deploy/api.Dockerfile", t)
        self.assertIn(projcache.NAME, (new / "api.dockerignore").read_text())

    def test_someone_elses_deploy_folder_is_left_alone(self):
        wd = tmp()
        (wd / "deploy").mkdir()
        (wd / "deploy" / "run.sh").write_text("echo hi")
        projcache.ensure(wd)
        self.assertTrue((wd / "deploy" / "run.sh").exists())
        self.assertFalse((wd / projcache.NAME / "deploy").exists())


class Memory(unittest.TestCase):
    def setUp(self):
        from services.agent import memory
        self.M = memory
        self.wd = tmp()
        self.p = project(self.wd)
        patcher = mock.patch.object(memory, "accounts", return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_path_depends_on_read_only(self):
        self.assertEqual(self.M.path(self.p), self.wd / ".immersa" / "memory.md")
        self.assertEqual(self.M.path(project(self.wd, meta={"readonly": True})).name, "p1.md")
        self.assertEqual(self.M.path({"id": "x", "workDir": ""}).name, "x.md")

    def test_refresh_writes_facts_and_decisions_sections(self):
        t = self.M.refresh(self.p)
        self.assertIn("## Facts", t)
        self.assertIn("## Decisions", t)
        self.assertIn("nothing recorded yet", t)
        self.assertEqual(self.M.read(self.p), t)

    def test_refresh_keeps_decisions_and_updates_facts(self):
        self.M.refresh(self.p)
        self.M.add(self.p, "use Postgres")
        self.p["meta"] = {"deploy": {"oracle": {"ok": True, "ip": "1.2.3.4", "url": "https://x"}}}
        t = self.M.refresh(self.p, ["API_KEY"])
        self.assertIn("use Postgres", t)
        self.assertIn("1.2.3.4", t)
        self.assertIn("API_KEY", t)
        self.assertEqual(t.count(self.M.A), 1)

    def test_add_is_deduplicated_and_cleans_whitespace(self):
        self.M.add(self.p, "keep   it\n simple")
        self.M.add(self.p, "keep it simple")
        self.assertEqual(self.M.read(self.p).count("keep it simple"), 1)

    def test_add_ignores_blank_and_caps_length(self):
        self.M.add(self.p, "   ")
        self.assertEqual(self.M.read(self.p), "")
        self.M.add(self.p, "x" * 900)
        line = [ln for ln in self.M.read(self.p).splitlines() if ln.startswith("- 20")][0]
        self.assertLessEqual(len(line), 520)

    def test_secret_values_never_appear_only_names(self):
        t = self.M.refresh(self.p, ["TOKEN"])
        self.assertIn("TOKEN", t)
        self.assertNotIn("hunter2", t)

    def test_prompt_block_mentions_the_file_and_the_rule(self):
        b = self.M.prompt_block(self.p)
        self.assertIn(str(self.M.path(self.p)), b)
        self.assertIn("Never write a secret", b)

    def test_prompt_block_keeps_the_newest_decisions_when_long(self):
        self.M.refresh(self.p)
        for i in range(400):
            self.M.add(self.p, f"decision number {i:03d} " + "pad " * 10)
        b = self.M.prompt_block(self.p)
        self.assertIn("decision number 399", b)
        self.assertNotIn("decision number 000", b)
        self.assertLess(len(b), self.M.MAX_PROMPT + 1500)

    def test_remember_pattern(self):
        for s, want in (("запомни: деплой на Hetzner", "деплой на Hetzner"), ("Remember that tests run first", "that tests run first"), ("note that a", "a")):
            m = self.M.REMEMBER.match(s)
            self.assertIsNotNone(m, s)
            self.assertEqual(m.group(2), want)
        self.assertIsNone(self.M.REMEMBER.match("please remember"))


class Catalog(unittest.TestCase):
    def setUp(self):
        from services.agent import catalog
        self.C = catalog

    def test_verified_names(self):
        self.assertTrue(self.C.is_verified("This PC"))
        self.assertTrue(self.C.is_verified("  your server (Hetzner)"))
        self.assertTrue(self.C.is_verified("Cloudflare tunnel"))
        self.assertFalse(self.C.is_verified("Fly.io"))
        self.assertFalse(self.C.is_verified(""))
        self.assertFalse(self.C.is_verified(None))

    def test_excluded_providers_are_never_verified(self):
        for e in self.C.EXCLUDED:
            self.assertFalse(self.C.is_verified(e["provider"]), e["provider"])

    def test_every_entry_has_what_the_ui_needs(self):
        for v in self.C.VERIFIED:
            for k in ("id", "provider", "plan", "tiers", "what", "limits"):
                self.assertTrue(v.get(k), (v.get("id"), k))
            self.assertTrue(set(v["tiers"]) <= {"min", "mid", "max"})
        for e in self.C.EXCLUDED:
            self.assertTrue(e["reason"] and e["url"].startswith("https://"))

    def test_prompt_block_lists_hosts_and_forbids_the_rest(self):
        b = self.C.prompt_block()
        for v in self.C.VERIFIED:
            self.assertIn(v["provider"], b)
        self.assertIn("Do NOT use for hosting", b)
        self.assertIn("Fly.io", b)
        json.dumps(self.C.public())


class ClaudeLookup(unittest.TestCase):
    def setUp(self):
        winpath._cache.clear()

    def test_absolute_path_is_returned_as_is(self):
        f = tmp() / "claude"
        f.write_text("x")
        self.assertEqual(winpath.claude_exe(str(f)), str(f))

    def test_found_on_path(self):
        with mock.patch("shutil.which", return_value="/bin/claude.exe"):
            self.assertEqual(winpath.claude_exe(), "/bin/claude.exe")

    def test_found_in_a_known_folder_when_path_is_short(self):
        d = tmp()
        exe = d / ("claude.exe" if os.name == "nt" else "claude")  # Windows starts only files with a known extension
        exe.write_text("x")
        exe.chmod(0o755)
        real = __import__("shutil").which

        def fake(cmd, path=None):
            return real(cmd, path=path) if path else None  # the plain PATH lookup finds nothing

        with mock.patch("shutil.which", side_effect=fake), mock.patch.object(winpath, "_known_dirs", return_value=[str(d)]), \
                mock.patch.object(winpath, "_registry_path", return_value=[]), mock.patch.dict(os.environ, {"PATH": ""}):
            self.assertTrue(os.path.samefile(winpath.claude_exe("claude"), exe))

    def test_nothing_found_returns_the_plain_name(self):
        with mock.patch("shutil.which", return_value=None), mock.patch.object(winpath, "_known_dirs", return_value=[]), \
                mock.patch.object(winpath, "_registry_path", return_value=[]):
            self.assertEqual(winpath.claude_exe("no-such-tool"), "no-such-tool")

    def test_result_is_cached_until_the_file_disappears(self):
        f = tmp() / "tool.exe"
        f.write_text("x")
        with mock.patch("shutil.which", return_value=str(f)) as w:
            winpath.claude_exe("tool")
            winpath.claude_exe("tool")
            self.assertEqual(w.call_count, 1)
        f.unlink()
        with mock.patch("shutil.which", return_value=None), mock.patch.object(winpath, "_known_dirs", return_value=[]):
            self.assertEqual(winpath.claude_exe("tool"), "tool")

    def test_registry_path_is_empty_off_windows(self):
        if os.name != "nt":
            self.assertEqual(winpath._registry_path(), [])

    def test_known_dirs_have_no_empty_entries(self):
        self.assertNotIn("", winpath._known_dirs())
        self.assertNotIn(".", winpath._known_dirs())


class NoWindow(unittest.TestCase):
    def test_install_is_a_no_op_off_windows(self):
        orig = subprocess.Popen.__init__
        nowindow.install()
        if os.name != "nt":
            self.assertIs(subprocess.Popen.__init__, orig)


if __name__ == "__main__":
    unittest.main()
