"""Every on/off setting is the slide switch (class "switch", role "switch"); a checkbox is kept only
where it is a choice in a list of items. Static checks on setup.js, app.js and index.html."""

import re
import unittest
from pathlib import Path

UI = Path(__file__).parent.parent / "glowstage" / "ui"
SETUP = (UI / "setup.js").read_text(encoding="utf-8")
APP = (UI / "app.js").read_text(encoding="utf-8")
INDEX = (UI / "index.html").read_text(encoding="utf-8")
CSS = (UI / "style.css").read_text(encoding="utf-8")

# the checkboxes that stay: a choice in a list (which light types, which kinds of alert, which groups, which keys)
KEPT = [
    "(r.types || []).includes(k.id)",            # Razer: which kinds of device
    "s.types.includes(t.id)",                    # SteelSeries: which kinds of device
    "checked: !!k.on, onchange: e => save({ kinds",   # sound alerts: which events
    "fields.groups.includes(g.name)",            # Night: which groups play along
    "checked: which.includes(id)",               # lock keys: which keys
    "checked: more.includes(id)",                # game keys: which more keys
]


# ... and in app.js: the lights and the presets you tick in a list
APP_KEPT = [
    "checked: chosen.includes(p.name)",          # Presets in turn: which presets
    "hue-where-",                                # Import Hue scenes: which scenes
    "checked: ticked(d)",                        # lightPicker: which lights
]


def checkbox_calls(text):
    return [m.start() for m in re.finditer(r'h\("input", \{ type: "checkbox"', text)]


class OneSwitch(unittest.TestCase):
    def test_setup_checkboxes_left_are_list_choices(self):
        plain = []
        for at in checkbox_calls(SETUP):
            call = SETUP[at:at + 260]
            if 'class: "switch"' in call.split("onchange")[0] or call.startswith('h("input", { type: "checkbox", class: "switch"'):
                continue
            plain.append(call)
        self.assertEqual(len(plain), len(KEPT), plain)
        for call, marker in zip(plain, KEPT):
            self.assertIn(marker, call)

    def test_every_toggle_row_with_a_checkbox_uses_the_switch(self):
        for m in re.finditer(r'class: "toggle-row[^"]*"', SETUP):
            body = SETUP[m.start():m.start() + 700]
            nxt = body.find('h("label", { class: "toggle-row')
            body = body[:nxt] if nxt > 0 else body
            for c in re.finditer(r'type: "checkbox"(.{0,30})', body):
                if any(k.split(",")[0].split("onchange")[0].strip() in body for k in KEPT):
                    continue
                self.assertIn('class: "switch"', c.group(0), body[:200])

    def test_app_and_index_checkboxes_are_switches(self):
        plain = [APP[m.start():m.start() + 120] for m in re.finditer(r'type: "checkbox"', APP)]
        plain = [call for call in plain if 'class: "switch"' not in call[:60]]
        self.assertEqual(len(plain), len(APP_KEPT), plain)
        for call, marker in zip(plain, APP_KEPT):
            self.assertIn(marker, call)
        for m in re.finditer(r'<input[^>]*type="checkbox"[^>]*>', INDEX):
            self.assertIn('class="switch', m.group(0))
            self.assertIn('role="switch"', m.group(0))

    def test_h_gives_every_switch_its_role(self):
        self.assertIn('node.classList.contains("switch")) node.setAttribute("role", "switch")', APP)

    def test_one_switch_look_and_contrast_theme(self):
        self.assertEqual(len(re.findall(r"^\.switch \{", CSS, re.M)), 1)
        self.assertIn(".toggle-row > .switch { margin-left: auto; }", CSS)
        forced = CSS[CSS.index("@media (forced-colors: active)"):]
        self.assertIn(".switch:checked { background: Highlight; }", forced)
        self.assertIn(".switch::after", forced)


if __name__ == "__main__":
    unittest.main()
