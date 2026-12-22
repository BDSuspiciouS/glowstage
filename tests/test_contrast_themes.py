"""Windows' contrast themes (forced colors): the window and the phone page each have ONE forced-colors block that keeps
every control visible and its state readable. Windows drops backgrounds and shadows there, so anything that was
drawn only by them needs a border, an outline or a system color. These checks read the CSS; no browser is needed."""

import re
import unittest
from pathlib import Path

UI = Path(__file__).parent.parent / "glowstage" / "ui"
STYLE = (UI / "style.css").read_text(encoding="utf-8")
PHONE = (UI / "phone.html").read_text(encoding="utf-8")


def forced_blocks(text: str) -> list[str]:
    """The bodies of every `@media (forced-colors: active) { ... }` (matched by braces)."""
    out = []
    for m in re.finditer(r"@media\s*\(forced-colors:\s*active\)\s*\{", text):
        depth, i = 1, m.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            i += 1
        out.append(text[m.end():i - 1])
    return out


def strip_comments(text: str) -> str:
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def rules(block: str) -> list[tuple[list[str], str]]:
    """(selectors, body) of each rule in a block."""
    return [([s.strip() for s in sel.split(",") if s.strip()], body)
            for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", strip_comments(block))]


def selectors_with(block: str, declaration: str) -> set[str]:
    return {s for sels, body in rules(block) if declaration in body for s in sels}


# Components that must have a rule in the block: (name, a selector fragment that appears in it)
STYLE_COMPONENTS = {
    "Setup tabs and the color panel tabs": ".tabs button[aria-selected=\"true\"]",
    "segmented buttons": ".seg button[aria-checked=\"true\"]",
    "pop menu items": ".pop-item",
    "pop menu separator": ".pop-item.has-rule",
    "icon buttons and More": ".icon-btn",
    "switches": ".switch:checked::after",
    "sliders": ".slider",
    "kelvin track": ".kelvin-track",
    "light tiles": ".tile.is-selected",
    "tile power buttons": ".tile-power.is-on",
    "color swatches": ".swatch",
    "color chips": ".chip",
    "preset cards": ".preset.is-active",
    "preset art": ".preset-art",
    "status dots (Setup)": ".dev-dot",
    "live and badge dots": ".live-dot",
    "side navigation": ".nav-item[aria-current=\"page\"]",
    "Timers state dot": ".timers-state::before",
    "progress bar": ".progress > span",
    "tour steps": ".wizard-steps li",
    "tour places": ".wizard .seg button[aria-pressed=\"true\"]",
    "quick search": ".qs-row[aria-selected=\"true\"]",
    "quick search input": ".qs-input:focus-visible",
    "messages": ".toast",
    "focus": ":focus-visible",
    "color wheel handle": ".wheel-handle",
    "keyboard keys": ".paint-key",
    "QR code": ".phone-qr",
    "color inputs": "input[type=\"color\"]",
    "stage": ".plot-floor",
}
# Parts that need no rule of their own, and why (each name must still exist in the CSS)
STYLE_FINE = {
    ".fold": "the chevron is two borders in currentColor and Windows keeps borders and text color; open/closed is its rotation",
    ".set-tabs": "same buttons as .tabs, which has the rules",
    ".pop-menu": "its own 1px border stays; only its shadow goes",
    ".toggle-row": "text and a switch; the switch has the rules",
    ".btn-more": "a .btn (Windows draws buttons with an edge)",
    ".check-mark": "a border and a symbol; Windows keeps both",
    ".card": "has a 1px border",
    ".modal-card": "has a 1px border",
    ".sheet": "has a 1px border on its side",
    ".kelvin-thumb": "white border; no background carries meaning",
    ".dev-sub": "text",
}
STYLE_NONE_OK = {
    ".swatch", ".chip", ".pic-swatch", ".preset", ".preset-art", ".paint-key", ".kelvin-track", ".wheel-handle", ".brand-lamp",
    ".phone-qr", "input[type=\"color\"]",
    ".fx-dot", ".code-strip", ".code-run",       # (already there: a cover's dots, a scene's strip)
    ".pick-dot", ".turn-swatch",                 # (a light's color and a preset's cover in the lists you tick)
}

PHONE_COMPONENTS = {
    "tab bar": ".tab[aria-selected=true]",
    "switches": ".switch[aria-checked=true]::after",
    "pressed buttons": ".btn.is-on",
    "pressed chips": ".chip[aria-pressed=true]",
    "power button": ".power.is-on",
    "preset covers": ".preset.is-active",
    "color buttons": ".color[aria-pressed=true]",
    "light dots": ".dot",
    "photo strip": ".swatches",
    "sections and rows": "section",
    "Running now / messages": ".toast",
    "focus": ":focus-visible",
    "big Done button": "button.done-big",
}
PHONE_FINE = {
    ".running": "has a 1px border",
    ".ring-card": "has a border",
    ".banner": "has a border",
    ".item-main": "the chevron is a border in currentColor; open is its rotation",
    ".tabbar": "has a border on top",
}
PHONE_NONE_OK = {".preset", ".dot", ".color", ".swatches"}


class ForcedColors:
    """The same checks for both files."""

    text = ""
    components: dict = {}
    fine: dict = {}
    none_ok: set = set()

    def block(self) -> str:
        blocks = forced_blocks(self.text)
        self.assertEqual(len(blocks), 1, "exactly one forced-colors block")
        return blocks[0]

    def test_the_block_exists(self):
        self.assertTrue(self.block().strip())

    def test_every_component_has_a_rule(self):
        block = strip_comments(self.block())
        for name, fragment in self.components.items():
            with self.subTest(name):
                self.assertIn(fragment, block, f"{name}: no rule for {fragment} in the forced-colors block")

    def test_what_needs_no_rule_is_explained_and_exists(self):
        for selector, why in self.fine.items():
            with self.subTest(selector):
                self.assertTrue(why.strip())
                self.assertIn(selector, self.text, f"{selector} is listed as fine but is not in the file any more")

    def test_forced_color_adjust_none_only_where_color_is_the_content(self):
        found = selectors_with(self.block(), "forced-color-adjust: none")
        self.assertTrue(found)
        self.assertLessEqual(found, self.none_ok, f"forced-color-adjust: none on {sorted(found - self.none_ok)}")

    def test_focus_is_an_outline(self):
        block = self.block()
        bodies = [body for sels, body in rules(block) if ":focus-visible" in sels]
        self.assertTrue(bodies, "no :focus-visible rule in the block")
        for body in bodies:
            self.assertRegex(body, r"outline:\s*\d+px solid Highlight")
        # a focus mark drawn only with box-shadow disappears: every such rule outside the block must be covered by an outline
        outside = strip_comments(self.text.replace(block, ""))
        for sels, body in rules(outside):
            for sel in sels:
                if ":focus-visible" in sel and "box-shadow" in body and "outline" not in body:
                    self.assertTrue(
                        any(sel == s for s, b in [(s, b) for ss, b in rules(block) for s in ss] if "outline" in b),
                        f"{sel} is marked by a shadow only")

    def test_nothing_is_hidden_by_forced_colors_rules(self):
        # a rule in the block never removes an outline or an edge that the page relies on
        for sels, body in rules(self.block()):
            with self.subTest(sels):
                self.assertNotRegex(body, r"outline:\s*(none|0)\b")
                self.assertNotRegex(body, r"\bdisplay:\s*none\b")


class StyleCssForcedColors(ForcedColors, unittest.TestCase):
    text = STYLE
    components = STYLE_COMPONENTS
    fine = STYLE_FINE
    none_ok = STYLE_NONE_OK

    def test_the_old_rules_keep_their_meaning(self):
        block = strip_comments(self.block())
        for old in (".switch:checked { background: Highlight; }", ".slider-fill { background: Highlight; }",
                    ".dev-dot.is-on { background: Highlight; }", ".dev-dot.is-warn { background: Mark; border: 0; }",
                    ".day.is-on { background: Highlight; color: HighlightText; border-color: Highlight; }",
                    ".fx-dot, .code-strip, .code-run { forced-color-adjust: none; }"):
            self.assertIn(old, block)

    def test_the_selected_tab_and_pressed_buttons_use_highlight(self):
        for sel in (".tabs button[aria-selected=\"true\"]", "#arrange[aria-pressed=\"true\"]"):
            self.assertIn(sel, selectors_with(self.block(), "background: Highlight"))


class PhoneForcedColors(ForcedColors, unittest.TestCase):
    text = PHONE
    components = PHONE_COMPONENTS
    fine = PHONE_FINE
    none_ok = PHONE_NONE_OK

    def test_the_old_rules_keep_their_meaning(self):
        block = strip_comments(self.block())
        for old in (".switch::before { border: 2px solid ButtonText; }",
                    ".switch[aria-checked=true]::before { background: Highlight; border-color: ButtonText; }",
                    ".toast { border: 2px solid CanvasText; }",
                    ".tab[aria-selected=true] { box-shadow: none; border-top: 3px solid Highlight; }"):
            self.assertIn(old, block)

    def test_the_selected_tab_uses_highlight(self):
        self.assertIn(".tab[aria-selected=true]", selectors_with(self.block(), "background: Highlight"))


if __name__ == "__main__":
    unittest.main()
