"use strict";
// Runs tools/layout_check.js against a small fake page, outside a browser.
// Usage: node layout_check_runner.js <the script, with its options filled in> <the fake page as JSON>; prints what the script returned.
// A fake element: {tag, id, class, attrs, text, rect: [x, y, width, height], style, hidden, scroll: [scrollWidth, clientWidth], scrolled: scrollTop, children}.
const fs = require("fs");
const [scriptFile, pageFile] = process.argv.slice(2);
const page = JSON.parse(fs.readFileSync(pageFile, "utf8"));

const DEFAULT_STYLE = { display: "block", position: "static", overflowX: "visible", opacity: "1", fontSize: "14px", lineHeight: "20px",
  whiteSpace: "normal", paddingTop: "0px", paddingBottom: "0px", borderTopWidth: "0px", borderBottomWidth: "0px", pointerEvents: "auto", textOverflow: "clip" };

class El {
  constructor(spec, parent) {
    this.spec = spec;
    this.tagName = (spec.tag || "div").toUpperCase();
    this.id = spec.id || "";
    this.className = spec.class || "";
    this.parentElement = parent;
    this.children = (spec.children || []).map(c => new El(c, this));
    this.childNodes = [...(spec.text ? [{ nodeType: 3, textContent: spec.text }] : []), ...this.children];
    this.multiple = "multiple" in (spec.attrs || {});
    this.size = Number((spec.attrs || {}).size || 0);
    const [sw, cw] = spec.scroll || [0, 0];
    this.scrollWidth = sw;
    this.clientWidth = cw;
    this.scrollTop = spec.scrolled || 0;
  }
  get textContent() { return (this.spec.text || "") + this.children.map(c => c.textContent).join(""); }
  get previousElementSibling() { const s = this.parentElement ? this.parentElement.children : []; return s[s.indexOf(this) - 1] || null; }
  getBoundingClientRect() { const [x, y, w, h] = this.spec.rect || [0, 0, 0, 0]; return { left: x, top: y, right: x + w, bottom: y + h, width: w, height: h }; }
  checkVisibility() { for (let n = this; n; n = n.parentElement) if (n.spec.hidden) return false; return true; }
  hasAttribute(n) { return n in (this.spec.attrs || {}); }
  getAttribute(n) { return this.hasAttribute(n) ? String(this.spec.attrs[n]) : null; }
  contains(o) { for (let n = o; n; n = n.parentElement) if (n === this) return true; return false; }
  all() { return this.children.flatMap(c => [c, ...c.all()]); }
  querySelectorAll() { return this.all(); }                   // (only "*" is used on an element)
}
const html = new El({ tag: "html", rect: [0, 0, page.width, page.height], scroll: page.pageScroll || [page.width, page.width] }, null);
const body = new El({ tag: "body", rect: [0, 0, page.width, page.height], scroll: page.bodyScroll || [page.width, page.width], children: page.body }, html);
html.children = [body];
const everything = [body, ...body.all()];

// the selectors the script asks for: a list of ".class", "#id" and "[role=dialog]"
const matches = (el, sel) => sel.trim().startsWith(".") ? el.className.split(" ").includes(sel.trim().slice(1))
  : sel.trim().startsWith("#") ? el.id === sel.trim().slice(1) : sel.trim() === "[role=dialog]" ? el.getAttribute("role") === "dialog" : false;
globalThis.document = { documentElement: html, body, querySelectorAll: s => everything.filter(e => s.split(",").some(p => matches(e, p))) };
globalThis.window = { innerWidth: page.width, innerHeight: page.height };
globalThis.getComputedStyle = el => ({ ...DEFAULT_STYLE, ...(el.spec.style || {}) });

console.log(JSON.stringify(eval(fs.readFileSync(scriptFile, "utf8"))));
