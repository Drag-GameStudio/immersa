"""The PC UI sources and the committed bundle: features that were asked for must stay in, and the loader is used for every loading state."""
import re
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

SRC = ROOT / "web-src" / "src"
PC = SRC / "pc"


def text(p: Path) -> str:
    return p.read_text(encoding="utf-8")


class Features(unittest.TestCase):
    def test_run_on_this_pc_card(self):
        self.assertIn("LocalCard", text(PC / "worlds.jsx"))
        s = text(PC / "Local.jsx")
        for needle in ("Run on this PC", "C.runLocal", "C.hostingDown", "localhost:"):
            self.assertIn(needle, s)

    def test_core_exports(self):
        core = text(SRC / "core.js")
        for fn in ("runLocal", "sweepTests", "volumesGet", "volumesAct", "runOracle", "runDocker", "runSuite", "ignoreTests"):
            self.assertRegex(core, rf"export const {fn}\b", fn)

    def test_clean_test_data_buttons(self):
        s = text(PC / "Tests.jsx")
        self.assertIn("Clean test data (PC)", s)
        self.assertIn("Clean test data (server)", s)
        self.assertIn("C.sweepTests", s)

    def test_volumes_tab(self):
        self.assertIn("VolumesPanel", text(PC / "worlds.jsx"))
        v = text(PC / "Volumes.jsx")
        self.assertIn("Refresh", v)
        self.assertIn("volumesAct", v)

    def test_settings_import_button_is_english(self):
        w = text(PC / "worlds.jsx")
        self.assertIn("Choose settings file", w)
        self.assertNotRegex(w, r"Выбрать файл|Обзор")


class Loader(unittest.TestCase):
    def test_loader_component_uses_the_animated_mark(self):
        self.assertIn("/loader.svg", text(PC / "ui.jsx"))
        self.assertTrue((ROOT / "web" / "loader.svg").exists())

    def test_no_plain_text_loading_states_left(self):
        bad = []
        for f in PC.glob("*.jsx"):
            for i, ln in enumerate(text(f).splitlines(), 1):
                if re.search(r'className="muted[^"]*">\s*(Loading|Reading the server|Comparing|Checking)[^<]*…', ln):
                    bad.append(f"{f.name}:{i}")
        self.assertEqual(bad, [])

    def test_spinner_css_maps_to_the_mark(self):
        css = text(PC / "apple.css")
        self.assertRegex(css, r"\.lt-spin[^{]*\{[^}]*loader\.svg")

    def test_every_used_loader_is_imported(self):
        for f in PC.glob("*.jsx"):
            s = text(f)
            if "<Loader" in s and f.name != "ui.jsx":
                self.assertRegex(s, r"import \{[^}]*\bLoader\b[^}]*\} from '\./ui\.jsx'", f.name)


class Bundle(unittest.TestCase):
    """web/app is committed and served as is: it must contain what the sources say."""
    def bundle(self):
        return "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in (ROOT / "web" / "app").glob("*.js"))

    def test_new_features_are_in_the_build(self):
        b = self.bundle()
        for needle in ("Run on this PC", "Clean test data (PC)", "Choose settings file"):
            self.assertIn(needle, b, needle)

    def test_every_chunk_the_page_loads_is_committed(self):
        """A new chunk that was built but not added to Git leaves a blank page in every fresh clone (it happened: `git commit -a` does not add new files)."""
        import subprocess
        app = ROOT / "web" / "app"
        need, todo = set(), ["main.js"]
        while todo:
            f = todo.pop()
            if f in need:
                continue
            need.add(f)
            self.assertTrue((app / f).is_file(), f"{f} is imported but does not exist: run `npm run build` in web-src")
            todo += re.findall(r"chunk-[A-Z0-9]+\.js", text(app / f))
        have = {p.name for p in app.glob("*.js")}
        self.assertEqual(have - need, set(), "chunks nothing imports: a leftover of an old build")
        r = subprocess.run(["git", "ls-files", "web/app"], cwd=ROOT, capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip():  # in a checkout: every one of them is in Git
            tracked = {x.rsplit("/", 1)[-1] for x in r.stdout.split()}
            self.assertEqual(need - tracked, set(), "built but not added to Git")

    def test_no_dev_leftovers(self):
        b = self.bundle()
        self.assertNotIn("localhost:3000", b)
        self.assertNotIn("sourceMappingURL=data:", b)


class Splash(unittest.TestCase):
    def test_snapshot_lists_every_service(self):
        import launcher
        launcher.STATUS.update({n: "waiting" for n in launcher.ORDER})
        launcher.STATUS[launcher.ORDER[0]] = "ready"
        launcher.STATUS[launcher.ORDER[1]] = "starting"
        launcher.LAST[launcher.ORDER[1]] = "loading models"
        s = launcher.snapshot()
        self.assertEqual(s["total"], len(launcher.ORDER) + 1)  # + Docker Desktop
        self.assertEqual(s["done"], 1)
        self.assertEqual(s["items"][1]["last"], "loading models")
        self.assertEqual(s["items"][0]["last"], "")
        for i in s["items"]:
            self.assertTrue(i["label"] and i["label"] != i["name"] or i["name"] == i["label"])
            self.assertIn(i["state"], ("waiting", "starting", "ready", "failed"))

    def test_labels_are_plain_language(self):
        import launcher
        for n in [*launcher.ORDER, "docker"]:
            self.assertIn(n, launcher.LABELS)


if __name__ == "__main__":
    unittest.main()
