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


if __name__ == "__main__":
    unittest.main()
