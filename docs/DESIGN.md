# Immersa design rules

Immersa follows the three themes of Apple's Human Interface Guidelines and the "include just what is necessary" rule from the same document (a focused experience: keep the important things close, let the rest fall away).

1. **Clarity** - text is readable at every size, icons are precise, decoration is subtle. If an element has no clear job, remove it.
2. **Deference** - the interface never competes with the user's content (the architecture, the chat, the code). Few borders, no gradients for decoration, quiet colour; colour is for state (green passed, red failed, amber attention).
3. **Depth** - layers and motion explain hierarchy (a panel above the map, a window above the world), nothing moves just to move.

Sources used: Apple HIG "Design principles" and WWDC17 "Essential Design Principles" (developer.apple.com/design), Anthropic's `frontend-design` skill (github.com/anthropics/skills) for avoiding generic templated looks, and the Icons8 / Addy Osmani UI skills for keeping one icon pack per project.

## Icons

- **One icon set** for PC and VR: `web-src/src/icons.js` (thin outline glyphs, 24x24 grid, 1.6 stroke, round ends, like SF Symbols). `docs/icons.png` shows all of them.
- PC uses `<Ico n="chat" />` (`pc/icons.jsx`), VR draws the very same paths on its canvas windows (`drawIco` in `vr/engine.js`).
- **No emoji** in the UI. A state is shown by an icon plus colour, never colour alone; where an icon adds nothing (a button that already says "Send") there is no icon.
- Typographic marks (`->`, `check`, `x`) are fine inside running text; decorative symbols are not.
- To add an icon: add one path to `ICONS`, keep the same stroke style, run `python3 -m unittest tests.test_design`.

## Themes and VR

- **Dark is the designed theme; light is derived from it** (`web-src/src/pc/theme.css`: the dark design inverted, pictures turned back). The top bar button cycles Auto (follows the system), Light, Dark; the choice is remembered (`web-src/src/theme.js`). Respects `prefers-reduced-motion`.
- **VR buttons get an icon from what they say** (`ICON_FOR` in `vr/engine.js`): Send, Talk, Stop, Close, Up, Import, Optimize, Arrange, Home, Risks, New, Refresh. Window headers show their icon as well.
