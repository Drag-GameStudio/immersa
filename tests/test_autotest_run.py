"""Autotests project: the visual run reads suite -> helper -> system links from the board (nothing is executed) and the tab exists only for that kind."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "web-src" / "src"


def run(board: dict) -> dict:
    js = ("import {scenarios} from %s;\nconst b = JSON.parse(process.argv[1]);\nconsole.log(JSON.stringify(scenarios(b)));" % json.dumps((SRC / "autotest.js").as_uri()))
    out = subprocess.run(["node", "--input-type=module", "-e", js, json.dumps(board)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def card(i, cat):
    return {"id": i, "category": cat}


def link(a, b, label="", kind="call"):
    return {"from": a, "to": b, "label": label, "kind": kind}


BOARD = {
    "cards": [card("api_suite", "entry"), card("ui_suite", "entry"), card("client", "module"), card("shop", "external"),
              card("report", "output"), card("orphan", "core"), card("empty_suite", "entry")],
    "links": [link("api_suite", "client", "requests"), link("client", "shop", "GET /items"), link("ui_suite", "shop", "clicks"),
              link("api_suite", "report", "writes")],
}


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class Scenarios(unittest.TestCase):
    def test_paths_follow_the_links_from_each_suite(self):
        r = run(BOARD)
        paths = sorted(" > ".join(s["path"]) for s in r["list"])
        self.assertEqual(paths, ["api_suite > client > shop", "api_suite > report", "ui_suite > shop"])
        s = next(x for x in r["list"] if x["target"] == "shop" and x["suite"] == "api_suite")
        self.assertEqual(s["via"], ["requests", "GET /items"])

    def test_suite_without_links_and_code_no_test_reaches_are_reported(self):
        r = run(BOARD)
        self.assertEqual(r["idle"], ["empty_suite"])
        self.assertEqual(r["uncovered"], ["orphan"])

    def test_indexes_are_sequential(self):
        self.assertEqual([s["i"] for s in run(BOARD)["list"]], [0, 1, 2])

    def test_cycles_do_not_loop_forever(self):
        b = {"cards": [card("t", "entry"), card("a", "module"), card("b", "module")],
             "links": [link("t", "a"), link("a", "b"), link("b", "a")]}
        r = run(b)
        self.assertEqual([s["path"] for s in r["list"]], [["t", "a", "b"]])

    def test_without_an_entry_card_the_cards_nothing_points_to_are_the_suites(self):
        b = {"cards": [card("x", "module"), card("y", "module")], "links": [link("x", "y")]}
        self.assertEqual([s["path"] for s in run(b)["list"]], [["x", "y"]])

    def test_empty_and_broken_boards(self):
        self.assertEqual(run({"cards": [], "links": []}), {"list": [], "idle": [], "uncovered": []})
        b = {"cards": [card("t", "entry")], "links": [link("t", "ghost"), link("t", "t")]}
        self.assertEqual(run(b)["list"], [])

    def test_wide_fan_out_is_capped(self):
        cards = [card("t", "entry")] + [card(f"m{i}", "module") for i in range(30)]
        r = run({"cards": cards, "links": [link("t", f"m{i}") for i in range(30)]})
        self.assertEqual(len(r["list"]), 8)


class Wiring(unittest.TestCase):
    def test_tab_is_for_autotests_only_and_is_wired_end_to_end(self):
        app = (SRC / "pc" / "PcApp.jsx").read_text(encoding="utf-8")
        self.assertIn("C.isTests() &&", app)
        self.assertIn("<TestRunPanel />", app)
        core = (SRC / "core.js").read_text(encoding="utf-8")
        self.assertIn("projectKind() === 'tests'", core)
        graph = (SRC / "pc" / "Graph.jsx").read_text(encoding="utf-8")
        panels = (SRC / "pc" / "panels.jsx").read_text(encoding="utf-8")
        self.assertIn("'traceScenario'", graph)
        self.assertIn("emit('traceScenario'", panels)
        self.assertIn("nothing is executed", graph)

    def test_built_bundle_contains_the_tab(self):
        js = "".join(p.read_text(encoding="utf-8", errors="ignore") for p in (ROOT / "web" / "app").glob("*.js"))
        self.assertIn("traceScenario", js)

    def test_ai_is_told_to_link_suites_to_what_they_check(self):
        from shared import kinds
        self.assertIn("Test run", kinds.KINDS["tests"]["hint"])


if __name__ == "__main__":
    unittest.main()
