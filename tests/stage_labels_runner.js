"use strict";
/* Runs the stage's label placement (glowstage/ui/stage.js) in Node, for tests/test_stage_labels.py: reads one JSON case
   from stdin, prints one JSON answer. The placement and drawing-box code is the real one. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const src = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "stage.js"), "utf8").replace(/\r\n/g, "\n");
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const ctx = { console, Math, JSON, clamp: (v, lo, hi) => Math.min(hi, Math.max(lo, v)) };
vm.createContext(ctx);
vm.runInContext(src + "\nthis.ST = ST; this.placeLabels = placeLabels; this.stageText = stageText; this.fixtureBox = fixtureBox; this.TAPE_H = TAPE_H;", ctx);

const out = { tapeH: ctx.TAPE_H };
if (input.labels) {
  out.spots = ctx.placeLabels(input.labels, input.blocked || [], input.w, input.h);
  out.again = ctx.placeLabels(input.labels, input.blocked || [], input.w, input.h);
} else {      // the whole stage: lights as layoutStage draws them, text measured at 6.5 px a letter
  const pen = { save() {}, restore() {}, measureText: t => ({ width: t.length * 6.5 }) };
  const ST = ctx.ST;
  ST.w = input.w; ST.h = input.h;
  ST.bands = { backTop: 22, backBottom: 66, frontTop: 82, seatY: input.h - 22 };
  ST.fixtures = input.fixtures.map(f => ({ ...f, d: { name: f.name, online: true } }));
  const first = ctx.stageText(pen, "");
  out.tapes = first.tapes.map(t => ({ name: t.text, x: t.tx, y: t.ty, w: t.tw }));
  out.you = first.you;
  out.kept = ctx.stageText(pen, "") === first;      // (nothing changed: not placed again)
  ST.fixtures[0] = { ...ST.fixtures[0], x0: ST.fixtures[0].x0 + 5 };
  out.moved = ctx.stageText(pen, "") !== first;
  out.boxes = ST.fixtures.map(f => ({ name: f.d.name, ...ctx.fixtureBox(f) }));
}
console.log(JSON.stringify(out));
