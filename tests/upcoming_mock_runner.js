"use strict";
/* Runs the sample backend (glowstage/ui/mock.js) outside a page for tests/test_upcoming.py: argument one is the query string
   (such as ?upcoming); prints what its upcoming() answers, as JSON. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const src = fs.readFileSync(path.join(__dirname, "..", "glowstage", "ui", "mock.js"), "utf8");
const ctx = {
  location: { search: process.argv[2] || "" }, setTimeout: () => 0, setInterval: () => 0, console, Date, JSON, Math, Promise, URLSearchParams,
  document: { addEventListener() {}, createElement: () => ({}) }, localStorage: {}, navigator: {},
};
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(src, ctx);
ctx.window.pywebview.api.upcoming().then(r => console.log(JSON.stringify(r)));
