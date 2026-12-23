"use strict";
/* The stage plot: every light drawn where it is in the room, as seen from the desk chair, glowing
   in the colors it shows right now. The light show uses the same layout: chases run from left to
   right across the front, lights on the back wall glow together as one wash. In Arrange mode the
   lights can be dragged into place (that's stored as the show layout). */

const LABEL_FONT = "600 12px 'Segoe UI Variable Text', 'Segoe UI', sans-serif";
const WORD_FONT = "500 11.5px 'Segoe UI Variable Text', 'Segoe UI', sans-serif";      // ("Back wall", "Left", "Right", "You")
const EMPTY_FONT = "12px 'Segoe UI Variable Text', 'Segoe UI', sans-serif";
const TAPE_H = 15, EDGE = 4;      // a name's height, and how close to the canvas edge it may come
const OFF_RGB = [29, 28, 34];

const ST = {
  canvas: null, ctx: null, w: 0, h: 0, dpr: 1, zoom: 1,      // (w and h are in the stage's own pixels, before "Text and control size"; dpr and zoom are what one of them is on the screen)
  fixtures: [],        // drawn this frame: {d, layer, type, x0, x1, y, y0, y1, a, b, rev}
  bands: null,         // {backTop, backBottom, frontTop, seatY}
  live: {},            // id -> ["#rrggbb", ...] from the engine
  smooth: {},          // id -> [[r,g,b], ...] eased toward the live colors
  pending: {},         // id -> {start, end, layer} while dragging / until the backend has it
  drag: null,
  focus: null,         // the light picked in Arrange mode
  lastDraw: 0,
  hudSig: "",
  text: null,          // where the names and "You" go: {sig, tapes, you}, placed again only when the layout changes
};

/** The light picked in Arrange mode, while it is still a light you can see (a hidden or removed one has no place to move). */
const focusLight = () => { const d = ST.focus && byId(ST.focus); return d && !d.hidden ? d : null; };

const stageOf = d => ST.pending[d.id] || (S.data.stage && S.data.stage[d.id]) || { start: 0, end: 1, layer: "front", custom: false };

function fixtureType(d) {
  if (d.kind === "nanoleaf") return "panels";
  if (d.kind === "qmk" || (d.kind === "steelseries" && d.deviceType === "KEYBOARD")) return "keys";
  if ((d.pixels || 0) <= 1) return "bulb";
  if (d.group === "pc") return "pc";
  return "strip";
}

/* ---- colors ---- */

function resample(list, n) {
  if (!list.length) return Array(n).fill(OFF_RGB);
  return Array.from({ length: n }, (_, i) => list[Math.min(list.length - 1, Math.floor((i + 0.5) * list.length / n))]);
}

function fixtureColors(d, n, rev) {
  const st = d.state;
  if (!d.online || !st.on) return Array(n).fill(OFF_RGB);
  const live = ST.live[d.id];
  let target;
  if (live && live.length) {
    target = resample(live.map(hexToRgb).filter(Boolean), n);
    if (rev) target = target.reverse();
  } else {
    const f = 0.25 + 0.75 * st.brightness / 100;
    const c1 = hexToRgb(st.color) || [255, 255, 255], c2 = hexToRgb(st.color2) || c1;
    if (st.mode === "color") target = Array(n).fill(scaleRgb(c1, f));
    else target = Array.from({ length: n }, (_, i) => scaleRgb(lerp(c1, c2, n > 1 ? i / (n - 1) : 0), f * 0.8));
  }
  // ease toward the target so 15 updates a second still move smoothly
  const prev = ST.smooth[d.id];
  const out = prev && prev.length === n ? prev.map((p, i) => lerp(p, target[i], 0.5)) : target.map(c => c.slice());
  ST.smooth[d.id] = out;
  return out;
}
const rgbCss = (c, a = 1) => `rgba(${Math.round(c[0])},${Math.round(c[1])},${Math.round(c[2])},${a})`;
const luma = c => (0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]) / 255;
function average(colors) {
  const s = [0, 0, 0];
  for (const c of colors) { s[0] += c[0]; s[1] += c[1]; s[2] += c[2]; }
  return s.map(v => v / Math.max(1, colors.length));
}

/* ---- layout ---- */

function layoutStage() {
  const W = ST.w, H = ST.h, padX = 26;
  const devs = visible();
  const usable = W - padX * 2;
  const back = [], front = [];
  for (const d of devs) {
    const s = stageOf(d), type = fixtureType(d);
    let a = Math.min(s.start, s.end), b = Math.max(s.start, s.end);
    if (type === "bulb") { const c = (a + b) / 2; a = c - 0.035; b = c + 0.035; }
    (s.layer === "back" ? back : front).push({ d, type, a, b, rev: s.start > s.end, layer: s.layer === "back" ? "back" : "front", custom: !!s.custom });
  }
  // front lanes: overlapping lights stack; the keyboard sits on the desk, nearest to you
  const keys = front.filter(f => f.type === "keys");
  const rest = front.filter(f => f.type !== "keys").sort((p, q) => p.a - q.a || (q.b - q.a) - (p.b - p.a));
  const ends = [];
  for (const it of rest) {
    let lane = ends.findIndex(e => e <= it.a - 0.015);
    if (lane < 0) { lane = ends.length; ends.push(0); }
    ends[lane] = it.b;
    it.lane = lane;
  }
  const lanes = ends.length + (keys.length ? 1 : 0);
  for (const k of keys) k.lane = ends.length;

  const compact = H < 340;
  const backTop = compact ? 22 : 26, backRow = compact ? 40 : 48;
  const backBottom = backTop + backRow + 4;
  const seatY = H - (compact ? 22 : 30);
  const frontTop = backBottom + (compact ? 16 : 30);
  const laneH = clamp((seatY - 18 - frontTop) / Math.max(1, lanes), 40, 110);
  ST.bands = { backTop, backBottom, frontTop, seatY, padX, usable };

  const fixtures = [];
  back.forEach((f, i) => {   // the back wall is one wash: its lights share the row side by side
    const y = backTop + 18, cell = usable / back.length;
    fixtures.push({ ...f, x0: padX + i * cell + (i ? 8 : 0), x1: padX + (i + 1) * cell - (i < back.length - 1 ? 8 : 0), y, y0: y - 16, y1: y + 22 });
  });
  const spare = Math.max(0, seatY - 18 - frontTop - lanes * laneH);   // a tall window: float the lights a bit lower
  for (const f of front) {
    const y = frontTop + spare * 0.35 + f.lane * laneH + 14;
    const x0 = padX + f.a * usable, x1 = padX + f.b * usable;
    fixtures.push({ ...f, x0, x1, y, y0: y - 16, y1: y + 26 });
  }
  ST.fixtures = fixtures;
}

/* ---- drawing ---- */

function drawStage(ts) {
  requestAnimationFrame(drawStage);
  if (!S.data || !ST.ctx) return;
  if (ST.fit && ((window.devicePixelRatio || 1) !== ST.dpr || uiZoom() !== ST.zoom)) ST.fit();      // (a new "Text and control size", or the window moved to a screen with another scale: the canvas must follow or it blurs)
  if (!ST.w) return;
  const busy = Object.keys(ST.live).length || ST.drag;
  if (ts - ST.lastDraw < (busy && !STILL.matches ? 33 : 250)) return;
  ST.lastDraw = ts;

  layoutStage();
  const ctx = ST.ctx, W = ST.w, H = ST.h, B = ST.bands;
  ctx.setTransform(ST.dpr * ST.zoom, 0, 0, ST.dpr * ST.zoom, 0, 0);      // (everything below is drawn in the stage's own pixels: text and lights grow with the window)
  ctx.clearRect(0, 0, W, H);

  const arranging = S.arrange;
  const wallText = ST.fixtures.some(f => f.layer === "back") ? "" : arranging ? "Drop lights here that are behind you" : "Nothing on the wall behind you";
  const words = stageText(ctx, wallText);
  // back wall
  ctx.fillStyle = "rgba(255, 255, 255, 0.025)";
  roundRect(ctx, 10, 10, W - 20, B.backBottom - 4, 8);
  ctx.fill();
  if (arranging) {
    ctx.setLineDash([4, 5]);
    ctx.strokeStyle = "rgba(255, 255, 255, 0.22)";
    ctx.stroke();
    ctx.setLineDash([]);
  }
  label(ctx, "Back wall", 20, 26, "rgba(156, 156, 165, 0.75)");
  if (wallText) {
    ctx.fillStyle = "rgba(155, 150, 163, 0.5)";
    ctx.font = EMPTY_FONT;
    ctx.textAlign = "center";
    ctx.fillText(wallText, W / 2, (B.backTop + B.backBottom) / 2 + 8);
    ctx.textAlign = "left";
  }

  // seat and desk edge: the stage is seen from here
  ctx.strokeStyle = "rgba(155, 150, 163, 0.18)";
  ctx.setLineDash([2, 6]);
  ctx.beginPath(); ctx.moveTo(14, B.seatY - 8); ctx.lineTo(W - 14, B.seatY - 8); ctx.stroke();
  ctx.setLineDash([]);
  label(ctx, "Left", 16, B.seatY + 8, "rgba(156, 156, 165, 0.5)");
  label(ctx, "Right", W - 16, B.seatY + 8, "rgba(156, 156, 165, 0.5)", "right");
  ctx.fillStyle = "rgba(243, 241, 237, 0.75)";
  ctx.beginPath(); ctx.moveTo(W / 2, B.seatY - 2); ctx.lineTo(W / 2 - 7, B.seatY + 8); ctx.lineTo(W / 2 + 7, B.seatY + 8); ctx.closePath(); ctx.fill();
  if (words.you) label(ctx, "You", words.you.x, words.you.y + 11, "rgba(243, 241, 237, 0.75)");

  // pass 1: light spilling onto the floor and wall
  const colorsOf = new Map();
  ctx.globalCompositeOperation = "lighter";
  for (const f of ST.fixtures) {
    const n = ledCount(f);
    const colors = fixtureColors(f.d, n, f.rev);
    colorsOf.set(f, colors);
    const avg = average(colors), l = luma(avg);
    if (l < 0.02) continue;
    const cx = (f.x0 + f.x1) / 2, rx = (f.x1 - f.x0) / 2 + (f.layer === "back" ? 10 : 34);
    const cy = f.layer === "back" ? f.y + 4 : f.y + 16, ry = f.layer === "back" ? 26 : 46;
    const g = ctx.createRadialGradient(0, 0, 0, 0, 0, 1);
    const k = Math.min(0.55, 0.12 + l * 0.7);
    g.addColorStop(0, rgbCss(avg, k));
    g.addColorStop(1, rgbCss(avg, 0));
    ctx.save();
    ctx.translate(cx, cy);
    ctx.scale(rx, ry);
    ctx.fillStyle = g;
    ctx.beginPath(); ctx.arc(0, 0, 1, 0, Math.PI * 2); ctx.fill();
    ctx.restore();
  }
  ctx.globalCompositeOperation = "source-over";

  // pass 2: the fixtures, their LEDs and tape labels
  const sel = new Set(S.selected || []);
  for (const f of ST.fixtures) {
    drawFixture(ctx, f, colorsOf.get(f));
    const picked = arranging ? ST.focus === f.d.id : sel.has(f.d.id);
    if (picked) brackets(ctx, f);
    if (arranging) handles(ctx, f, ST.focus === f.d.id);
  }
  for (const t of words.tapes) tape(ctx, t);
}

/* ---- where the names go ---- */

const overlaps = (p, q) => p.x < q.x + q.w && q.x < p.x + p.w && p.y < q.y + q.h && q.y < p.y + p.h;
const grown = (r, dx, dy) => ({ x: r.x - dx, y: r.y - dy, w: r.w + 2 * dx, h: r.h + 2 * dy });
/** Is a text box at (x, y) inside the canvas and clear of everything in `taken`? */
const isFree = (x, y, w, taken, W, H) => x >= EDGE && y >= 0 && x + w <= W - EDGE && y + TAPE_H <= H
  && !taken.some(o => overlaps({ x, y, w, h: TAPE_H }, o));

/** Places each light's name, and changes nothing else: pure, so the same boxes always give the same places.
    labels: [{w, box: {x, y, w, h} of the drawn light, home: {x, y} where the name goes when there is room}];
    blocked: boxes no name may cover (fixed words, marks). Every light's own drawing is blocked too.
    A name is tried below its light, then above, then beside it, then in the free spot nearest to it. */
function placeLabels(labels, blocked, W, H) {
  const taken = [...blocked, ...labels.map(l => grown(l.box, 2, 1))];
  const out = [];
  for (const { w, box, home } of labels) {
    const fit = x => clamp(x, EDGE, Math.max(EDGE, W - EDGE - w));
    const cx = box.x + box.w / 2, cy = box.y + box.h / 2;
    const along = [home.x, cx - w / 2, box.x + box.w - w].map(fit);
    const below = box.y + box.h + 1, above = box.y - 1 - TAPE_H;
    const near = [
      ...[home.y, below].flatMap(y => along.map(x => [x, y])),
      ...along.map(x => [x, above]),
      ...[0, -8, 8].flatMap(dy => [[box.x + box.w + 6, cy - TAPE_H / 2 + dy], [box.x - 6 - w, cy - TAPE_H / 2 + dy]]),
    ];
    let spot = near.find(([x, y]) => isFree(x, y, w, taken, W, H));
    if (!spot) {      // (crowded: any free spot touches an edge of something, so those are the ones to look at)
      const xs = [...along, EDGE, W - EDGE - w, ...taken.flatMap(o => [o.x + o.w, o.x - w])];
      const ys = [home.y, above, 0, H - TAPE_H, ...taken.flatMap(o => [o.y + o.h, o.y - TAPE_H])];
      let best = Infinity;
      for (const y of ys) for (const x of xs) {
        const dist = Math.hypot(x + w / 2 - cx, (y + TAPE_H / 2 - cy) * 2);      // (up or down reads as another light's sooner than sideways)
        if (dist < best && isFree(x, y, w, taken, W, H)) { best = dist; spot = [x, y]; }
      }
    }
    const [x, y] = spot || [fit(home.x), clamp(home.y, 0, H - TAPE_H)];      // (no room anywhere: still inside the canvas)
    taken.push({ x: x - 3, y, w: w + 6, h: TAPE_H });
    out.push({ x, y });
  }
  return out;
}

/** What a light's drawing covers (drawFixture), without its glow. */
function fixtureBox(f) {
  if (f.type === "bulb") return { x: (f.x0 + f.x1) / 2 - 12, y: f.y - 12, w: 24, h: 24 };
  const [up, down] = { strip: [5, 5], pc: [11, 11], keys: [12, 14], panels: [14, 12] }[f.type];
  return { x: f.x0, y: f.y - up, w: f.x1 - f.x0, h: up + down };
}

/* The names under the lights and the word "You" by your seat. Placed again only when the size, a light's place or a
   name changes, never for the colors: the names stand still while the lights move. */
function stageText(ctx, wallText) {
  const W = ST.w, H = ST.h, B = ST.bands;
  const sig = JSON.stringify([W, H, wallText, ...ST.fixtures.map(f => [f.d.name, f.d.online, f.d.paired, f.type, f.layer, f.x0, f.x1, f.y])]);
  if (ST.text && ST.text.sig === sig) return ST.text;
  ctx.save();
  const width = (font, text) => { ctx.font = font; return ctx.measureText(text).width; };
  const word = (text, x) => ({ x, y: B.seatY - 3, w: width(WORD_FONT, text), h: 14 });
  const back = width(WORD_FONT, "Back wall"), right = width(WORD_FONT, "Right");
  const blocked = [
    { x: 20, y: 15, w: back, h: 14 }, word("Left", 16), word("Right", W - 16 - right),
    { x: W / 2 - 7, y: B.seatY - 2, w: 14, h: 10 },      // (the mark where you sit)
  ];
  if (wallText) {
    const w = width(EMPTY_FONT, wallText);
    blocked.push({ x: (W - w) / 2, y: (B.backTop + B.backBottom) / 2 - 3, w, h: 14 });
  }
  // "You": beside its mark, or close by when a light is there; left out when there is no free spot near it
  const you = width(WORD_FONT, "You"), drawn = [...blocked, ...ST.fixtures.map(fixtureBox)];
  const at = [0, -14, 10].flatMap(dy => [0, 30, 60].flatMap(dx => [W / 2 + 12 + dx, W / 2 - 12 - you - dx].map(x => ({ x, y: B.seatY - 3 + dy }))))
    .find(p => p.y + 14 <= H && !drawn.some(o => overlaps({ x: p.x, y: p.y, w: you, h: 14 }, o))) || null;
  if (at) blocked.push({ x: at.x - 3, y: at.y, w: you + 6, h: 14 });

  const order = ST.fixtures.slice().sort((p, q) => p.x0 - q.x0);
  const labels = order.map(f => {
    const text = f.d.name + (f.d.online ? "" : f.d.paired === false ? " · not paired" : " · offline");
    const tw = Math.min(width(LABEL_FONT, text) + 4, Math.max(60, W - 40));
    const home = { x: f.type === "bulb" ? (f.x0 + f.x1) / 2 - tw / 2 : f.x0,
      y: f.layer === "back" ? f.y + 13 : f.y + (f.type === "keys" ? 21 : f.type === "pc" ? 19 : 14) };
    return { f, text, w: tw, box: fixtureBox(f), home };
  });
  ctx.restore();
  const tapes = placeLabels(labels, blocked, W, H).map((p, i) => ({ f: labels[i].f, text: labels[i].text, tx: p.x, ty: p.y, tw: labels[i].w }));
  ST.text = { sig, tapes, you: at };
  return ST.text;
}


function ledCount(f) {
  const w = f.x1 - f.x0;
  if (f.type === "bulb") return 1;
  if (f.type === "pc") return clamp(Math.floor(w / 16), 2, 14);
  if (f.type === "keys") return clamp(Math.floor(w / 9), 6, 28) * 2;
  if (f.type === "panels") return clamp(Math.floor(w / 26), 4, 30);
  return clamp(Math.floor(w / 7), 4, 64);
}

function drawFixture(ctx, f, colors) {
  const x0 = f.x0, x1 = f.x1, y = f.y, w = x1 - x0;
  const lit = c => luma(c) > 0.03;
  const glow = (c, blur) => { ctx.shadowColor = rgbCss(c, 0.9); ctx.shadowBlur = lit(c) ? blur : 0; };
  ctx.save();
  if (!f.d.online) ctx.globalAlpha = 0.5;
  if (f.type === "strip") {
    ctx.fillStyle = "#0c0b0f"; ctx.strokeStyle = "#2f2d37"; ctx.lineWidth = 1;
    roundRect(ctx, x0, y - 5, w, 10, 5); ctx.fill(); ctx.stroke();
    const step = w / colors.length;
    colors.forEach((c, i) => {
      ctx.fillStyle = lit(c) ? rgbCss(c) : "#1e1d24";
      glow(c, 7);
      ctx.beginPath(); ctx.arc(x0 + step * (i + 0.5), y, Math.min(2.6, step * 0.38), 0, Math.PI * 2); ctx.fill();
    });
  } else if (f.type === "pc") {
    ctx.fillStyle = "#0c0b0f"; ctx.strokeStyle = "#2f2d37";
    roundRect(ctx, x0, y - 11, w, 22, 5); ctx.fill(); ctx.stroke();
    const step = w / colors.length, r = Math.min(7, step * 0.36);
    colors.forEach((c, i) => {   // fans: rings of light
      ctx.strokeStyle = lit(c) ? rgbCss(c) : "#26242d"; ctx.lineWidth = 2.2;
      glow(c, 9);
      ctx.beginPath(); ctx.arc(x0 + step * (i + 0.5), y, r, 0, Math.PI * 2); ctx.stroke();
    });
  } else if (f.type === "keys") {
    ctx.fillStyle = "#0c0b0f"; ctx.strokeStyle = "#2f2d37";
    roundRect(ctx, x0, y - 12, w, 26, 4); ctx.fill(); ctx.stroke();
    const cols = colors.length / 2, step = w / cols;
    colors.forEach((c, i) => {
      const row = i < cols ? 0 : 1, col = i % cols;
      ctx.fillStyle = lit(c) ? rgbCss(c, 0.95) : "#1e1d24";
      glow(c, 5);
      roundRect(ctx, x0 + step * col + 2, y - 8 + row * 11, Math.max(2, step - 4), 7, 1.5); ctx.fill();
    });
  } else if (f.type === "panels") {
    const step = w / colors.length, s = Math.min(14, step * 0.62);
    colors.forEach((c, i) => {   // triangles, alternately up and down, like a panel set
      const cx = x0 + step * (i + 0.5), up = i % 2 === 0;
      ctx.fillStyle = lit(c) ? rgbCss(c, 0.95) : "#1e1d24";
      ctx.strokeStyle = "#0c0b0f"; ctx.lineWidth = 1.5;
      glow(c, 10);
      ctx.beginPath();
      if (up) { ctx.moveTo(cx, y - s); ctx.lineTo(cx + s, y + s * 0.7); ctx.lineTo(cx - s, y + s * 0.7); }
      else { ctx.moveTo(cx, y + s * 0.85); ctx.lineTo(cx + s, y - s * 0.85); ctx.lineTo(cx - s, y - s * 0.85); }
      ctx.closePath(); ctx.fill(); ctx.shadowBlur = 0; ctx.stroke();
    });
  } else {   // a bulb: one lens
    const c = colors[0], cx = (x0 + x1) / 2;
    ctx.fillStyle = "#0c0b0f";
    ctx.beginPath(); ctx.arc(cx, y, 12, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = lit(c) ? rgbCss(c) : "#1e1d24";
    glow(c, 16);
    ctx.beginPath(); ctx.arc(cx, y, 8.5, 0, Math.PI * 2); ctx.fill();
  }
  ctx.restore();
}

function tape(ctx, t) {
  const d = t.f.d, picked = S.arrange ? ST.focus === d.id : (S.selected || []).includes(d.id);
  ctx.save();
  ctx.font = LABEL_FONT;
  ctx.textBaseline = "middle";
  ctx.fillStyle = picked ? "#f3f1ed" : d.online ? "rgba(243, 241, 237, 0.62)" : "rgba(156, 156, 165, 0.45)";
  ctx.beginPath(); ctx.rect(t.tx, t.ty, t.tw, TAPE_H); ctx.clip();
  ctx.fillText(t.text, t.tx + 2, t.ty + TAPE_H / 2);
  ctx.restore();
}

function brackets(ctx, f) {
  const x0 = f.x0 - 7, x1 = f.x1 + 7, y0 = f.y - 18, y1 = f.y + (f.layer === "back" ? 30 : 36), k = 7;
  ctx.save();
  ctx.strokeStyle = "rgba(239, 233, 223, 0.85)"; ctx.lineWidth = 1.5;
  ctx.beginPath();
  for (const [x, y, dx, dy] of [[x0, y0, 1, 1], [x1, y0, -1, 1], [x0, y1, 1, -1], [x1, y1, -1, -1]]) {
    ctx.moveTo(x + dx * k, y); ctx.lineTo(x, y); ctx.lineTo(x, y + dy * k);
  }
  ctx.stroke();
  ctx.restore();
}

function handles(ctx, f, focused) {
  if (f.layer === "back" || f.type === "bulb") return;
  ctx.save();
  ctx.fillStyle = focused ? "#f3f1ed" : "rgba(243, 241, 237, 0.35)";
  for (const x of [f.x0, f.x1]) { roundRect(ctx, x - 2.5, f.y - 13, 5, 26, 2); ctx.fill(); }
  // which way the light runs: from its first LED to its last
  const head = f.rev ? f.x0 - 4 : f.x1 + 4, dir = f.rev ? -1 : 1;
  ctx.beginPath(); ctx.moveTo(head + dir * 7, f.y); ctx.lineTo(head, f.y - 5); ctx.lineTo(head, f.y + 5); ctx.closePath(); ctx.fill();
  ctx.restore();
}

function label(ctx, text, x, y, color, align = "left") {
  ctx.save();
  ctx.font = WORD_FONT;
  ctx.fillStyle = color; ctx.textAlign = align;
  ctx.fillText(text, x, y);
  ctx.restore();
}

function roundRect(ctx, x, y, w, h, r) {
  ctx.beginPath();
  if (ctx.roundRect) ctx.roundRect(x, y, w, h, r);
  else ctx.rect(x, y, w, h);
}

/* ---- the show readout under the stage ---- */

const SECTION_NAMES = { groove: "Groove", break: "Break", build: "Build-up", gap: "About to drop", drop: "Drop",
  calm: "Calm part", silent: "Waiting for music" };

function renderStage() {
  const empty = !visible().length;
  $("#plot-empty").hidden = !empty;
  if (empty) renderNoLights($("#plot-empty"));
  const hud = $("#plot-hud");
  const show = S.data.show;
  const sig = show ? JSON.stringify([show.style, show.section, show.bpm, show.half, show.chord, show.ai, show.genres, show.mood, show.mine]) : "";
  hud.hidden = !show || !!S.arrange;
  if (sig !== ST.hudSig) {
    ST.hudSig = sig;
    if (show) {
      // (one slim line: what it is, the reading, and a small word only where it is news; the rest on hover and for screen readers)
      const cell = (label, value, sub, cls = "", shown = "") => h("div", { class: "readout-cell", title: `${label}: ${value}${sub ? ` · ${sub}` : ""}` },
        h("span", { class: "readout-label", text: label }), h("span", { class: "sr-only", text: ": " }), h("span", { class: "readout-value " + cls, text: value }),
        shown ? h("span", { class: "readout-sub", text: shown, "aria-hidden": "true" }) : null,
        sub ? h("span", { class: "sr-only", text: `, ${sub}` }) : null);
      fill(hud,
        cell(show.ai ? "AI hears" : "Style", show.style || "…",
          show.ai ? [show.genres.slice(0, 2).join(", "), show.mood].filter(Boolean).join(" · ") : (show.aiError || "Still listening"),
          "", show.ai ? "" : show.aiError || ""),
        cell("Right now", SECTION_NAMES[show.section] || show.section || "…",
          show.section === "drop" ? "Everything goes" : show.section === "build" ? "Tension rising" : "", show.section === "drop" ? "is-hot" : ""),
        cell("Tempo", show.bpm ? `${show.bpm} BPM` : "Finding the beat", show.half ? "Half time" : "", "", show.half ? "Half time" : ""),
        cell("Harmony", show.chord || "…", show.mine ? "In your colors" : show.chord ? "Colors follow the chords" : ""));
    }
  }
  renderInspector();
}

function renderInspector() {
  const box = $("#inspector");
  $("#plot-floor").classList.toggle("is-arranging", !!S.arrange);
  $("#arrange").setAttribute("aria-pressed", String(!!S.arrange));
  $("#arrange span").textContent = S.arrange ? "Done" : "Arrange";
  $("#stage-reset").hidden = !S.arrange;
  const hint = $("#plot-hint"), hintText = S.arrange
    ? "Drag each light to where it is, as seen from your chair"
    : visible().length ? "Click a light to edit it · Ctrl+click for several" : "";
  if (hint.textContent !== hintText) hint.textContent = hintText;     // (a live line: only a real change is read out)
  box.hidden = !S.arrange;
  // The canvas is a picture until Arrange starts; then it takes the keys (and Tab stops there).
  const cv = ST.canvas;
  if (cv) {
    cv.tabIndex = S.arrange ? 0 : -1;
    cv.setAttribute("role", S.arrange ? "application" : "img");
    cv.setAttribute("aria-label", S.arrange
      ? "Stage editor. Up and Down pick a light, Left and Right move it, Plus and Minus make it wider or narrower, Shift for small steps."
      : "Your lights on the stage, as seen from your chair");
  }
  if (!S.arrange) return;
  const d = focusLight();
  const sig = d ? JSON.stringify([d.id, d.name, stageOf(d)]) : "none";
  if (box.dataset.sig === sig) return;
  box.dataset.sig = sig;
  const kept = box.contains(document.activeElement) ? document.activeElement.getAttribute("data-act") : null;
  // (the buttons are drawn anew when the light changes: the one you pressed must keep the focus, or a keyboard and a screen reader start over)
  const keepFocus = () => { if (kept !== null) (box.querySelector(`[data-act="${kept}"]`) || box.querySelector('[data-act="move"]') || cv).focus(); };
  if (!d) {
    fill(box, h("span", { class: "hint", text: "Drag a light to move it, drag its ends to make it wider." }),
      foldable("stage:more", "More",
        h("p", { class: "hint", text: "With the keyboard: Tab to the stage, Up and Down pick a light, Left and Right move it, Plus and Minus make it wider or narrower." }),
        h("p", { class: "hint", text: "Lights on the back wall glow together as one wash behind you." })));
    keepFocus();
    return;
  }
  const s = stageOf(d), type = fixtureType(d), back = s.layer === "back";
  const put = span => setStage(d.id, span);
  fill(box, 
    h("span", { class: "tape", text: back ? "Back wall" : "In front of you" }),
    h("span", { class: "inspector-name", text: d.name }),
    h("span", { class: "spacer" }),
    !back && type !== "bulb" ? h("button", { class: "btn", type: "button", "data-act": "flip", text: "Flip direction", title: "The light runs the other way",
      onclick: () => put([s.end, s.start, s.layer]) }) : null,
    h("button", { class: "btn", type: "button", "data-act": "move", text: back ? "Move to the front" : "Move to the back wall",
      onclick: () => put(back ? (type === "bulb" ? [0.465, 0.535, "front"] : [0.3, 0.7, "front"]) : [0, 1, "back"]) }),
    s.custom ? h("button", { class: "btn btn-quiet", type: "button", "data-act": "auto", text: "Auto place", title: "Put it where Glowstage would",
      onclick: () => put(null) }) : null);
  keepFocus();
}

/** Where a light stands, in words: the stage drawing has no text of its own for a screen reader. */
function stageWords(d) {
  if (!d) return "";
  const s = stageOf(d);
  if (s.layer === "back") return `${d.name}, on the back wall`;
  const a = Math.round(Math.min(s.start, s.end) * 100), b = Math.round(Math.max(s.start, s.end) * 100);
  return `${d.name}, in front of you, from ${a} to ${b} percent across, left to right`;
}

/** Says something to screen readers (the stage's own live line; nothing shows). */
function stageSay(text) {
  const live = $("#stage-live");
  live.textContent = "";
  setTimeout(() => { live.textContent = text; }, 40);     // (a changed text is read again, even when it's the same words)
}

async function setStage(id, span) {
  const mine = span ? { start: span[0], end: span[1], layer: span[2], custom: true } : undefined;
  if (mine) ST.pending[id] = mine;
  else delete ST.pending[id];
  const release = () => { if (ST.pending[id] === mine) delete ST.pending[id]; };   // (a newer move of this light keeps its own marker)
  const r = await callRaw("set_stage", id, span);
  if (!r.ok) { release(); toast(r.error, true); }
  await refresh(true);
  // (a poll that was already on its way answers with the old place: keep the marker until the window has the new one, or the light jumps back for a moment)
  const shown = () => { const t = S.data && S.data.stage && S.data.stage[id]; return !!t && t.layer === mine.layer && Math.abs(t.start - mine.start) < 0.002 && Math.abs(t.end - mine.end) < 0.002; };
  if (r.ok && mine && ST.pending[id] === mine && !shown()) await refresh(true);
  release();
  renderStage();
}

/* ---- pointer and keyboard ---- */

function fixtureAt(x, y) {
  for (let i = ST.fixtures.length - 1; i >= 0; i--) {
    const f = ST.fixtures[i];
    const pad = f.type === "bulb" ? 14 : 8;
    if (x >= f.x0 - pad && x <= f.x1 + pad && y >= f.y0 && y <= f.y1) return f;
  }
  return null;
}
const toStage = x => clamp((x - ST.bands.padX) / ST.bands.usable, 0, 1);

function bindStage() {
  ST.canvas = $("#plot-canvas");
  ST.ctx = ST.canvas.getContext("2d");
  ST.canvas.tabIndex = -1;       // (renderInspector makes it a Tab stop while Arrange is on)
  const floor = $("#plot-floor");
  const fit = () => {
    const r = floor.getBoundingClientRect();         // (on the screen's scale: with "Text and control size" at 150% it is 1.5 times the stage's own pixels)
    ST.dpr = window.devicePixelRatio || 1;
    ST.zoom = uiZoom();
    ST.w = r.width / ST.zoom; ST.h = r.height / ST.zoom;
    ST.canvas.width = Math.round(r.width * ST.dpr);
    ST.canvas.height = Math.round(r.height * ST.dpr);
    ST.lastDraw = 0;
    if (ST.drag) ST.drag.rebase = true;      // (the stage is another size now: the drag goes on from where the light is, not from where the pointer was)
  };
  ST.fit = fit;
  new ResizeObserver(fit).observe(floor);
  fit();

  // (the pointer and the canvas are on the screen's scale, the stage's lights on its own: divided by "Text and control size", so a light sits under the pointer at any size)
  const pos = e => { const r = ST.canvas.getBoundingClientRect(), z = ST.zoom || 1; return [(e.clientX - r.left) / z, (e.clientY - r.top) / z]; };
  ST.canvas.addEventListener("pointerdown", e => {
    if (!S.data) return;
    const [x, y] = pos(e);
    const f = fixtureAt(x, y);
    if (!S.arrange) {
      if (f) selectStrip(f.d.id, e.ctrlKey || e.shiftKey || e.metaKey);
      else selectStrip("__all");
      return;
    }
    if (ST.drag || !e.isPrimary || (e.pointerType === "mouse" && e.button !== 0)) return;     // (a second finger or the right button doesn't take another light)
    ST.focus = f ? f.d.id : null;
    renderInspector();
    if (!f) return;
    const s = stageOf(f.d);
    let mode = "move";
    if (f.layer !== "back" && f.type !== "bulb") {
      const dl = Math.abs(x - f.x0), dr = Math.abs(x - f.x1);     // (on a narrow light both ends are close: the nearer one)
      if (dl < 9 && dl <= dr) mode = "left";
      else if (dr < 9) mode = "right";
    }
    ST.drag = { id: f.d.id, pointerId: e.pointerId, mode, x0: x, y0: y, a: f.a, b: f.b, rev: f.rev, layer: f.layer, type: f.type, moved: false, start: s };
    try { ST.canvas.setPointerCapture(e.pointerId); } catch { /* the drag still follows the pointer over the canvas */ }
    floor.classList.add("is-dragging");
  });
  ST.canvas.addEventListener("pointermove", e => {
    const [x, y] = pos(e);
    if (!ST.drag) {
      if (S.arrange) {
        const f = fixtureAt(x, y);
        const edge = f && f.layer !== "back" && f.type !== "bulb" && (Math.abs(x - f.x0) < 9 || Math.abs(x - f.x1) < 9);
        ST.canvas.style.cursor = edge ? "ew-resize" : f ? "grab" : "";
      } else ST.canvas.style.cursor = fixtureAt(x, y) ? "pointer" : "";
      return;
    }
    const g = ST.drag;
    if (e.pointerId !== g.pointerId || !ST.bands || !(ST.bands.usable > 0)) return;      // (another finger; or a stage with no width to measure on: the page is hidden)
    if (g.rebase) {
      const p = ST.pending[g.id];
      if (p) { g.a = Math.min(p.start, p.end); g.b = Math.max(p.start, p.end); g.layer = p.layer; }
      g.x0 = x; g.rebase = false;
    }
    if (!g.moved && Math.hypot(x - g.x0, y - g.y0) < 4) return;       // a click, not a drag: a hand shakes a pixel or two
    g.moved = true;
    const dx = (x - g.x0) / ST.bands.usable;
    const toBack = y < ST.bands.backBottom + 8;
    let a = g.a, b = g.b, layer = toBack ? "back" : "front";
    if (g.layer === "back" && layer === "front") {           // pulled off the wall: give it a place in front
      const w = g.type === "bulb" ? 0.07 : 0.34, c = toStage(x);
      a = clamp(c - w / 2, 0, 1 - w); b = a + w;
    } else if (layer === "back") {
      a = 0; b = 1;
    } else if (g.mode === "move") {
      const w = b - a; a = clamp(a + dx, 0, 1 - w); b = a + w;
    } else if (g.mode === "left") a = clamp(a + dx, 0, b - 0.04);
    else b = clamp(b + dx, a + 0.04, 1);
    if (!Number.isFinite(a) || !Number.isFinite(b)) return;
    ST.pending[g.id] = g.rev ? { start: b, end: a, layer, custom: true } : { start: a, end: b, layer, custom: true };
    ST.lastDraw = 0;
  });
  const end = async e => {
    const g = ST.drag;
    if (!g || (e && e.pointerId !== undefined && e.pointerId !== g.pointerId)) return;
    ST.drag = null;
    floor.classList.remove("is-dragging");
    ST.lastDraw = 0;
    if (!g.moved) return;                    // (a click: nothing moved, nothing to save)
    const p = ST.pending[g.id], s0 = g.start;
    const same = p && p.layer === s0.layer && Math.abs(p.start - s0.start) < 0.0005 && Math.abs(p.end - s0.end) < 0.0005;
    if (!p || same) { delete ST.pending[g.id]; return; }
    await setStage(g.id, [p.start, p.end, p.layer]);
  };
  ST.canvas.addEventListener("pointerup", end);
  ST.canvas.addEventListener("pointercancel", end);
  ST.canvas.addEventListener("lostpointercapture", end);      // (the pointer was taken away without a pointerup, say the page was hidden: the light must not stay grabbed)
  // The keyboard (Arrange mode): Up and Down pick a light, Left and Right move it along the stage.
  ST.canvas.addEventListener("keydown", async e => {
    if (!S.arrange || e.altKey || e.ctrlKey || e.metaKey) return;
    const pick = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (pick || e.key === "Home" || e.key === "End") {
      const ids = [...new Set(ST.fixtures.slice().sort((p, q) => p.x0 - q.x0).map(f => f.d.id))];
      if (!ids.length) return;
      e.preventDefault();
      const at = ids.indexOf(ST.focus);
      ST.focus = e.key === "Home" ? ids[0] : e.key === "End" ? ids[ids.length - 1]
        : ids[at < 0 ? (pick > 0 ? 0 : ids.length - 1) : (at + pick + ids.length) % ids.length];
      ST.lastDraw = 0;
      renderInspector();
      stageSay(stageWords(byId(ST.focus)));
      return;
    }
    const d = focusLight();
    const grow = { "+": 1, "=": 1, "-": -1, "_": -1 }[e.key];        // (the ends of a light can be dragged wider or narrower: this is the same without a mouse)
    if (d && grow) {
      e.preventDefault();
      const s = stageOf(d);
      if (s.layer === "back") { stageSay(`${d.name} is on the back wall and has no width to change.`); return; }
      if (fixtureType(d) === "bulb") { stageSay(`${d.name} is a single bulb and has no width to change.`); return; }
      const a = Math.min(s.start, s.end), b = Math.max(s.start, s.end);
      const nw = clamp(b - a + grow * (e.shiftKey ? 0.02 : 0.06), 0.04, 1);
      const na = clamp((a + b) / 2 - nw / 2, 0, 1 - nw), nb = na + nw;
      await setStage(d.id, s.start > s.end ? [nb, na, s.layer] : [na, nb, s.layer]);
      stageSay(stageWords(d));
      return;
    }
    const dir = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (!d || !dir) return;
    e.preventDefault();
    const s = stageOf(d), step = e.shiftKey ? 0.01 : 0.03;
    if (s.layer === "back") { stageSay(`${d.name} is on the back wall and glows as one wash. Use Move to the front to place it.`); return; }
    const lo = Math.min(s.start, s.end), hi = Math.max(s.start, s.end), bulb = fixtureType(d) === "bulb";
    const w = bulb ? 0.07 : hi - lo, a = bulb ? (lo + hi) / 2 - w / 2 : lo;      // (a bulb is drawn as a small dot around its middle, whatever width it was saved with)
    const na = clamp(a + dir * step, 0, 1 - w), nb = na + w;
    await setStage(d.id, s.start > s.end ? [nb, na, s.layer] : [na, nb, s.layer]);
    stageSay(stageWords(d));
  });

  $("#arrange").addEventListener("click", () => {
    if (!S.arrange && !visible().length) return noLights();
    S.arrange = !S.arrange;
    ST.focus = S.arrange && S.selected && S.selected.length === 1 ? S.selected[0] : null;
    ST.lastDraw = 0;
    renderStage();
  });
  $("#stage-reset").addEventListener("click", () => openModal({
    title: "Reset the stage layout?",
    body: h("p", { class: "hint", text: "Every light goes back to where Glowstage places it on its own." }),
    ok: "Reset layout",
    onOk: async () => { await call("reset_stage"); ST.pending = {}; refresh(true); return true; },
  }));
  $("#plot-setup").addEventListener("click", () => {
    if (S.data.devices.length) return openSettings();     // (only hidden lights: Setup is where they are shown again)
    go("home");                                           // (no light at all: Home's start screen, and it searches)
    $("#start-find").focus({ preventScroll: true });
    findLights();
  });
  $("#plot-pc").addEventListener("click", () => showNew("setup:pc"));

  requestAnimationFrame(drawStage);
  pollLive();
}

/* What the lights running an app effect show right now: about 14 times a second while any does, on Home and the light show (the pages that draw it). */
async function pollLive() {
  let wait = 400;
  try {
    const running = S.data && !document.hidden && (S.page === "home" || S.page === "show") && visible().some(d => d.online && d.state.on && d.state.mode === "effect");
    if (running) {
      const r = await callRaw("get_live");
      if (r && r.ok) ST.live = r.result || {};
      wait = 70;
    } else if (Object.keys(ST.live).length) ST.live = {};
  } finally {
    setTimeout(pollLive, wait);
  }
}
