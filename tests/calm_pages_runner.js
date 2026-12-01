"use strict";
/* Reads the notes the Effects tab and the Listen to card keep (FX_NOTES, MIC_NOTE, APP_NOTE) out of app.js and prints them as JSON,
   so tests/test_calm_pages.py can count their words. Nothing of the app runs. */
const fs = require("fs");
const path = require("path");

const src = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "app.js"), "utf8");

function literal(name) {
  const start = src.indexOf(`const ${name} = `);
  if (start < 0) throw new Error(`no ${name}`);
  const from = src.indexOf("=", start) + 1;
  // the literal ends at the first "};" or "];" that closes a line
  const end = src.slice(from).search(/[}\]];\r?\n/);
  const text = src.slice(from, from + end + 1).trim();
  return new Function(`return (${text});`)();
}

console.log(JSON.stringify({ fx: literal("FX_NOTES"), mic: literal("MIC_NOTE"), app: literal("APP_NOTE") }));
