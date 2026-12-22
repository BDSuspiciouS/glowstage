"""Layout sanity checks for tools/window_check.py: finds what a broken stylesheet does to the real window, such as a
row that suddenly stacks (an empty name 200 px high, a select 100 px high), a page that scrolls sideways, text squeezed
to nothing, two buttons lying on each other or a text that sticks to what is under it.

tools/layout_check.js runs in the page and only measures (and leaves out what is hidden or tall on purpose). The
thresholds and the sentences are here, as plain functions of what it measured, so tests/test_window_check_layout.py can
try them without a window.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

SCRIPT = Path(__file__).with_name("layout_check.js")

# A form control is about 30-40 px high. A select or a one-line input over 64 px, or a button over 80 px (buttons are
# allowed more: an icon above a caption), is a row that has gone wrong. Textareas, the color wheel, canvases, the stage and
# buttons that are cards (preset tiles, effect cards) are left out by the script.
FIELD_MAX_HEIGHT = 64
BUTTON_MAX_HEIGHT = 80
# Short text of about one line (40 characters or less) that is taller than 4 of its own lines (padding not counted)
# has been squeezed into a narrow column, a word per line.
TEXT_MAX_LINES = 4
SHORT_TEXT = 40
# Sticking out of a container that clips it, or the page scrolling sideways, by up to 2 px is rounding and borders.
OVERFLOW_TOLERANCE = 2
# Text in an element narrower than 4 px cannot be read: it was squeezed to nothing.
SQUEEZED_MAX_WIDTH = 4
# Two controls lying on each other by 4 px in both directions: a border or a shadow touching is not an overlap.
OVERLAP_MIN = 4
# A text needs some air above the card, the field, the dividing line or the heading under it: under 4 px it looks glued to it.
CLOSE_MIN = 4
# The narrow pass (opt-in, --layout-narrow) makes the window this wide with the debugging protocol.
NARROW_WIDTH = 600
# What a view lists at most per kind of finding; the rest is counted ("and 3 more").
MAX_PER_KIND = 6

# Setup shows one tab at a time (setup.js, SETUP_TABS): every tab is scanned
SETUP_TAB_IDS = ("lights", "games", "automatic", "schedule", "phone", "keyboard", "app")

# the pages, the sheet and the dialogs, each opened the way the app's own buttons open them (and closed again after)
LAYOUT_VIEWS = {
    "home": "go('home')",
    "presets": "go('presets')",
    "light show": "go('show')",
    **{f"setup: {tab}": f"(async () => {{ closeSheet(); go('setup'); showSetupTab('{tab}'); }})()" for tab in SETUP_TAB_IDS},
    "color": "(async () => { go('home'); document.querySelector('#all-color').click(); await new Promise(r => setTimeout(r, 300)); switchTab('color'); })()",
    "effects": "(async () => { switchTab('effects'); })()",
    "focus timer": "(async () => { closeSheet(); go('home'); openFocus(); })()",
    "breathe": "(async () => { closeModal(); openBreathe(); })()",
    "sleep timer": "(async () => { closeModal(); openSleepTimer(); })()",
    "search": "(async () => { closeModal(); openSearch(); })()",
}
LAYOUT_CLOSE = "(async () => { try { closeSearch(); } catch (e) {} try { closeModal(); } catch (e) {} closeSheet(); go('home'); })()"


def script(narrow: bool = False) -> str:
    """The page-side scan as one expression for Runtime.evaluate."""
    return SCRIPT.read_text(encoding="utf-8").replace("__OPTS__", json.dumps({"narrow": narrow}))


def where(item: dict) -> str:
    """'path [Section heading]' for a finding."""
    return item.get("path", "?") + (f" [{item['heading']}]" if item.get("heading") else "")


def boxes_overlap(a: dict, b: dict) -> tuple[float, float]:
    """How far two boxes (x, y, r, b) lie over each other, sideways and downwards (0 when they only touch or are apart)."""
    return (max(0.0, min(a["r"], b["r"]) - max(a["x"], b["x"])), max(0.0, min(a["b"], b["b"]) - max(a["y"], b["y"])))


def inside(a: dict, b: dict) -> bool:
    """Box a lies wholly in box b (a control in another control's box is nesting, which the markup checks report)."""
    return a["x"] >= b["x"] - 1 and a["y"] >= b["y"] - 1 and a["r"] <= b["r"] + 1 and a["b"] <= b["b"] + 1


def findings_to_problems(view: str, found: dict, narrow: bool = False) -> list[str]:
    """Turn what the page script measured into one-line problems; the thresholds are decided here."""
    tag = f"{view}, {NARROW_WIDTH} px wide" if narrow else view
    kinds: dict[str, list[str]] = {"tall": [], "text": [], "sideways": [], "overflow": [], "squeezed": [], "overlap": [], "close": []}
    for c in found.get("tallControls", []):
        limit = BUTTON_MAX_HEIGHT if c["kind"] == "button" else FIELD_MAX_HEIGHT
        if c["height"] > limit:
            label = f' "{c["text"]}"' if c.get("text") else ""
            kinds["tall"].append(f"{c['kind']}{label} is {c['width']}x{c['height']} px (over {limit}): {where(c)}")
    for t in found.get("tallText", []):
        lines = t["content"] / t["lineHeight"] if t.get("lineHeight") else 0
        if t["length"] <= SHORT_TEXT and lines > TEXT_MAX_LINES:
            kinds["text"].append(f'"{t["text"]}" is {t["width"]} px wide and {lines:.0f} lines high ({t["height"]} px): {where(t)}')
    for s in found.get("sideways", []):
        if s["scroll"] - s["client"] > OVERFLOW_TOLERANCE:
            widest = f"; furthest out: {s['widest']}" if s.get("widest") else ""
            kinds["sideways"].append(f"{s['path']} scrolls sideways: {s['scroll']} px of content in {s['client']} px{widest}")
    for o in found.get("overflow", []):
        if o["over"] > OVERFLOW_TOLERANCE:
            kinds["overflow"].append(f"{o['over']} px outside {o['container']} ({o['width']} px wide): {where(o)}")
    for q in found.get("squeezed", []):
        if q["width"] < SQUEEZED_MAX_WIDTH:
            kinds["squeezed"].append(f'"{q["text"]}" has {q["width"]} px of width: {where(q)}')
    controls = found.get("controls", [])
    for i, a in enumerate(controls):
        for b in controls[i + 1:]:
            if a.get("free") != b.get("free") or a.get("over") != b.get("over") or inside(a, b) or inside(b, a):
                continue                          # (a floating control over the page, a list scrolled under its header, or one control in another)
            dx, dy = boxes_overlap(a, b)
            if dx > OVERLAP_MIN and dy > OVERLAP_MIN:
                kinds["overlap"].append(f"{dx:.0f}x{dy:.0f} px overlap: {where(a)} and {where(b)}")
    for c in found.get("close", []):
        if c["gap"] < CLOSE_MIN:
            kinds["close"].append(f'"{c["text"]}" is {c["gap"]:g} px above a {c["kind"]} ({c["next"]}): {where(c)}')
    names = {"tall": "tall control", "text": "tall text", "sideways": "page wider than the window", "overflow": "clipped",
             "squeezed": "squeezed text", "overlap": "overlapping controls", "close": "no room under text"}
    out = []
    for kind, lines in kinds.items():
        unique = list(dict.fromkeys(lines))
        for line in unique[:MAX_PER_KIND]:
            out.append(f"layout ({tag}) {names[kind]}: {line}")
        if len(unique) > MAX_PER_KIND:
            out.append(f"layout ({tag}) {names[kind]}: and {len(unique) - MAX_PER_KIND} more")
    return out


def dialog_views(calls) -> dict[str, str]:
    """The dialogs of window_check.py's DIALOGS as views: {"openCycle": the script that opens it}. What LAYOUT_VIEWS has already is left out."""
    known = " ".join(LAYOUT_VIEWS.values())
    return {call.split("(")[0]: f"(async () => {{ closeSearch(); closeModal(); await {call}; }})()" for call in calls if call.split("(")[0] + "(" not in known}


def scan_views(d, narrow: bool, pause: float = 0.5, dialogs=()) -> list[str]:
    """Open every view, scan it, and format the findings. `d` is the DevTools client of window_check.py."""
    problems = []
    code = script(narrow)
    more = dialog_views(dialogs)
    for view, js in {**LAYOUT_VIEWS, **more}.items():
        try:
            d.js(js)
            time.sleep(pause / 2 if view in more else pause)      # (a dialog is there at once, a page slides in)
            found = d.js(code)
        except RuntimeError as e:                 # (a view that cannot be opened here: say so, go on)
            problems.append(f"layout ({view}) could not be scanned: {e}")
            continue
        problems += findings_to_problems(view, found or {}, narrow)
    return problems


def layout_problems(d, narrow: bool = False, dialogs=()) -> list[str]:
    """The layout problems of all views (and of `dialogs`, the calls that open them) at the window's own width and, with narrow, at 600 px wide too.

    The narrow pass changes the page's size with Emulation.setDeviceMetricsOverride and always puts it back.
    It takes about 10 seconds per pass (a half second of settling per view, half of that per dialog).
    """
    problems = scan_views(d, narrow=False, dialogs=dialogs)
    if narrow:
        try:
            height = d.js("window.innerHeight") or 800
            d.call("Emulation.setDeviceMetricsOverride", width=NARROW_WIDTH, height=int(height), deviceScaleFactor=0, mobile=False)
            time.sleep(0.3)
            problems += scan_views(d, narrow=True, dialogs=dialogs)
        finally:
            d.call("Emulation.clearDeviceMetricsOverride")
    d.js(LAYOUT_CLOSE)
    return list(dict.fromkeys(problems))
