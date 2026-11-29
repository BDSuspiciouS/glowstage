"use strict";
// Runs Ctrl+K's settings search (glowstage/ui/commands.js) for tests/test_setup_find.py:
// reads a list of typed texts as JSON on stdin, prints [[text, [{name, go}, ...]], ...] as JSON.
const path = require("path");
const Commands = require(path.join(__dirname, "..", "glowstage", "ui", "commands.js"));
let raw = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", c => { raw += c; });
process.stdin.on("end", () => {
  const inputs = JSON.parse(raw);
  process.stdout.write(JSON.stringify(inputs.map(text => [text, Commands.findSettings(text).map(s => ({ name: s.name, go: s.go }))])));
});
