"""Design guard: no emoji in the interface sources, and every icon name that is used exists in the shared set."""
import re
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "web-src" / "src"
EMOJI = re.compile("[\U0001F000-\U0001FAFF⛔❌✅⏪⏸⏹⬆⬅➕✍✨⚙⚠]")
ALLOWED_LINES = ("m.text === '\U0001F4F7'",)  # the hidden marker of an image-only message (the server writes it)
ICONS = set(re.findall(r"^\s{2}(\w+): '", (SRC / "icons.js").read_text(encoding="utf-8"), re.M))
ICON_NAME = re.compile(r"""(?:<Ico n=["'](\w+)["']|\bicon: '(\w+)'|\.icon = '(\w+)'|\['#[0-9a-f]{6}', '(\w+)'\]|, '(\w+)', \{ w:)""")


def files():
    return [p for p in SRC.rglob("*") if p.suffix in (".js", ".jsx", ".css")]


class Design(unittest.TestCase):
    def test_no_emoji_in_the_interface(self):
        bad = []
        for p in files():
            for i, line in enumerate(p.read_text(encoding="utf-8").split("\n"), 1):
                if EMOJI.search(line) and not any(a in line for a in ALLOWED_LINES) and "// " not in line.split(EMOJI.search(line).group(0))[0]:
                    bad.append(f"{p.relative_to(SRC)}:{i}: {line.strip()[:80]}")
        # a few typographic warning marks stay inside text lines that the chat renderer turns into icons; list anything else
        bad = [b for b in bad if "ST = " not in b and "const k =" not in b and "level ===" not in b and "// Line-based" not in b]
        self.assertEqual(bad, [], "\n".join(bad))

    def test_every_icon_name_that_is_used_exists(self):
        used = set()
        for p in files():
            for m in ICON_NAME.finditer(p.read_text(encoding="utf-8")):
                used.update(x for x in m.groups() if x)
        known_not_icons = {"hub", "arch", "logic", "code", "devops", "servers", "optimize"}  # ids, not icon names
        missing = {u for u in used if u not in ICONS and u not in known_not_icons and not u.isdigit() and len(u) > 1}
        self.assertEqual(missing, set(), f"icons not in icons.js: {sorted(missing)}")

    def test_icon_paths_are_plain_svg_path_data(self):
        for n, d in re.findall(r"^\s{2}(\w+): '([^']+)'", (SRC / "icons.js").read_text(encoding="utf-8"), re.M):
            self.assertRegex(d, r"^[MmLlHhVvCcSsQqTtAaZz0-9eE\s.,\-]+$", n)
            self.assertTrue(d.startswith("M"), n)

    def test_interface_wiring(self):
        ui = (SRC / "pc/ui.jsx").read_text(encoding="utf-8")
        self.assertIn("function TestToast", ui)  # the notification on the right while tests run
        self.assertIn("<TestToast />", ui)
        panels = (SRC / "pc/panels.jsx").read_text(encoding="utf-8")
        self.assertIn("closest('.ls-list')", panels)  # the live list scrolls to its end inside the chat strip
        worlds = (SRC / "pc/worlds.jsx").read_text(encoding="utf-8")
        self.assertIn('role="tablist"', worlds)
        self.assertIn("ArrowRight", worlds)  # keyboard walk through the menu

    def tokens(self):
        t = (SRC / "pc/immersa.css").read_text(encoding="utf-8")
        both = [dict(re.findall(r"--([\w-]+): (#[0-9a-f]{3,6});", m)) for m in re.findall(r"^:root(?:\[data-theme=\"light\"\])? \{(.*?)^\}", t, re.M | re.S)]
        return both[0], both[1]

    def test_text_can_be_read_in_both_themes(self):
        def light(h):
            h = "".join(c * 2 for c in h[1:]) if len(h) == 4 else h[1:]
            v = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
            v = [x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4 for x in v]
            return .2126 * v[0] + .7152 * v[1] + .0722 * v[2]

        def ratio(a, b):
            a, b = sorted((light(a), light(b)), reverse=True)
            return (a + .05) / (b + .05)
        dark, day = self.tokens()
        self.assertEqual(set(dark), set(day))  # a value forgotten in one theme shows up as the colour of the other
        for name, t in (("dark", dark), ("light", day)):
            for ink in ("text", "mut", "mut2", "acc", "ok", "warn", "orange", "bad", "teal", "purple", "pink", "info"):
                for ground in ("bg", "panel", "panel2"):
                    self.assertGreaterEqual(ratio(t[ink], t[ground]), 4.5, f"{name}: {ink} on {ground}")
            for ground in ("ok", "bad"):
                self.assertGreaterEqual(ratio(t["on"], t[ground]), 4.5, f"{name}: on {ground}")

    def test_the_look_lives_in_one_place(self):
        m = (SRC / "main.jsx").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"import './(pc/[\w.]+css)'", m)[-1], "pc/immersa.css")  # loaded last
        self.assertNotIn("invert(", "".join(p.read_text(encoding="utf-8") for p in SRC.rglob("*.css")))  # the light theme is a real one
        web = SRC.parents[1] / "web" / "app"
        for f in re.findall(r"fonts/([\w-]+\.woff2)", (SRC / "pc/immersa.css").read_text(encoding="utf-8")):
            self.assertTrue((web / f).is_file(), f)  # the font comes with the program, not from the internet
        self.assertTrue((web / "golos-text-OFL.txt").is_file())


if __name__ == "__main__":
    unittest.main()
