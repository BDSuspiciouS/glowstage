"""Paste colors: a palette you found on a site or in a design file, as text, turned into colors for your
lights. It reads hex codes in any common form (#ff8800, ff8800, #f80, in a list or a CSS file or a JSON
array), rgb() and hsl(), and palette links from coolors.co and colorhunt.co, where the colors are in the
link itself. It only reads the text it is given: no link is ever opened, so a link that needs a visit
(Lospec, Adobe Color) gets an honest "can't read that" and a way round it.

`read(text, limit, least)` is the one entry point; the window's Paste colors dialogs and the picture
flow all come here, so there is one set of rules."""

from __future__ import annotations

import colorsys
import re

MAX_CHARS = 10_000      # more text than this is not a palette: only the beginning is read
MAX_COLORS = 5          # the most any place takes (the light show, a look's own colors, a picture)

EMPTY = "No colors found: paste hex codes like #ff8800, or a coolors.co link."
LOSPEC = ("Lospec links can't be read without opening the page, and Glowstage never opens links. "
          "Open it yourself and paste its hex codes here.")
ADOBE = ("Adobe Color links can't be read without opening the page, and Glowstage never opens links. "
         "Copy the hex codes from Adobe Color and paste those here.")
OTHER_LINK = "That link can't be read: Glowstage never opens links. Paste hex codes like #ff8800, or a coolors.co link."
NO_COLORS_IN_LINK = "That link has no colors in it. Paste hex codes like #ff8800, or a coolors.co link."

# One pass over the text, left to right, so the colors keep the order they were written in.
# A link comes first so what is inside it is read as a link and not as loose hex codes.
_HOSTS = r"(?:coolors\.co|colorhunt\.co|lospec\.com|color\.adobe\.com|adobe\.ly)"
_TOKEN = re.compile(r"""
    (?P<url>(?:https?://(?:[^\s"'<>\]]+)|(?<![A-Za-z0-9.])(?:www\.)?""" + _HOSTS + r"""/[^\s"'<>\]]*))
  | (?P<fn>\b(?:rgb|hsl)a?\((?P<args>[^()]*)\))
  | (?P<hex>(?<![0-9A-Za-z\#])(?P<hash>\#?)(?P<digits>[0-9A-Fa-f]{3,8})(?![0-9A-Za-z]))
""", re.VERBOSE | re.IGNORECASE)

_NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?", re.IGNORECASE)
_ONE_HEX = re.compile(r"[0-9a-f]{6}", re.IGNORECASE)
_LISTY = re.compile(r"""[\s,;:|/\-–—\[\]{}()"'`#0-9a-fA-F]*""")


def read(text, limit: int = MAX_COLORS, least: int = 1) -> dict:
    """The colors in a text: {"colors": [#rrggbb, ...], "found": how many different ones there were,
    "problem": why it can't be used ("" when it can), "note": something worth saying about a result
    that works ("" otherwise)}. Nothing is raised for text that has no colors: that is a normal answer
    while somebody is still typing. `limit` is how many the place takes (the first ones in the order
    written are kept), `least` how many it needs."""
    if not isinstance(text, str):
        raise ValueError("Paste some text with colors in it")
    limit = max(1, min(limit, MAX_COLORS))
    clipped = len(text) > MAX_CHARS
    text = text[:MAX_CHARS]
    if clipped:     # (end at the last break, so a code cut in half isn't read as another color: #ff8 of #ff8800)
        cut = max(text.rfind(c) for c in " ,;\n\t")
        text = text[:cut] if cut > 0 else text
    listy = _LISTY.fullmatch(_without_links(text)) is not None

    found: list[str] = []
    links: list[str] = []       # what each unreadable or empty link said, in order
    for m in _TOKEN.finditer(text):
        if m.group("url"):
            colors, why = _link(m.group("url"))
            if why:
                links.append(why)
            new = colors
        elif m.group("fn"):
            new = _function(m.group("fn"), m.group("args"))
        else:
            new = _hex(m.group("hash"), m.group("digits"), listy)
        for c in new:
            if c not in found:
                found.append(c)

    out = {"colors": found[:limit], "found": len(found), "problem": "", "note": ""}
    if not found:
        out["problem"] = links[0] if links else EMPTY
        return out
    if len(found) < least:
        out["problem"] = (f"Found only {len(found)} color: this needs at least {least}." if len(found) == 1
                          else f"Found only {len(found)} colors: this needs at least {least}.")
        return out
    notes = []
    if len(found) > limit:
        notes.append(f"Found {len(found)} colors; the first {limit} are used.")
    if clipped:
        notes.append(f"Only the first {MAX_CHARS:,} characters were read.")
    if links:
        notes.append(links[0])
    out["note"] = " ".join(notes)
    return out


def _without_links(text: str) -> str:
    return _TOKEN.sub(lambda m: " " if m.group("url") else m.group(0), text)


def _link(url: str) -> tuple[list[str], str]:
    """(the colors in a link, why not). Only the link's own text is looked at."""
    url = url.rstrip(".,;:!)")
    host = re.sub(r"^(?:https?://)?(?:www\.)?", "", url, flags=re.IGNORECASE).split("/", 1)[0].split("?", 1)[0].lower()
    path = re.sub(r"^(?:https?://)?[^/]+", "", url, flags=re.IGNORECASE).split("?", 1)[0].split("#", 1)[0]
    parts = [p for p in path.split("/") if p]
    if host == "coolors.co":      # coolors.co/264653-2a9d8f-e9c46a  and  coolors.co/palette/264653-...
        for p in parts:
            if re.fullmatch(r"[0-9a-f]{6}(?:-[0-9a-f]{6})*", p, re.IGNORECASE):
                return [_norm(h) for h in p.split("-")], ""
        return [], NO_COLORS_IN_LINK
    if host == "colorhunt.co":    # colorhunt.co/palette/222831393e46948979dfd0b8: four colors, one after the other
        for p in parts:
            if len(p) % 6 == 0 and re.fullmatch(r"[0-9a-f]{12,}", p, re.IGNORECASE):
                return [_norm(p[i:i + 6]) for i in range(0, len(p), 6)], ""
        return [], NO_COLORS_IN_LINK
    if host == "lospec.com":
        return [], LOSPEC
    if host in ("color.adobe.com", "adobe.ly"):
        return [], ADOBE
    return [], OTHER_LINK


def _norm(h: str) -> str:
    return "#" + h.lower()


def _hex(hash_: str, digits: str, listy: bool) -> list[str]:
    n = len(digits)
    if hash_:
        if n in (3, 4):          # #f80 and #f80a: each digit doubled, the alpha dropped
            return [_norm("".join(c * 2 for c in digits[:3]))]
        if n in (6, 8):          # #ff8800 and #ff880080: the alpha dropped
            return [_norm(digits[:6])]
        return []
    # No #: only where it is surely a color (a list of codes, or six characters with a digit in them),
    # never a word like "decade" or a short number like 100 in a sentence.
    if n == 6 and (listy or re.search(r"\d", digits)):
        return [_norm(digits)]
    if n == 3 and listy and re.search(r"\d", digits):      # (a bare "bad" or "add" is a word; "f80" is a color)
        return [_norm("".join(c * 2 for c in digits))]
    return []


def _function(name_and_args: str, args: str) -> list[str]:
    kind = name_and_args.lstrip().lower()[:3]
    nums = []
    for part in re.split(r"[,\s/]+", args.strip()):
        if not part:
            continue
        m = re.fullmatch(r"(" + _NUMBER.pattern + r")(%|deg|turn)?", part, re.IGNORECASE)
        if not m:
            return []
        nums.append((float(m.group(1)), (m.group(2) or "").lower()))
    if len(nums) < 3:
        return []
    (a, ua), (b, ub), (c, uc) = nums[:3]
    if kind == "rgb":
        rgb = [_clamp(v / 100 * 255 if u == "%" else v, 0, 255) for v, u in ((a, ua), (b, ub), (c, uc))]
        return [_norm("%02x%02x%02x" % tuple(int(v + 0.5) for v in rgb))]
    hue = (a * 360 if ua == "turn" else a) % 360
    s, l = _clamp(b, 0, 100) / 100, _clamp(c, 0, 100) / 100
    r, g, bl = colorsys.hls_to_rgb(hue / 360, l, s)
    return [_norm("%02x%02x%02x" % (int(r * 255 + 0.5), int(g * 255 + 0.5), int(bl * 255 + 0.5)))]


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v != v else max(lo, min(hi, v))      # (a NaN becomes the lowest)
