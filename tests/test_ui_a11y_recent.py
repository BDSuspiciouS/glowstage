"""Accessibility of what was added to the window after 0.9.12, read as text (no browser): the album colors note, the light
show's album choice, "Same as another light", the Import Hue scenes window, the Setup rows and sub-headings, the schedule
entries (fade off, lights, glide, wake, leeway, skip), the Nanoleaf touch block, the WLED segments box, the busy note and
the phone page's busy switch and toast, and Windows' high-contrast colors for the parts that carry meaning by color."""

import re
import unittest
from pathlib import Path

UI = Path(__file__).parent.parent / "glowstage" / "ui"
INDEX = (UI / "index.html").read_text(encoding="utf-8")
CSS = (UI / "style.css").read_text(encoding="utf-8")
APP = (UI / "app.js").read_text(encoding="utf-8")
SETUP = (UI / "setup.js").read_text(encoding="utf-8")
PHONE = (UI / "phone.html").read_text(encoding="utf-8")


def between(source: str, start: str, end: str) -> str:
    at = source.index(start)
    return source[at:source.index(end, at + len(start))]


def forced_colors() -> str:
    return between(CSS, "@media (forced-colors: active) {", "\n}\n")


class AlbumColors(unittest.TestCase):
    def test_the_now_playing_text_is_the_live_region_and_the_dots_are_not(self):
        """The song is announced when it changes; the cover's colors (a row of dots) are not read out with it each time."""
        for now, dots in (("show-album-now", "show-album-dots"), ("fx-album-now", "fx-album-dots")):
            with self.subTest(now=now):
                self.assertRegex(INDEX, rf'<span id="{now}" role="status">')
                self.assertNotRegex(INDEX, r'<p class="hint[^"]*" role="status"><span id="' + now)
                self.assertIn(f'<span id="{dots}"></span>', INDEX)

    def test_the_dots_are_redrawn_only_when_the_colors_change(self):
        body = between(APP, "function albumDots(", "\n}\n")
        self.assertIn("dataset.sig", body)
        self.assertIn('role: "img"', body)
        self.assertIn("aria-label", body)
        self.assertNotRegex(APP, r'fill\(\$\("#(fx|show)-album-dots"\)')        # (never straight into the live area on each refresh)
        self.assertEqual(APP.count("albumDots($("), 2)

    def test_the_choice_in_the_show_is_a_radio_in_the_same_group(self):
        group = between(INDEX, 'aria-label="Colors of the show"', "</div>")
        self.assertIn('id="show-colors-album" type="button" role="radio" aria-checked="false"', group)
        self.assertIn("From the album cover", group)
        self.assertIn('setAttribute("aria-checked", String(album))', APP)
        self.assertIn("rovingRadios($(\"#show-colors-music\").parentElement)", APP)


class SameAsAnotherLight(unittest.TestCase):
    def test_the_picker_name_starts_with_what_the_row_says(self):
        self.assertIn('<span class="field-label">Same as</span>', INDEX)
        self.assertIn('id="fx-follow-pick" aria-label="Same as: the light to show the look of"', INDEX)

    def test_a_light_that_cannot_be_followed_says_why_in_words(self):
        self.assertIn('" (already follows this light)"', APP)
        self.assertIn('" (offline)"', APP)
        self.assertIn('"(light removed)"', APP)


class HueScenes(unittest.TestCase):
    BODY = between(APP, "async function openHueScenes()", "function renderQuickPresets")

    def test_the_window_has_a_title_and_a_status_while_it_loads(self):
        self.assertIn('title: "Import Hue scenes"', self.BODY)
        self.assertRegex(self.BODY, r'Asking your Hue bridge for its scenes…')
        self.assertRegex(self.BODY, r'role: "status", text: "Asking your Hue bridge')

    def test_every_scene_has_a_named_checkbox_with_its_details(self):
        self.assertIn('"aria-label": label', self.BODY)
        self.assertIn('"aria-describedby": `hue-where-${boxes.size}`', self.BODY)
        self.assertIn("id: `hue-where-${boxes.size - 1}`", self.BODY)
        self.assertIn("disabled: !here", self.BODY)
        self.assertIn("none of its lights are in Glowstage", self.BODY)           # (a scene that cannot be ticked says why in text)

    def test_all_and_none_say_their_visible_word_first(self):
        self.assertIn('text: "All", "aria-label": "All: tick every scene"', self.BODY)
        self.assertIn('text: "None", "aria-label": "None: tick no scene"', self.BODY)

    def test_the_count_is_announced_and_the_error_is_an_alert(self):
        self.assertRegex(self.BODY, r'id: "hue-count", role: "status"')
        self.assertIn('role: "alert"', self.BODY)

    def test_focus_always_lands_inside_the_window(self):
        """Import is off until a scene is ticked, so it can't take the focus: the first scene does, or Cancel when there are none."""
        self.assertIn("first.focus()", self.BODY)
        self.assertEqual(self.BODY.count('$("#modal-cancel").focus()'), 2)       # (the error, and a bridge without scenes)

    def test_a_long_scene_name_can_be_read_in_full(self):
        self.assertIn('class: "check-name", text: s.name, title: s.name', self.BODY)

    def test_the_button_that_opens_it_is_a_named_button(self):
        self.assertRegex(INDEX, r'<button id="hue-scenes" class="btn" type="button" hidden[^>]*>[^<]*<svg aria-hidden="true"[^>]*>.*?</svg>Import Hue scenes</button>')


class SetupRows(unittest.TestCase):
    def test_the_busy_light_picker_starts_with_the_visible_words(self):
        self.assertIn('"aria-label": "You\'re busy: the light that shows it (Show when I\'m busy)"', SETUP)

    def test_the_say_it_now_buttons_are_a_named_group(self):
        self.assertRegex(SETUP, r'class: "form-actions", style: "margin:0", role: "group", "aria-label": "Say it now"')

    def test_every_sub_heading_is_a_real_heading(self):
        subs = re.findall(r'h\("h4", \{ class: "set-sub", text: "([^"]+)"', SETUP)
        for name in ("A look for each OBS scene",
                     "Look and comfort", "Starting and closing", "Updates", "Help and about"):
            with self.subTest(heading=name):
                self.assertIn(name, subs)
        self.assertRegex(CSS, r"\.set-sub\s*\{[^}]*font-weight: 600")

    def test_the_color_and_light_pickers_of_a_sound_kind_name_the_sound(self):
        self.assertIn('"aria-label": `Color for ${k.label.toLowerCase()}`', SETUP)
        self.assertIn('"aria-label": `Lights for ${k.label.toLowerCase()}`', SETUP)
        self.assertIn('"aria-label": `Test the light for ${k.label.toLowerCase()}`', SETUP)

    def test_the_color_of_a_sound_is_never_only_a_border(self):
        self.assertIn('colors.map(([v, t]) => h("option", { value: v, text: t', SETUP)       # (every color has a name in the list)

    def test_the_clap_test_says_what_it_heard_in_a_status_and_names_its_button(self):
        body = between(SETUP, "function clapRows()", "/* On air with OBS Studio")
        self.assertIn('role: "status", "aria-live": "polite"', body)
        self.assertIn('"Stop test of clapping"', body)
        self.assertIn("Test: listen for two claps", body)             # (starts with the visible word)

    def test_the_wled_and_nanoleaf_controls_name_their_light(self):
        self.assertIn('"aria-label": `Use the segments of ${d.name} as separate lights`', SETUP)
        self.assertIn('role: "group", "aria-label": `Touch actions of ${d.name}`', SETUP)
        self.assertIn('"aria-label": `Touch actions on ${d.name}`', SETUP)
        self.assertIn('"aria-label": `${label} on ${d.name}`', SETUP)

    def test_signal_key_pickers_name_their_signal(self):
        self.assertIn('return keyPick(`${sig.label}:`, sig.setting, keys, now || "", `Key for ${sig.label.toLowerCase()}`);', SETUP)
        self.assertIn('"aria-label": aria, onchange: e => saveKeySetting(key', SETUP)

    def test_text_and_control_size_has_a_name_and_a_hint(self):
        self.assertIn('"aria-label": "Text and control size"', SETUP)
        self.assertIn("Ctrl+= and Ctrl+- step through the sizes", SETUP)


class ScheduleEntries(unittest.TestCase):
    ROW = between(SETUP, "const row = (s, i) => h(\"div\", { class: \"sched-row\"", "return h(\"section\", { class: \"set-section\", id: \"set-schedule\"")

    def test_an_entry_is_a_named_group_so_its_controls_are_not_all_called_the_same(self):
        self.assertIn('role: "group", "aria-label": `Schedule entry ${i + 1}, ${s.time}`', self.ROW)

    def test_each_new_control_has_its_own_name(self):
        for name in ("How fast the preset arrives", "Preset after the wake-up", "Which lights", "How exact the time is"):
            with self.subTest(name=name):
                self.assertIn(f'"aria-label": "{name}"', self.ROW)

    def test_skip_buttons_start_with_their_visible_words_and_say_which_entry(self):
        self.assertIn('text: "Skip the next one", "aria-label": `Skip the next one at ${s.time}`', self.ROW)
        self.assertIn('text: "Undo skip", "aria-label": `Undo skip of ${s.time}`', self.ROW)

    def test_what_a_schedule_will_do_is_written_out_not_only_set_in_a_control(self):
        for text in ("your lights start fading", "your lights start changing", "Skips ", "The time changes a little each day", "(preset removed)", "(group removed)"):
            with self.subTest(text=text):
                self.assertIn(text, SETUP)

    def test_a_paused_or_finished_entry_is_more_than_faded(self):
        self.assertIn('title: s.enabled !== false ? "On" : "Paused"', self.ROW)
        self.assertIn('"aria-label": "On"', self.ROW)

    def test_selects_give_way_instead_of_widening_the_row(self):
        self.assertRegex(CSS, r"\.auto-look\s*\{\s*flex:\s*0 1 220px;\s*min-width:\s*0")


class WhatsSwitchedOn(unittest.TestCase):
    BODY = between(APP, "function automaticRow(", "/* ===== end of What's switched on")

    def test_the_skip_button_names_what_it_skips_and_starts_with_its_words(self):
        self.assertIn('text: "Skip the next one", "aria-label": "Skip the next one"', self.BODY)
        self.assertIn('skip.setAttribute("aria-label", `Skip the next one: ${it().skip.label}`)', self.BODY)

    def test_the_window_is_titled_and_a_list_of_items(self):
        self.assertIn('title: "What\'s switched on"', self.BODY)
        self.assertIn('role: "list", "aria-label": "Everything automatic that is on"', self.BODY)
        self.assertIn('role: "listitem"', self.BODY)

    def test_the_result_of_skipping_is_announced(self):
        self.assertIn("toast(`Skipped: ${it.skip.label}.`)", self.BODY)
        self.assertIn('toast((r && r.error) || "Couldn\'t skip it", true)', self.BODY)

    def test_buttons_wrap_and_stay_big_enough(self):
        self.assertRegex(CSS, r"\.automatic-buttons\s*\{[^}]*flex-wrap:\s*wrap")
        self.assertRegex(CSS, r"\.btn\.btn-sm\s*\{[^}]*height:\s*(3\d|[4-9]\d)px")


class HomeNotes(unittest.TestCase):
    def test_the_dropping_off_note_is_a_status_with_a_heading_and_named_buttons(self):
        body = between(APP, "function dropsNote(", "\nfunction renderHomeNotes")
        self.assertIn('role: "status"', body)
        self.assertIn('role: "heading", "aria-level": "2"', body)
        self.assertIn('text: "What to do",', body)
        self.assertIn('"aria-label": many ? "What to do about the lights that keep dropping off"', body)
        self.assertIn('text: "Close", "aria-label": "Close this note"', body)

    def test_the_advice_window_is_a_titled_dialog_with_a_list(self):
        body = between(APP, "function openDropAdvice(", "\nfunction dropsNote")
        self.assertIn("title:", body)
        self.assertIn('role: "list", "aria-label": "Lights that drop off"', body)
        self.assertIn('cancelText: "Close"', body)

    def test_the_note_is_rebuilt_only_when_what_it_says_changes(self):
        sig = between(APP, "const sig = JSON.stringify([asking", "if (host.dataset.sig === sig) return;")
        self.assertIn("showDrops && dropping.map(", sig)
        self.assertIn("busyNow && [busyNow.text, busyNow.until]", sig)

    def test_the_busy_note_is_a_status_with_a_named_button_and_words_not_only_red(self):
        body = between(APP, 'busyNow ? h("div", { class: "note card note-busy", role: "status" }', "auto ? h(")
        self.assertIn('text: "I\'m free"', body)
        self.assertIn(" is red", body)
        self.assertIn("Your busy key is lit", body)


class Dialogs(unittest.TestCase):
    def test_one_window_for_all_of_them_traps_focus_and_gives_it_back(self):
        self.assertRegex(INDEX, r'role="dialog" aria-modal="true" aria-labelledby="modal-title"')
        self.assertIn("giveFocusBack(modalFrom, modalBack)", APP)
        self.assertIn('e.key === "Escape"', APP)

    def test_the_new_windows_use_it(self):
        for opener in ("openHueScenes", "openDropAdvice", "openAutomatic"):
            with self.subTest(opener=opener):
                body = between(APP, f"function {opener}(", "\n}\n")
                self.assertIn("openModal({", body)
                self.assertIn("title:", body)


class HighContrast(unittest.TestCase):
    def test_a_cover_dots_and_a_scene_strip_keep_their_colors_and_an_edge(self):
        block = forced_colors()
        self.assertRegex(block, r"\.fx-dot,\s*\.code-strip,\s*\.code-run\s*\{\s*forced-color-adjust:\s*none")
        self.assertRegex(block, r"\.fx-dot\s*\{\s*border:\s*1px solid CanvasText")
        self.assertRegex(block, r"\.code-strip\s*\{\s*border:\s*1px solid CanvasText")

    def test_status_dots_keep_a_shape_that_differs(self):
        block = forced_colors()
        self.assertRegex(block, r"\.dev-dot\s*\{\s*border:\s*2px solid CanvasText")
        self.assertRegex(block, r"\.dev-dot\.is-on\s*\{\s*background:\s*Highlight")
        self.assertRegex(block, r"\.dev-dot\.is-warn\s*\{[^}]*background:\s*Mark")
        self.assertRegex(CSS, r"\.dev-dot\.is-warn\s*\{[^}]*clip-path:\s*polygon")        # (a triangle: not the color alone)

    def test_a_picked_day_still_shows(self):
        self.assertRegex(forced_colors(), r"\.day\.is-on\s*\{\s*background:\s*Highlight;\s*color:\s*HighlightText")

    def test_switches_and_choices_were_already_covered(self):
        block = forced_colors()
        self.assertIn(".switch:checked { background: Highlight; }", block)
        self.assertIn('.seg button[aria-checked="true"]', block)

    def test_the_focus_ring_is_global(self):
        self.assertRegex(CSS, r"(?m)^:focus-visible\s*\{\s*outline:\s*2px solid")


class PhonePage(unittest.TestCase):
    def test_the_busy_switch_is_a_real_switch_named_by_its_text(self):
        self.assertRegex(PHONE, r'<h2 id="busy-name">Busy</h2><p class="part-line" id="busy-note" aria-live="polite"></p></div>\s*<button class="switch" id="busy" type="button" role="switch" aria-checked="false" aria-labelledby="busy-name"')
        self.assertIn('$("busy").setAttribute("aria-checked", String(busy.state === "busy"))', PHONE)
        self.assertIn('$("busy").disabled = !busy.on', PHONE)

    def test_the_busy_section_has_a_heading_and_its_state_in_words(self):
        section = between(PHONE, '<h2 id="busy-name">Busy</h2>', "</section>")
        self.assertIn('id="busy-note" aria-live="polite"', section)
        self.assertIn('"You\'re free"', PHONE)
        self.assertIn("Choose the light that shows it in Setup on the PC.", PHONE)       # (why the switch is off)

    def test_the_toast_is_a_status_and_a_quick_action_says_what_it_did(self):
        self.assertIn('<div class="toast" id="toast" role="status"></div>', PHONE)
        self.assertIn("toast(", between(PHONE, "async function runQuick(", "\nfunction begin"))
        self.assertIn("Light show started", PHONE)

    def test_a_note_action_is_a_button_with_its_words(self):
        body = between(PHONE, "function renderNotes(", "// \"Why did my lights change?\"")
        self.assertIn('b.type = "button"', body)
        self.assertIn("b.textContent = n.action", body)

    def test_every_new_target_is_big_enough(self):
        self.assertRegex(PHONE, r"\.switch \{[^}]*height: 44px")
        self.assertRegex(PHONE, r"\.chip \{[^}]*min-height: 44px")

    def test_high_contrast_keeps_the_switch_state_and_the_toast_edge(self):
        block = between(PHONE, "@media (forced-colors: active) {", "  }\n")
        self.assertIn(".switch[aria-checked=true]::before { background: Highlight", block)
        self.assertIn(".toast { border: 2px solid CanvasText; }", block)

    def test_the_phone_has_a_focus_ring(self):
        self.assertIn(":focus-visible { outline: 2px solid var(--text)", PHONE)


if __name__ == "__main__":
    unittest.main()
