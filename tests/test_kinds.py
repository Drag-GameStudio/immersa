"""Immersa works on any code: the kind of a project, the architecture schema for it, and the web-only parts staying out of the other kinds."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("IMMERSA_FROZEN_TEST", "1")

from shared import kinds as K  # noqa: E402
from shared.schemas import CAT_LAYER, for_ai, normalize_board  # noqa: E402


def mk(files: dict[str, str]) -> Path:
    d = Path(tempfile.mkdtemp())
    for n, t in files.items():
        p = d / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(t, encoding="utf-8")
    return d


class Detect(unittest.TestCase):
    def check(self, files, kind):
        got = K.detect(mk(files))
        self.assertEqual(got[0], kind, got)

    def test_each_kind(self):
        self.check({"requirements.txt": "aiogram==3.0\nfastapi\n", "bot.py": "x"}, "bot")  # a bot with a webhook server is still a bot
        self.check({"requirements.txt": "fastapi\nuvicorn\n", "main.py": "x"}, "web")
        self.check({"package.json": '{"dependencies": {"react": "18", "vite": "5"}}', "src/App.jsx": "x"}, "web")
        self.check({"run.py": "print(1)"}, "script")
        self.check({"pyproject.toml": "[project.scripts]\nx = 'a:b'\n", "a.py": "x"}, "cli")
        self.check({"pyproject.toml": "[build-system]\nrequires = ['x']\n", "pkg/__init__.py": "x"}, "lib")
        self.check({"requirements.txt": "torch\nnumpy\n", "train.py": "x"}, "ml")
        self.check({"requirements.txt": "celery\n", "tasks.py": "x"}, "worker")
        self.check({"requirements.txt": "pygame\n", "game.py": "x"}, "app")
        self.check({"project.godot": "", "main.gd": "x"}, "app")
        self.check({"go.mod": "module x\nrequire github.com/spf13/cobra v1\n", "main.go": "x"}, "cli")

    def test_one_import_is_not_a_kind(self):
        self.check({"requirements.txt": "pandas\n", "report.py": "x"}, "script")  # a single data library does not make it an ML project

    def test_nothing_to_judge(self):
        self.assertEqual(K.detect(mk({})), ("", ""))
        self.assertEqual(K.detect(mk({"README.md": "hi"})), ("", ""))
        self.assertEqual(K.detect(ROOT / "no-such-folder"), ("", ""))

    def test_dependencies_folders_are_ignored(self):
        self.check({"node_modules/express/package.json": '{"dependencies": {"express": "4"}}', "run.js": "x"}, "script")


class Resolve(unittest.TestCase):
    def test_the_board_wins_then_the_guess_then_the_architecture(self):
        d = mk({"requirements.txt": "fastapi\n", "main.py": "x"})
        r = K.resolve({"kind": "bot"}, d)
        self.assertEqual((r["kind"], r["source"]), ("bot", "board"))  # a hand-picked kind is never overwritten by a guess
        r = K.resolve({}, d, ttl=0)
        self.assertEqual((r["kind"], r["source"]), ("web", "guess"))
        r = K.resolve({"cards": [{"category": "hosting"}]}, mk({}), ttl=0)
        self.assertEqual((r["kind"], r["source"]), ("web", "board"))  # an old project: its board already describes a web app
        self.assertEqual(K.resolve({}, mk({}), ttl=0)["kind"], "")  # nothing to judge from yet

    def test_web_only_features_never_hide_from_an_unknown_kind(self):
        self.assertTrue(K.is_web(""))
        self.assertTrue(K.is_web("web"))
        self.assertTrue(K.is_web("nonsense"))
        for k in ("bot", "script", "cli", "lib", "worker", "ml", "app", "other"):
            self.assertFalse(K.is_web(k), k)
        self.assertEqual(K.valid("Bot "), "bot")
        self.assertEqual(K.valid("x"), "")


class Schema(unittest.TestCase):
    def test_the_board_keeps_kind_and_role_categories(self):
        b = normalize_board({"kind": "bot", "cards": [
            {"id": "entry", "category": "entry", "name": "/start handler"}, {"id": "core", "category": "core", "name": "Dialog engine"},
            {"id": "data", "category": "data", "name": "SQLite"}, {"id": "ext", "category": "external", "name": "Telegram API"}],
            "links": [{"from": "entry", "to": "core", "kind": "event"}, {"from": "core", "to": "ext", "kind": "call"}]})
        self.assertEqual(b["kind"], "bot")
        self.assertEqual([c["layer"] for c in b["cards"]], [0, 2, 3, 3])  # entry -> logic -> data / external
        self.assertEqual(b["setups"], [])  # no hosting plans for a bot
        self.assertEqual(b["endpoints"], [])
        self.assertEqual({l["kind"] for l in b["links"]}, {"event", "call"})
        self.assertEqual(for_ai(b)["kind"], "bot")
        self.assertEqual(normalize_board({"kind": "banana"})["kind"], "")
        for role in ("entry", "core", "module", "data", "external", "config", "output"):
            self.assertIn(role, CAT_LAYER)

    def test_the_prompts_ask_for_it_and_stay_one_schema(self):
        from services.agent import prompts as P
        for needle in ('"kind":"web|bot|script|cli|lib|worker|ml|app|other"', "ROLE categories", "Only web apps get hosting, setups and endpoints"):
            self.assertIn(needle, P.SCHEMA + P.RULES)
        self.assertIn("command|handler", P.LOGIC_SCHEMA)
        p = {"title": "Bot", "workDir": str(mk({"requirements.txt": "aiogram\n", "bot.py": "x"})), "meta": {}}
        txt = P.kind_hint(p)
        self.assertIn("Bot", txt)
        self.assertIn("not a web app", txt)
        self.assertIn("ANY kind of code", P.kind_hint({"workDir": str(mk({}))}))
        self.assertNotIn("@KINDHINT@", P.analyze_prompt(p))


class Interface(unittest.TestCase):
    def test_wiring(self):
        core = (ROOT / "web-src/src/core.js").read_text(encoding="utf-8")
        self.assertIn("export const visibleWorlds", core)
        self.assertIn("WEB_ONLY = ['devops', 'servers', 'optimize']", core)
        self.assertIn("export function setKind", core)
        self.assertIn("if (!visibleWorlds().some(x => x.id === w)) return;", core)  # a hidden tab cannot be opened
        for role in ("entry:", "core:", "external:", "output:"):
            self.assertIn(role, core)
        self.assertIn("shown = C.visibleWorlds()", (ROOT / "web-src/src/pc/worlds.jsx").read_text(encoding="utf-8"))
        self.assertIn("C.visibleWorlds()", (ROOT / "web-src/src/vr/engine.js").read_text(encoding="utf-8"))
        pc = (ROOT / "web-src/src/pc/PcApp.jsx").read_text(encoding="utf-8")
        self.assertIn("function KindChip", pc)
        self.assertIn("C.isWeb() &&", pc)
        proj = (ROOT / "services/projects/app.py").read_text(encoding="utf-8")
        self.assertIn("KD.resolve", proj)


if __name__ == "__main__":
    unittest.main()
