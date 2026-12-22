"""Second accessibility pass, checked without a browser: what a keyboard or screen-reader user
meets on the window and on the phone page (roles that don't take a control's meaning away, toasts
that wait, sliders that say what their number means, the edge of a field, the phone's focus ring,
reduced motion and the size of a target on a phone)."""

import re
import unittest
from pathlib import Path

from tests.test_ui_a11y import CSS, JS, calls, attrs_and_children, contrast, declarations, root_colors, light_colors, DARK_BLOCK

UI = Path(__file__).parent.parent / "glowstage" / "ui"
PHONE = (UI / "phone.html").read_text(encoding="utf-8")
PHONE_STYLE = PHONE[PHONE.index("<style>"):PHONE.index("</style>")]
PHONE_SCRIPT = PHONE[PHONE.index("<script>"):PHONE.rindex("</script>")]


def phone_colors() -> dict[str, str]:
    root = re.search(r":root\s*\{(.*?)\}", PHONE_STYLE, re.S).group(1)
    return dict(re.findall(r"--([a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\b", root))


class RolesKeepTheirMeaning(unittest.TestCase):
    def test_a_button_only_takes_a_role_that_is_still_a_choice(self):
        """role="listitem" (or "button" again) on a <button> takes away that it can be pressed: wrap it in the list item instead."""
        for name, source in JS.items():
            for _, _, call in calls(source, "button"):
                role = re.search(r'role:\s*"(\w+)"', attrs_and_children(call)[0])
                if role:
                    with self.subTest(file=name, call=call[:80]):
                        self.assertIn(role.group(1), ("radio", "tab", "switch", "menuitem", "checkbox"))

    def test_the_undo_history_rows_are_list_items_around_buttons(self):
        app = JS["app.js"]
        row = app[app.index("async function openHistory("):]
        row = row[:row.index("const content")]
        self.assertRegex(row, r'h\("div",\s*\{\s*class: "history-row",\s*role:\s*"listitem"\s*\}')       # (the list item holds a button, it is not one)
        self.assertRegex(row, r'h\("button",\s*\{\s*class: "btn btn-sm btn-quiet history-act",\s*type: "button"')

    def test_a_canvas_that_only_decorates_a_card_is_hidden(self):
        self.assertRegex(JS["app.js"], r'h\("canvas",\s*\{\s*height:\s*"14",\s*"aria-hidden":\s*"true"\s*\}')

    def test_every_dialog_is_made_by_the_shared_window_or_is_the_search_box(self):
        """One place handles Escape, the focus trap and the way back: a new dialog is either openModal() or the search box (its own Escape and way back)."""
        found = []
        for name, source in JS.items():
            for _, _, call in calls(source, "div"):
                if re.search(r'role:\s*"dialog"', attrs_and_children(call)[0]):
                    found.append(name)
        self.assertEqual(found, ["app.js"])                              # the search box
        app = JS["app.js"]
        search = app[app.index("function buildSearch()"):app.index("function renderSearch()")]
        self.assertIn('e.key === "Escape"', search)
        self.assertIn("closeSearch()", search)
        self.assertIn("QS.from", app[app.index("function closeSearch()"):])


class ToastsWait(unittest.TestCase):
    def test_a_toast_stays_while_you_point_at_it_or_tab_into_it(self):
        app = JS["app.js"]
        toast = app[app.index("function toast("):app.index("/* ===== Undo")]
        for event in ("mouseenter", "mouseleave", "focusin", "focusout"):
            self.assertIn(event, toast)
        self.assertIn("clearTimeout(timer)", toast)


class FieldEdges(unittest.TestCase):
    """The border is what shows where a field is: 3:1 against what it sits on (WCAG 1.4.11), in both looks and on the phone."""
    SURFACES = ("bg", "side", "card", "card-2", "hover")

    def test_the_dark_edge_is_a_color_not_a_faint_line(self):
        dark = declarations(DARK_BLOCK)
        self.assertRegex(dark["edge"], r"^#[0-9a-fA-F]{6}$")
        colors = root_colors()
        edge = dark["edge"]
        for surface in self.SURFACES:
            with self.subTest(surface=surface):
                self.assertGreaterEqual(contrast(edge, colors[surface]), 3.0)

    def test_the_light_edge_is_still_enough(self):
        colors = light_colors()
        for surface in self.SURFACES:
            with self.subTest(surface=surface):
                self.assertGreaterEqual(contrast(colors["edge"], colors[surface]), 3.0)

    def test_fields_use_the_edge(self):
        for selector in (r"\.text-input", r"\.code-box"):
            with self.subTest(selector=selector):
                self.assertRegex(CSS, selector + r"[^{]*\{[^}]*border:\s*1px solid var\(--edge\)")
        self.assertRegex(CSS, r"(?m)^select\s*\{[^}]*border:\s*1px solid var\(--edge\)")

    def test_the_phones_text_field_edge(self):
        c = phone_colors()
        self.assertIn("edge", c)
        for surface in ("card", "card-2"):
            with self.subTest(surface=surface):
                self.assertGreaterEqual(contrast(c["edge"], c[surface]), 3.0)
        self.assertRegex(PHONE_STYLE, r"\.save-row input\s*\{[^}]*border:\s*1px solid var\(--edge\)")


class PhoneContrast(unittest.TestCase):
    def test_text_on_every_surface(self):
        c = phone_colors()
        for text in ("text", "muted", "danger", "warn"):
            for surface in ("bg", "card", "card-2"):
                with self.subTest(text=text, surface=surface):
                    self.assertGreaterEqual(contrast(c[text], c[surface]), 4.5)

    def test_buttons_and_the_banner(self):
        c = phone_colors()
        self.assertGreaterEqual(contrast(c["primary-ink"], c["primary"]), 4.5)
        self.assertGreaterEqual(contrast(c["on-warn"], c["warn"]), 4.5)
        self.assertGreaterEqual(contrast("#ffb3aa", "#2c1b1c"), 4.5)           # the banner
        self.assertGreaterEqual(contrast("#ffc58f", "#2b1f12"), 4.5)           # and its color-blind friendly one

    def test_the_color_blind_friendly_orange_still_reads(self):
        c = phone_colors()
        orange = re.search(r"body\.cb\s*\{\s*--danger:\s*(#[0-9a-fA-F]{6})", PHONE_STYLE).group(1)
        for surface in ("bg", "card", "card-2"):
            self.assertGreaterEqual(contrast(orange, c[surface]), 4.5)


class PhonePage(unittest.TestCase):
    def test_one_focus_ring_for_everything_you_can_tab_to(self):
        self.assertRegex(PHONE_STYLE, r"(?m)^\s*:focus-visible\s*\{\s*outline:\s*2px solid")

    def test_outline_none_is_only_for_a_title_the_script_focuses(self):
        rules = re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", PHONE_STYLE, flags=re.S))
        for selector, body in rules:
            if re.search(r"outline:\s*none", body):
                self.assertEqual(selector.strip(), "h2:focus")

    def test_reduced_motion_stops_the_pages_own_motion(self):
        block = re.search(r"@media \(prefers-reduced-motion: reduce\)\s*\{(.*?)\n  \}", PHONE_STYLE, re.S).group(1)
        self.assertIn("transition: none", block)
        self.assertIn("animation: none", block)
        self.assertIn("transform: none", block)                  # (a pressed button no longer shrinks)

    def test_targets_are_44_pixels_or_more(self):
        """Every button class on the page is at least 44 px high (a thumb, not a pointer); the big round power button 64."""
        rules = dict((s.strip(), b) for s, b in re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", PHONE_STYLE, flags=re.S)))

        def size(selector, prop):
            m = re.search(prop + r":\s*(\d+)px", rules[selector])
            return int(m.group(1)) if m else 0

        for selector in (".preset", ".btn", ".chip", ".note-line .chip", ".done-big", ".last-change", ".save-row input"):
            with self.subTest(selector=selector):
                self.assertGreaterEqual(size(selector, "min-height"), 44)
        for selector in (".switch", ".color"):
            with self.subTest(selector=selector):
                self.assertGreaterEqual(size(selector, "height"), 44)
        self.assertGreaterEqual(size(".item-main", "min-height"), 44)                # (a light's row: its color, name and state)
        self.assertGreaterEqual(size(".switch", "width"), 44)
        self.assertGreaterEqual(size(".power", "width"), 44)

    def test_every_slider_says_what_its_number_is(self):
        self.assertIn("function sliderText(", PHONE_SCRIPT)
        self.assertRegex(PHONE_SCRIPT, r"aria-valuetext")
        self.assertIn('sliderText($("bright"), "brightness")', PHONE_SCRIPT)                 # when the state comes in
        self.assertIn('sliderText(e.target, "brightness")', PHONE_SCRIPT)                    # and while you drag
        self.assertIn("sliderText(range, `brightness, ${label}`)", PHONE_SCRIPT)             # the same for a light's row and a group's
        self.assertIn("sliderText(r.range, `brightness, ${r.label}`)", PHONE_SCRIPT)

    def test_text_in_a_live_region_is_only_written_when_it_changes(self):
        """The page asks the PC every few seconds: the banner and the sound note are read out again at every write of the same words."""
        self.assertIn("function setText(", PHONE_SCRIPT)
        self.assertIn('setText($("banner"), text || "")', PHONE_SCRIPT)
        self.assertIn('setText($("sound-note"),', PHONE_SCRIPT)
        for region in ("sound-note", "photo-note"):
            self.assertIn(f'id="{region}"', PHONE)
        for ticking in ("countdown-list", "countdown-ring"):
            self.assertNotRegex(PHONE, rf'id="{ticking}"[^>]*(aria-live|role="(status|alert)")')

    def test_the_banner_is_the_only_alert(self):
        self.assertEqual(len(re.findall(r'role="alert"', PHONE)), 1)
        self.assertNotIn('role = "alert"', PHONE_SCRIPT)

    def test_icon_only_buttons_and_switches_have_names(self):
        self.assertRegex(PHONE, r'<button class="power" id="power" type="button" aria-label="[^"]+"')
        self.assertIn('dotBtn.setAttribute("aria-label", `Color of ${label}`)', PHONE_SCRIPT)
        self.assertIn('sw.setAttribute("aria-label", `${label} on`)', PHONE_SCRIPT)
        self.assertIn('b.setAttribute("aria-label", name)', PHONE_SCRIPT)                     # the quick colors
        self.assertRegex(PHONE, r'id="sound"[^>]*role="switch" aria-checked="false" aria-labelledby="sound-name"')


if __name__ == "__main__":
    unittest.main()
