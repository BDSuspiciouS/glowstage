/* The layout scan of tools/window_check.py: runs inside the page and returns what it measured, as plain JSON.
   It only measures and filters what must never be looked at (hidden things, closed dialogs, controls that are tall
   on purpose); the thresholds live in tools/layout_check.py, so they can be tested without a page.

   Written as one expression: "(function (opts) { ... })(__OPTS__)", where window_check.py swaps __OPTS__ for
   {"narrow": false}. In the narrow pass only the width problems are collected (height of wrapped text is normal there).

   Anything marked data-layout-ok (or inside such a thing) is skipped: the way out for a part that is meant to look odd. */
(function (opts) {
  "use strict";
  const MAX_PER_KIND = 80;                                   // (a broken page must not send thousands of rows)
  const styles = new Map();
  const cs = el => { let s = styles.get(el); if (!s) { s = getComputedStyle(el); styles.set(el, s); } return s; };
  const shown = el => (el.checkVisibility ? el.checkVisibility({ visibilityProperty: true }) : true);
  const num = v => { const n = parseFloat(v); return isNaN(n) ? 0 : n; };
  // Boxes in page pixels, the unit of the styles: with "Text and control size" above 100% the body is zoomed and
  // getBoundingClientRect answers in screen pixels (a 44 px select at 150% is 66 px on screen, still a 44 px select).
  const ZOOM = parseFloat(getComputedStyle(document.body).zoom) || 1;
  const rectOf = el => { const r = el.getBoundingClientRect(); return { x: r.left / ZOOM, y: r.top / ZOOM, r: r.right / ZOOM, b: r.bottom / ZOOM, w: r.width / ZOOM, h: r.height / ZOOM }; };
  const cls = el => (typeof el.className === "string" ? el.className : "").split(/\s+/).filter(Boolean);

  const insideSkip = el => { for (let n = el; n; n = n.parentElement) if (n.hasAttribute && n.hasAttribute("data-layout-ok")) return true; return false; };
  // (the visually hidden pattern, for screen readers: 1 px, clipped. It is not a squeezed element.)
  const hiddenOnPurpose = el => {
    for (let n = el; n; n = n.parentElement) {
      if (cls(n).includes("sr-only")) return true;
      const s = cs(n);
      if (n.getAttribute && n.getAttribute("aria-hidden") === "true" && num(s.opacity) === 0) return true;
      if (s.opacity === "0" || s.contentVisibility === "hidden") return true;
    }
    return false;
  };

  const path = (el, root) => {
    const parts = [];
    for (let n = el; n && parts.length < 5; n = n.parentElement) {
      const c = cls(n)[0];
      parts.unshift(n.tagName.toLowerCase() + (n.id ? "#" + n.id : c ? "." + c : ""));
      if (n.id || n === root) break;
    }
    return parts.join(" > ");
  };
  // the heading of the section the element sits in: the nearest h1-h4 before it, in it or in one of its parents
  const heading = el => {
    for (let n = el; n; n = n.parentElement) {
      for (let s = n.previousElementSibling; s; s = s.previousElementSibling) {
        if (/^h[1-4]$/i.test(s.tagName) && s.textContent.trim()) return s.textContent.trim().slice(0, 50);
      }
    }
    return "";
  };
  const ownText = el => [...el.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join("").trim();

  // the nearest parent that clips what sticks out of it (overflow hidden, clip or scroll on the sideways axis)
  const clipper = el => {
    for (let n = el.parentElement; n; n = n.parentElement) {
      const o = cs(n).overflowX;
      if (o && o !== "visible") return n;
    }
    return null;
  };
  // (in a header that stays in view while its list is scrolled: what passes under it is no overlap. With the list at its top
  // the header lies in its own place and counts as any other control.)
  const overScrolled = el => {
    let head = false;
    for (let n = el; n; n = n.parentElement) { if (cs(n).position === "sticky") head = true; else if (head && n.scrollTop > 0) return true; }
    return false;
  };
  const movesFree = (el, stop) => {                           // (positioned out of the flow: menus, tooltips, the sheet)
    for (let n = el; n && n !== stop; n = n.parentElement) { const p = cs(n).position; if (p === "absolute" || p === "fixed") return true; }
    return false;
  };

  const inTag = (el, tags) => { for (let n = el; n; n = n.parentElement) if (tags.includes(n.tagName.toUpperCase())) return true; return false; };
  const hasInside = (el, tags) => [...el.children].some(c => tags.includes(c.tagName.toUpperCase()) || hasInside(c, tags));

  // the part of a box that shows: what a clipping parent cuts off is gone (`cut`: its top or bottom edge is not in view)
  const inView = (el, box) => {
    const v = { x: box.x, y: box.y, r: box.r, b: box.b, cut: false };
    for (let c = el.parentElement; c && c !== document.body; c = c.parentElement) {
      const o = cs(c);
      if ((o.overflowX && o.overflowX !== "visible") || (o.overflowY && o.overflowY !== "visible")) {
        const k = rectOf(c);
        if (v.y < k.y - 1 || v.b > k.b + 1) v.cut = true;
        v.x = Math.max(v.x, k.x); v.y = Math.max(v.y, k.y); v.r = Math.min(v.r, k.r); v.b = Math.min(v.b, k.b);
      }
    }
    return v;
  };
  const seen = color => !!color && color !== "transparent" && !/^rgba\(.*, ?0\)$|\/ ?0%?\)$/.test(color);      // (a color that is there at all)
  const line = (s, side) => num(s["border" + side + "Width"]) > 0 && s["border" + side + "Style"] !== "none" && seen(s["border" + side + "Color"]);
  // what a text can stick to: something with an edge or a background of its own, a dividing line, or a heading
  const blockKind = (el, tag, s, r, own) => {
    if ((["Top", "Right", "Bottom", "Left"].every(k => line(s, k)) || seen(s.backgroundColor)) && r.h > 14) return "box";
    if (line(s, "Top")) return "line";
    return /^H[1-4]$/.test(tag) && own ? "heading" : "";
  };

  const out = { width: window.innerWidth, height: window.innerHeight, sideways: [], tallControls: [], tallText: [], overflow: [], squeezed: [], controls: [], close: [] };
  const texts = [], blocks = [];
  const push = (list, row) => { if (list.length < MAX_PER_KIND) list.push(row); };

  let roots = [...document.querySelectorAll(".main, #sheet, #modal, [role=dialog]")].filter(shown);
  roots = roots.filter(r => !roots.some(o => o !== r && o.contains && o.contains(r)));
  // An open dialog covers the page on purpose: then only the dialog is looked at (the page behind it had its own view).
  const dialogs = roots.filter(r => r.matches && r.matches("#modal, [role=dialog], [aria-modal=true]"));
  if (dialogs.length) roots = dialogs;

  // What sticks out furthest to the right inside `el`: named with a page that scrolls sideways, so it can be found.
  const widest = el => {
    const edge = el === document.documentElement || el === document.body ? document.documentElement.clientWidth : el.getBoundingClientRect().right;
    let best = null, far = edge + 1;
    for (const n of el.querySelectorAll("*")) {
      if (!shown(n) || cs(n).position === "fixed") continue;
      const r = n.getBoundingClientRect();
      if (r.width > 0 && r.right > far) { far = r.right; best = n; }
    }
    return best ? `${path(best, document.body)} (to ${Math.round(far)} px)` : "";
  };
  // Only where it can really scroll sideways: overflow hidden or clip shows no scrollbar (and the body's value goes to the
  // window itself, so a sheet sliding in from the right for a moment is never a sideways page).
  const scrolls = el => {
    const own = cs(el).overflowX;
    if (own === "hidden" || own === "clip") return false;
    if (el === document.documentElement) { const b = cs(document.body).overflowX; return b !== "hidden" && b !== "clip"; }
    return true;
  };
  for (const el of [document.documentElement, document.body, ...roots]) {
    if (scrolls(el) && el.scrollWidth - el.clientWidth > 1) out.sideways.push({ path: el === document.documentElement ? "page" : el === document.body ? "body" : path(el, el), scroll: el.scrollWidth, client: el.clientWidth, widest: widest(el) });
  }

  const flagged = new Set();
  const NO_TEXT = new Set(["TEXTAREA", "SELECT", "OPTION", "INPUT", "BUTTON", "SCRIPT", "STYLE", "CANVAS", "PRE", "CODE", "SVG"]);
  const FIELD_TYPES = new Set(["", "text", "search", "time", "number", "date", "email", "password", "url", "tel"]);
  const BUTTON_INPUTS = new Set(["button", "submit", "reset"]);
  const CARD_LIKE = /(tile|card|preset|swatch|cover|thumb|fx-|stage|wheel)/;

  for (const root of roots) {
    for (const el of root.querySelectorAll("*")) {
      const tag = el.tagName.toUpperCase();
      if (inTag(el, ["SVG"])) continue;
      if (!shown(el) || insideSkip(el) || hiddenOnPurpose(el)) continue;
      const s = cs(el);
      if (s.display === "contents") continue;
      const r = rectOf(el);
      const clip = clipper(el);

      // 1. wider than the container that clips it (a scrolling strip, auto or scroll, is meant to be wider)
      if (clip && r.w > 0 && r.h > 0 && !movesFree(el, clip) && !flagged.has(el.parentElement)) {
        const cs2 = cs(clip);
        const c = rectOf(clip);
        const meantToScroll = cs2.overflowX === "auto" || cs2.overflowX === "scroll";
        const ellipsis = cs2.textOverflow === "ellipsis" || s.textOverflow === "ellipsis";
        const apart = r.x >= c.r || r.r <= c.x;              // (wholly outside: a slide that is off to the side, a closed part)
        if (!meantToScroll && !ellipsis && !apart && c.w > 0) {
          const over = Math.max(r.r - c.r, c.x - r.x);
          if (over > 0.5) { flagged.add(el); push(out.overflow, { path: path(el, root), heading: heading(el), over: Math.round(over), width: Math.round(r.w), container: path(clip, root) }); }
        }
      }

      // 2. text squeezed to nothing: the element holds text, and has (almost) no width
      const own = ownText(el);
      if (own && !NO_TEXT.has(tag) && r.w < 4 && s.fontSize !== "0px" && s.position !== "fixed" && !(el.parentElement && flagged.has(el.parentElement))) {
        flagged.add(el);
        push(out.squeezed, { path: path(el, root), heading: heading(el), width: Math.round(r.w * 10) / 10, height: Math.round(r.h), text: own.slice(0, 40) });
      }

      if (r.w <= 0 || r.h <= 0) continue;

      if (!opts.narrow) {
        // 3. form controls that are far taller than a control is
        const type = (el.getAttribute("type") || "").toLowerCase();
        let kind = "";
        if (tag === "SELECT" && !el.multiple && !(el.size > 1)) kind = "select";
        else if (tag === "INPUT" && FIELD_TYPES.has(type)) kind = "input";
        else if (tag === "BUTTON" || (tag === "INPUT" && BUTTON_INPUTS.has(type))) kind = "button";
        // (a button that is a card: a preset tile, an effect card, a cover; its height is its content)
        if (kind === "button" && (cls(el).some(c => CARD_LIKE.test(c)) || hasInside(el, ["IMG", "CANVAS"]) || el.children.length >= 3)) kind = "";
        if (kind && r.h > 48) push(out.tallControls, { path: path(el, root), heading: heading(el), kind, width: Math.round(r.w), height: Math.round(r.h), text: (el.textContent || "").trim().slice(0, 30) });

        // 4. a short single-line text (no elements in it) that is many lines high
        if (el.children.length === 0 && own && !NO_TEXT.has(tag) && own.length <= 60 && !/^pre/.test(s.whiteSpace) && !inTag(el, ["BUTTON", "SELECT", "TEXTAREA"])) {
          const fs = num(s.fontSize) || 16;
          const lh = s.lineHeight === "normal" ? fs * 1.2 : num(s.lineHeight);
          const content = r.h - num(s.paddingTop) - num(s.paddingBottom) - num(s.borderTopWidth) - num(s.borderBottomWidth);
          if (lh > 0 && content > lh * 2) push(out.tallText, { path: path(el, root), heading: heading(el), height: Math.round(r.h), lineHeight: Math.round(lh * 10) / 10, content: Math.round(content), width: Math.round(r.w), length: own.length, text: own.slice(0, 40) });
        }
      }

      // 5. the texts, and what they can stick to (compared when all of them are known)
      if (!opts.narrow && s.position !== "absolute" && s.position !== "fixed") {
        const kind = blockKind(el, tag, s, r, own), v = kind || own ? inView(el, r) : null;
        if (kind && !v.cut) blocks.push({ el, kind, ...v });
        if (own && kind !== "box" && !NO_TEXT.has(tag) && !inTag(el, ["BUTTON", "SELECT", "TEXTAREA"]) && !v.cut) texts.push({ el, own, ...v, b: v.b - num(s.paddingBottom) });
      }

      // 6. the boxes of the controls somebody can click, to find two lying on each other
      const t2 = (el.getAttribute("type") || "").toLowerCase();
      const interactive = tag === "BUTTON" || tag === "SELECT" || tag === "TEXTAREA" || (tag === "INPUT" && (FIELD_TYPES.has(t2) || BUTTON_INPUTS.has(t2)));
      // (only the part that shows: a card scrolled up out of its list still has a box under the panel's header, but
      // the list cuts it off, so it lies over nothing; each clipping parent up the tree trims the box)
      const v = interactive ? inView(el, r) : null;
      if (interactive && s.pointerEvents !== "none" && v.r - v.x > 1 && v.b - v.y > 1 && out.controls.length < 700) {
        out.controls.push({ path: path(el, root), heading: heading(el), x: v.x, y: v.y, r: v.r, b: v.b, free: movesFree(el, null) || s.position === "sticky", over: overScrolled(el), id: out.controls.length });
      }
    }
  }
  // a text and the block right under it, side by side for at least 8 px: how far apart they are (a little over each other counts too)
  for (const t of texts) for (const b of blocks) {
    const gap = b.y - t.b;
    if (gap > 12 || gap < -3 || Math.min(t.r, b.r) - Math.max(t.x, b.x) < 8 || t.el === b.el || t.el.contains(b.el) || b.el.contains(t.el)) continue;
    push(out.close, { path: path(t.el, document.body), heading: heading(t.el), text: t.own.slice(0, 40), gap: Math.round(gap * 10) / 10, kind: b.kind, next: path(b.el, document.body) });
  }
  return out;
})(__OPTS__)
