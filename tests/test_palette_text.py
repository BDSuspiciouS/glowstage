"""Paste colors: text from a palette site or a design file, read as colors (palette_text.py), and the
two calls the window makes with it: the preview (read_palette_text) and colors on the lights from a
paste (colors_from_text). Saving what was pasted goes through the same checks as picking by hand."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import api as api_module, palette_text
from glowstage.api import Api, _look
from glowstage.config import Config
from glowstage.palette_text import MAX_CHARS, read

COOLORS = ["#264653", "#2a9d8f", "#e9c46a", "#f4a261", "#e76f51"]


def colors(text, **kw):
    return read(text, **kw)["colors"]


class Hex(unittest.TestCase):
    def test_six_digits_with_and_without_the_hash(self):
        self.assertEqual(colors("#ff8800"), ["#ff8800"])
        self.assertEqual(colors("ff8800"), ["#ff8800"])

    def test_three_digits_are_doubled(self):
        self.assertEqual(colors("#f80"), ["#ff8800"])
        self.assertEqual(colors("#0f0 #00F"), ["#00ff00", "#0000ff"])
        self.assertEqual(colors("f80 0f0"), ["#ff8800", "#00ff00"])     # (a list of codes, so no hash is needed)

    def test_upper_case_is_lowered(self):
        self.assertEqual(colors("#FF8800 AABBCC #ABD"), ["#ff8800", "#aabbcc", "#aabbdd"])

    def test_every_separator(self):
        want = ["#ff8800", "#00ff88", "#8800ff"]
        for text in ("#ff8800,#00ff88,#8800ff", "#ff8800 #00ff88 #8800ff", "#ff8800\n#00ff88\r\n#8800ff", "#ff8800;#00ff88;#8800ff",
                     "ff8800-00ff88-8800ff", "ff8800, 00ff88 ,  8800ff", "#ff8800 | #00ff88 | #8800ff", "\t#ff8800\t#00ff88\t#8800ff",
                     "(#ff8800) (#00ff88) (#8800ff)", "[#ff8800, #00ff88, #8800ff]", "ff8800 – 00ff88 – 8800ff"):
            with self.subTest(text=text):
                self.assertEqual(colors(text), want)

    def test_seven_digits_is_not_a_color(self):
        self.assertEqual(colors("#ff88001"), [])
        self.assertEqual(colors("ff88001"), [])
        self.assertEqual(colors("#ff880"), [])
        self.assertEqual(colors("#ff88001 #00ff00"), ["#00ff00"])

    def test_too_long_or_stuck_to_a_word_is_not_a_color(self):
        self.assertEqual(colors("#ff8800ff8800"), [])
        self.assertEqual(colors("x#ff8800"), [])
        self.assertEqual(colors("#ff8800g"), [])

    def test_the_alpha_of_eight_digits_is_dropped(self):
        self.assertEqual(colors("#ff880080"), ["#ff8800"])
        self.assertEqual(colors("#f808"), ["#ff8800"])

    def test_words_and_small_numbers_in_a_sentence_are_not_colors(self):
        self.assertEqual(colors("a decade of bad deeds, 100 of them, in 2026"), [])
        self.assertEqual(colors("The palette is #ff8800 and #00ff88 (nice)"), ["#ff8800", "#00ff88"])

    def test_a_label_before_codes_with_digits_still_reads(self):
        self.assertEqual(colors("Palette: 264653 2a9d8f"), ["#264653", "#2a9d8f"])


class Functions(unittest.TestCase):
    def test_rgb_with_commas_and_with_spaces(self):
        self.assertEqual(colors("rgb(255, 136, 0)"), ["#ff8800"])
        self.assertEqual(colors("rgb(255 136 0)"), ["#ff8800"])
        self.assertEqual(colors("RGB( 255 , 136 , 0 )"), ["#ff8800"])
        self.assertEqual(colors("rgba(255, 136, 0, 0.5)"), ["#ff8800"])
        self.assertEqual(colors("rgb(255 136 0 / 50%)"), ["#ff8800"])

    def test_rgb_percentages(self):
        self.assertEqual(colors("rgb(100%, 0%, 50%)"), ["#ff0080"])

    def test_rgb_out_of_range_is_clamped(self):
        self.assertEqual(colors("rgb(300, -20, 0)"), ["#ff0000"])
        self.assertEqual(colors("rgb(999999, 1e9, 256)"), ["#ffffff"])

    def test_rgb_that_is_not_numbers_is_skipped(self):
        self.assertEqual(colors("rgb(red, green, blue)"), [])
        self.assertEqual(colors("rgb(1, 2)"), [])
        self.assertEqual(colors("rgb()"), [])
        self.assertEqual(colors("rgb(nan, 0, 0)"), [])

    def test_hsl(self):
        self.assertEqual(colors("hsl(0, 100%, 50%)"), ["#ff0000"])
        self.assertEqual(colors("hsl(120 100% 50%)"), ["#00ff00"])
        self.assertEqual(colors("hsl(240deg, 100%, 50%)"), ["#0000ff"])
        self.assertEqual(colors("hsla(30, 100%, 50%, 0.4)"), ["#ff8000"])
        self.assertEqual(colors("hsl(0, 0%, 100%)"), ["#ffffff"])

    def test_hsl_hue_wraps_and_the_rest_is_clamped(self):
        self.assertEqual(colors("hsl(360, 100%, 50%)"), colors("hsl(0, 100%, 50%)"))
        self.assertEqual(colors("hsl(-120, 100%, 50%)"), ["#0000ff"])
        self.assertEqual(colors("hsl(0, 500%, 50%)"), ["#ff0000"])
        self.assertEqual(colors("hsl(0, 100%, 900%)"), ["#ffffff"])

    def test_mixed_forms_keep_the_order_they_were_written_in(self):
        self.assertEqual(colors("#111111 rgb(34, 34, 34) hsl(0, 0%, 20%) 444444"), ["#111111", "#222222", "#333333", "#444444"])


class Links(unittest.TestCase):
    def test_a_coolors_link(self):
        self.assertEqual(colors("https://coolors.co/264653-2a9d8f-e9c46a-f4a261-e76f51"), COOLORS)

    def test_a_coolors_palette_link(self):
        self.assertEqual(colors("https://coolors.co/palette/264653-2a9d8f-e9c46a-f4a261-e76f51"), COOLORS)

    def test_a_coolors_link_without_the_scheme_or_with_a_query_or_a_full_stop(self):
        for text in ("coolors.co/264653-2a9d8f-e9c46a-f4a261-e76f51", "www.coolors.co/264653-2a9d8f-e9c46a-f4a261-e76f51",
                     "https://coolors.co/264653-2a9d8f-e9c46a-f4a261-e76f51?utm=x#top", "Look: https://coolors.co/264653-2a9d8f-e9c46a-f4a261-e76f51."):
            with self.subTest(text=text):
                self.assertEqual(colors(text), COOLORS)

    def test_one_color_in_a_coolors_link(self):
        self.assertEqual(colors("https://coolors.co/ff8800"), ["#ff8800"])

    def test_a_color_hunt_link(self):
        self.assertEqual(colors("https://colorhunt.co/palette/222831393e46948979dfd0b8"), ["#222831", "#393e46", "#948979", "#dfd0b8"])

    def test_a_coolors_link_with_no_colors(self):
        got = read("https://coolors.co/generate")
        self.assertEqual(got["colors"], [])
        self.assertEqual(got["problem"], palette_text.NO_COLORS_IN_LINK)

    def test_a_lospec_link_cannot_be_read_and_says_so(self):
        got = read("https://lospec.com/palette-list/sweetie-16")
        self.assertEqual(got["colors"], [])
        self.assertIn("Lospec links can't be read", got["problem"])
        self.assertIn("never opens links", got["problem"])
        self.assertIn("Lospec", read("lospec.com/palette-list/pico-8")["problem"])

    def test_an_adobe_color_link_cannot_be_read_and_says_so(self):
        for url in ("https://color.adobe.com/My-Color-Theme-color-theme-1234567/", "https://adobe.ly/3abcdef"):
            with self.subTest(url=url):
                got = read(url)
                self.assertEqual(got["colors"], [])
                self.assertIn("Adobe Color links can't be read", got["problem"])

    def test_any_other_link_cannot_be_read(self):
        got = read("https://example.com/palette/ff8800")
        self.assertEqual(got["colors"], [])
        self.assertIn("never opens links", got["problem"])

    def test_what_is_inside_a_link_is_never_read_as_loose_codes(self):
        self.assertEqual(colors("https://example.com/abc123/ff8800?c=00ff88"), [])
        self.assertEqual(colors("https://example.com/x?c=00ff88 #112233"), ["#112233"])

    def test_a_link_that_cannot_be_read_beside_codes_that_can_is_mentioned_but_not_an_error(self):
        got = read("https://lospec.com/palette-list/x #ff8800 #00ff88")
        self.assertEqual(got["colors"], ["#ff8800", "#00ff88"])
        self.assertEqual(got["problem"], "")
        self.assertIn("Lospec", got["note"])

    def test_nothing_is_fetched_ever(self):
        import socket
        import urllib.request
        with mock.patch.object(socket, "create_connection", side_effect=AssertionError("network")), \
                mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network")), \
                mock.patch.object(urllib.request, "urlopen", side_effect=AssertionError("network")):
            for url in ("https://coolors.co/264653-2a9d8f", "https://lospec.com/palette-list/x", "https://color.adobe.com/a-1/", "https://example.com/"):
                read(url)
        source = Path(palette_text.__file__).read_text(encoding="utf-8")
        for word in ("import socket", "urllib", "requests", "http.client", "webbrowser"):
            self.assertNotIn(word, source)


class Documents(unittest.TestCase):
    def test_css_custom_properties(self):
        css = ":root {\n  --primary: #1a2b3c;\n  --accent: #E76F51;\n  --soft: #fff;\n}\n"
        self.assertEqual(colors(css), ["#1a2b3c", "#e76f51", "#ffffff"])

    def test_css_with_functions_and_a_comment(self):
        css = "/* brand */ a { color: rgb(38 70 83); border-color: hsl(173 58% 39%); background: #e9c46a }"
        self.assertEqual(len(colors(css)), 3)
        self.assertEqual(colors(css)[0], "#264653")

    def test_a_json_array(self):
        self.assertEqual(colors('["#264653", "2a9d8f", "#E9C46A"]'), ["#264653", "#2a9d8f", "#e9c46a"])
        self.assertEqual(colors('["264653","2a9d8f"]'), ["#264653", "#2a9d8f"])

    def test_json_with_names_and_codes(self):
        self.assertEqual(colors('{"sand": "#e9c46a", "sea": "2a9d8f"}'), ["#e9c46a", "#2a9d8f"])

    def test_text_copied_from_a_palette_page(self):
        text = "Sunset\n264653\n2A9D8F\nE9C46A\nF4A261\nE76F51\n"
        self.assertEqual(colors(text), COOLORS)


class Results(unittest.TestCase):
    def test_duplicates_are_skipped_in_any_spelling_and_the_order_is_kept(self):
        self.assertEqual(colors("#ff8800 #00ff88 #FF8800 f80 rgb(255,136,0) #00ff88"), ["#ff8800", "#00ff88"])

    def test_the_cap_keeps_the_first_in_order_and_says_so(self):
        got = read("#111111 #222222 #333333 #444444 #555555 #666666 #777777", limit=5)
        self.assertEqual(got["colors"], ["#111111", "#222222", "#333333", "#444444", "#555555"])
        self.assertEqual(got["found"], 7)
        self.assertEqual(got["problem"], "")
        self.assertIn("Found 7 colors; the first 5 are used.", got["note"])

    def test_a_smaller_cap(self):
        self.assertEqual(colors("#111111 #222222 #333333", limit=2), ["#111111", "#222222"])

    def test_the_cap_is_never_more_than_five(self):
        self.assertEqual(len(colors(" ".join(f"#{i}{i}{i}{i}{i}{i}" for i in range(1, 9)), limit=50)), 5)

    def test_duplicates_do_not_count_towards_the_cap(self):
        got = read("#111111 #111111 #222222 #222222 #333333", limit=3)
        self.assertEqual(got["colors"], ["#111111", "#222222", "#333333"])
        self.assertEqual(got["note"], "")

    def test_too_few_for_the_place(self):
        got = read("#ff8800", least=2)
        self.assertEqual(got["colors"], ["#ff8800"])
        self.assertEqual(got["problem"], "Found only 1 color: this needs at least 2.")
        got = read("#ff8800 #00ff88", least=3)
        self.assertEqual(got["problem"], "Found only 2 colors: this needs at least 3.")
        self.assertEqual(read("#ff8800 #00ff88", least=2)["problem"], "")

    def test_nothing_found_says_what_to_paste(self):
        want = "No colors found: paste hex codes like #ff8800, or a coolors.co link."
        for text in ("", "   ", "\n\n", "hello", "no colors here, just words", "#", "#xyz", "rgb(", "[]", "{}", "12 34 56"):
            with self.subTest(text=text):
                got = read(text)
                self.assertEqual(got["colors"], [])
                self.assertEqual(got["problem"], want)
                self.assertEqual(got["found"], 0)

    def test_what_is_not_text_is_refused(self):
        for bad in (None, 5, ["#ff8800"], {"a": 1}, b"#ff8800"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    read(bad)


class OddInput(unittest.TestCase):
    def test_huge_text_is_cut_and_stays_quick(self):
        text = "#112233 " + "x" * 50_000 + " #445566"
        got = read(text)
        self.assertEqual(got["colors"], ["#112233"])
        self.assertIn("first 10,000 characters", got["note"])

    def test_a_color_after_the_cap_is_not_read(self):
        text = " " * MAX_CHARS + "#ff8800"
        self.assertEqual(colors(text), [])

    def test_a_color_just_inside_the_cap_is_read(self):
        text = " " * (MAX_CHARS - 7) + "#ff8800"
        self.assertEqual(len(text), MAX_CHARS)
        self.assertEqual(colors(text), ["#ff8800"])

    def test_a_long_run_of_hex_and_nasty_patterns_finish(self):
        for text in ("a" * MAX_CHARS, "rgb(" * 2000, "(" * 5000 + "1" * 5000, "#" * MAX_CHARS, "https://" * 1000, "1, " * 3000,
                     "rgb(" + "1 " * 4000 + ")", "coolors.co/" + "a" * 9000):
            with self.subTest(text=text[:20]):
                read(text)

    def test_a_code_cut_in_half_by_the_limit_is_not_read_as_another_color(self):
        text = "#112233 " + " " * (MAX_CHARS - 12) + "#ff8800"      # (the limit falls inside #ff8800)
        got = read(text, 5)
        self.assertEqual(got["colors"], ["#112233"])
        self.assertNotIn("#ffff88", got["colors"])

    def test_an_unclosed_function_with_a_long_run_of_spaces_is_quick(self):
        import time
        for text in ("hsl(" + " " * (MAX_CHARS - 4), "rgb(1" + " " * (MAX_CHARS - 6), "rgb(" + " \t" * 4990):
            with self.subTest(text=text[:8]):
                start = time.perf_counter()
                read(text)
                self.assertLess(time.perf_counter() - start, 0.1)

    def test_a_function_with_spaces_around_its_numbers_still_reads(self):
        self.assertEqual(colors("rgb(  255 ,0 , 0  )"), ["#ff0000"])
        self.assertEqual(colors("hsl(\n120 100% 50%\n)"), ["#00ff00"])

    def test_unicode(self):
        self.assertEqual(colors("kleuren: #ff8800 – #00ff88 … 🎨 #8800ff"), ["#ff8800", "#00ff88", "#8800ff"])
        self.assertEqual(colors("＃ff8800"), ["#ff8800"])           # (a full-width hash is not a hash: the code is read bare)
        self.assertEqual(colors("ｆｆ８８００"), [])                   # (nor are full-width digits)
        self.assertEqual(colors("é#ff8800é"), ["#ff8800"])
        self.assertEqual(colors("​#ff8800​"), ["#ff8800"])
        self.assertEqual(colors("😀" * 100), [])

    def test_null_and_control_characters(self):
        self.assertEqual(colors("#ff8800\x00#00ff88\x07"), ["#ff8800", "#00ff88"])

    def test_the_answer_is_always_plain_data(self):
        got = read("#ff8800 #00ff88")
        self.assertEqual(set(got), {"colors", "found", "problem", "note"})
        self.assertTrue(all(isinstance(c, str) and len(c) == 7 and c == c.lower() for c in got["colors"]))


def make_api(manager=None):
    tmp = tempfile.TemporaryDirectory()
    cfg = Config(Path(tmp.name) / "config.json")
    app = SimpleNamespace(config=cfg, manager=manager)
    return Api(app), cfg, tmp


class TheCalls(unittest.TestCase):
    def build(self, manager=None):
        api, cfg, tmp = make_api(manager)
        self.addCleanup(tmp.cleanup)
        self.addCleanup(setattr, cfg, "closed", True)
        return api, cfg

    def test_the_preview_answers_with_the_colors_and_what_to_say(self):
        api, _ = self.build()
        got = api.read_palette_text("https://coolors.co/264653-2a9d8f-e9c46a-f4a261-e76f51-ffffff", 5, 2)
        self.assertTrue(got["ok"])
        self.assertEqual(got["result"]["colors"], COOLORS)
        self.assertEqual(got["result"]["problem"], "")
        self.assertIn("first 5", got["result"]["note"])

    def test_the_preview_of_nothing_is_an_answer_not_an_error(self):
        api, _ = self.build()
        got = api.read_palette_text("", 5, 2)
        self.assertTrue(got["ok"])
        self.assertEqual(got["result"]["colors"], [])
        self.assertIn("No colors found", got["result"]["problem"])

    def test_the_preview_refuses_what_the_window_would_never_send(self):
        api, _ = self.build()
        for args in ((None, 5, 2), (5, 5, 2), ("#ff8800", 0, 1), ("#ff8800", 6, 1), ("#ff8800", True, 1), ("#ff8800", 5, "x"),
                     ("#ff8800", float("nan"), 1), ("#ff8800", 5, 99), ("#ff8800", 5, None), (["#ff8800"], 5, 1)):
            with self.subTest(args=args):
                got = api.read_palette_text(*args)
                self.assertFalse(got["ok"])
                self.assertEqual(got["error"], api_module.NOT_UNDERSTOOD)

    def test_the_preview_changes_nothing(self):
        api, cfg = self.build()
        before = list(cfg["settings"]["show_colors"])
        api.read_palette_text("#ff8800 #00ff88", 5, 2)
        self.assertEqual(cfg["settings"]["show_colors"], before)

    def test_pasted_colors_are_saved_for_the_show_through_the_same_check_as_picked_ones(self):
        api, cfg = self.build()
        found = api.read_palette_text("#FF8800, 00ff88 , #f0f", 5, 2)["result"]["colors"]
        self.assertEqual(found, ["#ff8800", "#00ff88", "#ff00ff"])
        self.assertTrue(api.set_show_colors(found)["ok"])
        self.assertEqual(cfg["settings"]["show_colors"], found)

    def test_a_full_coolors_palette_fits_the_show(self):
        api, cfg = self.build()
        found = api.read_palette_text("https://coolors.co/264653-2a9d8f-e9c46a-f4a261-e76f51", 5, 2)["result"]["colors"]
        self.assertTrue(api.set_show_colors(found)["ok"])
        self.assertEqual(cfg["settings"]["show_colors"], COOLORS)

    def test_one_pasted_color_is_not_enough_for_the_show_and_the_check_says_so(self):
        api, cfg = self.build()
        got = api.set_show_colors(["#ff8800"])
        self.assertFalse(got["ok"])
        self.assertIn("at least 2", got["error"])
        self.assertEqual(cfg["settings"]["show_colors"], [])

    def test_pasted_colors_for_a_look_pass_the_check_of_a_look(self):
        found = read("rgb(255 136 0) #00ff88 hsl(270 100% 50%)", limit=5, least=2)["colors"]
        self.assertEqual(_look({"my_colors": found})["my_colors"], found)
        with self.assertRaises(ValueError):
            _look({"my_colors": found[:1]})
        with self.assertRaises(ValueError):
            _look({"my_colors": found + ["#123456", "#654321", "#abcdef"]})

    def test_colors_on_the_lights_from_a_paste(self):
        m = mock.MagicMock()
        m.light_from_colors.return_value = 3
        api, _ = self.build(m)
        got = api.colors_from_text("coolors.co/264653-2a9d8f-e9c46a-f4a261-e76f51")
        self.assertTrue(got["ok"])
        self.assertEqual(got["result"]["colors"], COOLORS)
        self.assertEqual(got["result"]["thumb"], "")
        self.assertEqual(m.light_from_colors.call_args.args[0], COOLORS)
        m.remember.assert_called_once()

    def test_colors_on_the_lights_take_one_color_too(self):
        m = mock.MagicMock()
        m.light_from_colors.return_value = 1
        api, _ = self.build(m)
        self.assertTrue(api.colors_from_text("#ff8800")["ok"])

    def test_nothing_usable_in_the_paste_changes_no_light(self):
        m = mock.MagicMock()
        api, _ = self.build(m)
        got = api.colors_from_text("https://lospec.com/palette-list/x")
        self.assertFalse(got["ok"])
        self.assertIn("Lospec", got["error"])
        m.light_from_colors.assert_not_called()
        self.assertIn("No colors found", api.colors_from_text("hello")["error"])
        self.assertFalse(api.colors_from_text(None)["ok"])

    def test_no_light_on_says_to_switch_one_on(self):
        m = mock.MagicMock()
        m.light_from_colors.return_value = 0
        api, _ = self.build(m)
        self.assertEqual(api.colors_from_text("#ff8800 #00ff88")["error"], "Switch a light on first, then try again")


UI = Path(__file__).resolve().parent.parent / "glowstage" / "ui"


class TheWindow(unittest.TestCase):
    """Each place a person picks a set of colors has a Paste colors button, and the preview works in the browser preview."""

    @classmethod
    def setUpClass(cls):
        cls.index = (UI / "index.html").read_text(encoding="utf-8")
        cls.app = (UI / "app.js").read_text(encoding="utf-8")
        cls.mock = (UI / "mock.js").read_text(encoding="utf-8")
        cls.commands = (UI / "commands.js").read_text(encoding="utf-8")

    def test_the_light_show_and_the_looks_have_a_paste_button(self):
        for ident in ("show-colors-paste", "fx-mine-paste"):
            with self.subTest(button=ident):
                self.assertRegex(self.index, rf'<button id="{ident}"[^>]*>Paste colors</button>')
                self.assertIn(f'$("#{ident}").addEventListener("click"', self.app)

    def test_the_picture_window_has_one_too(self):
        self.assertIn('id: "paste-picture-colors"', self.app)
        self.assertIn('callRaw("colors_from_text"', self.app)

    def test_the_window_asks_the_app_to_read_the_text(self):
        self.assertIn('callRaw("read_palette_text"', self.app)

    def test_the_window_reads_nothing_from_the_clipboard(self):
        self.assertNotIn("readText", self.app)

    def test_ctrl_k_opens_it_for_the_light_show(self):
        self.assertIn('go: "paste-colors"', self.commands)
        self.assertIn('where === "paste-colors"', self.app)

    def test_the_browser_preview_answers_both_calls(self):
        self.assertIn("read_palette_text:", self.mock)
        self.assertIn("colors_from_text:", self.mock)


if __name__ == "__main__":
    unittest.main()
