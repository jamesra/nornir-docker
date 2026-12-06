import { lookBar } from "../look.js";
import { overlayLayer, overlayToggle } from "../overlay.js";
import { frameColours, paintFrame, choiceFrame, drawFrameLabel } from "../frames.js";
import { COLOURS } from "../palette.js";
// approve_images: flicker / side by side / one at a time, all frames sharing one pan and zoom (drag, wheel, pinch).
// A metrics table from payload.metrics. Close-up: press it, then tap a spot; the answer carries the full-res point
// in that frame and the visible radius, and the question stays open until the agent's follow-up is answered.
// Where a tile goes (James, 2026-12-01): "Mis-merge" (tap the wrong seams first; the answer carries the marks),
// "Show more candidates" (keeps it open), and "None fits": with payload.place it opens the image_overlap placement
// of the tile (place.b) on its neighbourhood (place.a) and answers "placed".
// Where to cut (James, 2026-12-03, q000702), on every question: tap bad seams ("Mark wrong seams") or tap a polyline
// across the mosaic ("Cut line", "End line"); "Cut at marks" answers with them, and "Needs work" carries them too.
// Marks and lines are full-res [y, x] in the shared frame (as close-up points), drawn on every frame, and record the
// label of the frame they were made on. With frames[i].tile_centres ({id: [y, x]}, full-res frame px) each mark is
// resolved to its two nearest tiles and each line to the tile joins it crosses (the segment between two neighbouring
// tiles' centres crosses the line; neighbours: frames[i].tile_boxes overlap, else centres within 1.5 tile pitches);
// data.cuts is their union, one {tiles, point, frame} per join. Tile outlines show while marking.
// One at a time (James, 2026-12-03, q000701): the frames are chips on their own row, each with an image icon and its
// frame colour (also beside the label on the view); the shown one is filled. frames[i].overlay: shapes drawn over that
// frame by overlay.js (seams that got worse or better, ...), with a "Show overlay" box.
// Frame colours (James, 2026-12-03, frames.js): the view's border is the shown frame's colour (each panel its own in
// side by side), and so are its chip, its corner label and the answer options tied to it (choices[i].frame, or the
// one frame label a choice names).

export async function view(q, ctx) {
  const { el } = ctx;
  const p = q.payload;
  const colours = frameColours(p.frames.map(f => f.label));
  const frames = await Promise.all(p.frames.map(async f => ({ ...f, ds: f.ds || 1, style: colours.get(f.label), colour: colours.get(f.label).colour,
    img: await ctx.loadImage(ctx.imageUrl(f.image)) })));
  const W0 = Math.max(...frames.map(f => f.img.naturalWidth * f.ds)), H0 = Math.max(...frames.map(f => f.img.naturalHeight * f.ds));
  const v = { cx: W0 / 2, cy: H0 / 2, s: 0 };   // full-res centre and screen px per full-res px (0: fit on first draw)
  let mode = frames.length > 1 ? "flicker" : "single", cur = 0, timer = null, period = 1500, closeup = false, mark = null, marking = false, lining = false;
  const marks = [], lines = [];
  let drawing = null;     // the cut line being drawn: {points, frame}; flicker holds still meanwhile
  const added = [];       // marks and lines in the order made, for Undo
  const tables = new Map();   // frame label -> {ids, c, pairs}: its tile centres and neighbour pairs, built on use
  const holder = el("div", { "data-viewer": "" });
  let canvases = [];
  let look = null, lookShows = null;   // the display window bar, and the frames the canvases showed when it last applied

  function fit(cv) { if (!v.s) v.s = Math.min(cv.width / W0, cv.height / H0); }

  function draw() {
    frameChips.forEach((b, i) => b.classList.toggle("toggled", i === cur));
    canvases.forEach(({ cv, idx, layer, wrap }) => {
      const r = cv.getBoundingClientRect();
      const dpr = window.devicePixelRatio || 1;
      cv.width = Math.max(1, Math.round(r.width * dpr)); cv.height = Math.max(1, Math.round(r.height * dpr));
      fit({ width: r.width, height: r.height });
      const g = cv.getContext("2d");
      g.setTransform(1, 0, 0, 1, 0, 0);
      g.fillStyle = "#000"; g.fillRect(0, 0, cv.width, cv.height);
      const f = frames[idx === null ? cur : idx];
      paintFrame(wrap, f.style);
      wrap.dataset.frame = f.label;
      const k = v.s * dpr;
      g.imageSmoothingEnabled = v.s * f.ds < 2;
      g.setTransform(k * f.ds, 0, 0, k * f.ds, cv.width / 2 - v.cx * k, cv.height / 2 - v.cy * k);
      g.drawImage(f.img, 0, 0);
      g.setTransform(1, 0, 0, 1, 0, 0);
      if ((marking || lining) && f.tile_boxes) {
        g.strokeStyle = "rgba(255,255,255,.35)"; g.lineWidth = 1 * dpr;
        for (const b of Object.values(f.tile_boxes)) g.strokeRect(cv.width / 2 + (b[1] - v.cx) * k, cv.height / 2 + (b[0] - v.cy) * k, (b[3] - b[1]) * k, (b[2] - b[0]) * k);
      }
      const sx = pt => cv.width / 2 + (pt[1] - v.cx) * k, sy = pt => cv.height / 2 + (pt[0] - v.cy) * k;
      // Seam marks: the ring image_overlap and layout_merge draw (app.css .seam-mark: 24 px across, a 3 px ring in
      // the seam colour, a 1 px black edge outside), on every frame: they share one world frame.
      for (const m of marks) {
        const x = sx(m.point), y = sy(m.point);
        g.lineWidth = 3 * dpr; g.strokeStyle = COLOURS.seam;
        g.beginPath(); g.arc(x, y, 10.5 * dpr, 0, 2 * Math.PI); g.stroke();
        g.lineWidth = 1 * dpr; g.strokeStyle = "#000";
        g.beginPath(); g.arc(x, y, 12.5 * dpr, 0, 2 * Math.PI); g.stroke();
      }
      for (const ln of drawing ? [...lines, drawing] : lines) {
        g.strokeStyle = "#00e5ff"; g.fillStyle = "#00e5ff"; g.lineWidth = 3 * dpr;
        g.setLineDash(ln === drawing ? [8 * dpr, 6 * dpr] : []);
        g.beginPath();
        ln.points.forEach((pt, i) => (i ? g.lineTo(sx(pt), sy(pt)) : g.moveTo(sx(pt), sy(pt))));
        g.stroke();
        g.setLineDash([]);
        for (const pt of ln.points) { g.beginPath(); g.arc(sx(pt), sy(pt), 4 * dpr, 0, 7); g.fill(); }
      }
      const tab = table(f);
      if (tab) {   // the joins that will be cut, between the tile centres of the frame they were drawn on
        g.strokeStyle = "#ff3b30"; g.lineWidth = 4 * dpr;
        for (const c of cuts().cuts) {
          if (c.frame !== f.label) continue;
          const [a, b] = c.tiles.map(t => tab.c[tab.ids.indexOf(String(t))]);
          g.beginPath(); g.moveTo(sx(a), sy(a)); g.lineTo(sx(b), sy(b)); g.stroke();
        }
      }
      if (mark && mark.frame === f.label) {
        g.strokeStyle = "#ff3b30"; g.lineWidth = 3 * dpr;
        g.beginPath();
        g.arc(cv.width / 2 + (mark.point[1] - v.cx) * k, cv.height / 2 + (mark.point[0] - v.cy) * k, Math.max(8 * dpr, mark.radius * k), 0, 7);
        g.stroke();
      }
      drawFrameLabel(g, f.label, f.style, 16, dpr);   // the frame's colour, as its chip and border
      layer.draw(f.overlay, ([y, x]) => [r.width / 2 + (x - v.cx) * v.s, r.height / 2 + (y - v.cy) * v.s], v.s);
    });
    // each canvas wears the display window of the frame it shows now (flicker and One at a time switch frames)
    const showing = canvases.map(c => (c.idx === null ? cur : c.idx)).join();
    if (showing !== lookShows && look) { lookShows = showing; look.refresh(); }
  }

  function attach(cv, idx) {
    const pts = new Map();
    let moved = false, pinch = null;
    const toWorld = (x, y) => {
      const r = cv.getBoundingClientRect();
      return [v.cy + (y - r.top - r.height / 2) / v.s, v.cx + (x - r.left - r.width / 2) / v.s];
    };
    cv.addEventListener("pointerdown", e => { cv.setPointerCapture(e.pointerId); pts.set(e.pointerId, [e.clientX, e.clientY]); moved = false; pinch = null; });
    const layerOf = () => canvases.find(c => c.cv === cv)?.layer;
    const atLabel = e => { const r = cv.getBoundingClientRect(); return layerOf()?.hit(e.clientX - r.left, e.clientY - r.top); };
    cv.addEventListener("pointermove", e => {
      if (!pts.has(e.pointerId)) { if (e.pointerType === "mouse") atLabel(e); return; }
      const [px, py] = pts.get(e.pointerId);
      if (pts.size === 1) {
        if (Math.abs(e.clientX - px) + Math.abs(e.clientY - py) > 3) moved = true;
        if (moved) { v.cx -= (e.clientX - px) / v.s; v.cy -= (e.clientY - py) / v.s; pts.set(e.pointerId, [e.clientX, e.clientY]); draw(); }
      } else if (pts.size === 2) {
        pts.set(e.pointerId, [e.clientX, e.clientY]);
        const [a, b] = [...pts.values()];
        const d = Math.hypot(a[0] - b[0], a[1] - b[1]);
        if (pinch) zoomAt(d / pinch, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2, cv);
        pinch = d; moved = true;
      }
    });
    const up = e => {
      if (!pts.has(e.pointerId)) return;
      pts.delete(e.pointerId);
      if (!moved && marking && pts.size === 0) {
        const f = frames[idx === null ? cur : idx];
        const m = { point: toWorld(e.clientX, e.clientY).map(Math.round), frame: f.label };
        marks.push(m); added.push(m);
        changed();
      } else if (!moved && lining && pts.size === 0) {
        const f = frames[idx === null ? cur : idx];
        if (!drawing) drawing = { points: [], frame: f.label };
        drawing.points.push(toWorld(e.clientX, e.clientY).map(Math.round));
        changed();
      } else if (!moved && closeup && pts.size === 0) {
        const point = toWorld(e.clientX, e.clientY);
        const r = cv.getBoundingClientRect();
        const f = frames[idx === null ? cur : idx];
        mark = { point: point.map(Math.round), frame: f.label, radius: Math.round(Math.min(r.width, r.height) / 4 / v.s) };
        setCloseup(false);
        draw();
        ctx.answer("closeup", mark);
      } else if (!moved && pts.size === 0) {
        atLabel(e);   // a plain tap on an overlay shape shows its label
      }
      if (pts.size < 2) pinch = null;
    };
    cv.addEventListener("pointerup", up);
    cv.addEventListener("pointercancel", up);
    cv.addEventListener("wheel", e => { e.preventDefault(); zoomAt(Math.exp(-e.deltaY / 400), e.clientX, e.clientY, cv); }, { passive: false });
  }

  function zoomAt(factor, x, y, cv) {
    const r = cv.getBoundingClientRect();
    const wx = v.cx + (x - r.left - r.width / 2) / v.s, wy = v.cy + (y - r.top - r.height / 2) / v.s;
    v.s *= factor;
    v.cx = wx - (x - r.left - r.width / 2) / v.s; v.cy = wy - (y - r.top - r.height / 2) / v.s;
    draw();
  }

  function build() {
    clearInterval(timer); timer = null;
    lookShows = null;   // new canvases: the next draw gives them their frames' display windows
    let body;
    // each canvas sits in a frame-view box whose border is its frame's colour (outside the canvas, so the display
    // window's filter leaves it true)
    if (mode === "side") {
      canvases = frames.map((f, i) => ({ cv: el("canvas", { class: "view pan" + (closeup || marking || lining ? " closeup" : "") }), idx: i }));
      canvases.forEach(c => { c.wrap = el("figure", { class: "frame-view" }, c.cv); });
      body = el("div", { class: "pairs" }, canvases.map(c => c.wrap));
    } else {
      canvases = [{ cv: el("canvas", { class: "view pan" + (closeup || marking || lining ? " closeup" : "") }), idx: null }];
      canvases[0].wrap = el("div", { class: "frame-view" }, canvases[0].cv);
      body = canvases[0].wrap;
    }
    canvases.forEach(c => { c.layer = overlayLayer(c.cv); attach(c.cv, c.idx); });
    holder.replaceChildren(body);
    requestAnimationFrame(draw);
    if (mode === "flicker") timer = setInterval(() => { if (drawing) return; cur = (cur + 1) % frames.length; draw(); }, period);
    modeButtons.forEach(b => b.classList.toggle("toggled", b.dataset.mode === mode));
    frameRow.style.display = mode === "single" && frames.length > 1 ? "" : "none";
    flickerBar.style.display = mode === "flicker" ? "" : "none";
  }

  const modeButtons = [["flicker", "Flicker"], ["side", "Side by side"], ["single", "One at a time"]]
    .filter(([m]) => frames.length > 1 || m === "single")
    .map(([m, label]) => el("button", { type: "button", "data-mode": m, text: label, onclick: () => { mode = m; build(); } }));
  const frameChips = frames.map((f, i) => {
    const b = el("button", { type: "button", class: "frame-chip", title: `Show ${f.label}`, onclick: () => { cur = i; draw(); } }, imageIcon(), f.label);
    b.style.setProperty("--chip", f.colour);
    paintFrame(b, f.style);
    b.dataset.frame = f.label;
    return b;
  });
  const frameRow = el("div", { class: "bar frames" }, frameChips);
  const showOverlay = overlayToggle(el, frames.some(f => (f.overlay || []).length), () => draw());
  const speed = el("input", { type: "range", min: "150", max: "2000", step: "50", value: String(period) });
  speed.addEventListener("input", () => { period = +speed.value; build(); });
  const flickerBar = el("label", {}, "Frame time", speed);
  const closeBtn = el("button", { type: "button", text: "Close-up: tap a spot" });
  function setCloseup(on) {
    closeup = on;
    closeBtn.classList.toggle("toggled", on);
    canvases.forEach(c => c.cv.classList.toggle("closeup", on));
  }
  closeBtn.addEventListener("click", () => { if (!closeup) { setMarking(false); setLining(false); } setCloseup(!closeup); });
  const markBtn = el("button", { type: "button", text: "Mark wrong seams: tap them" });
  const markCount = el("span", { class: "meta" });
  function crosshair() { canvases.forEach(c => c.cv.classList.toggle("closeup", marking || lining || closeup)); draw(); }
  function setMarking(on) {
    marking = on;
    markBtn.classList.toggle("toggled", on);
    crosshair();
  }
  markBtn.addEventListener("click", () => { if (!marking) { setCloseup(false); setLining(false); } setMarking(!marking); });
  // Cut line: each tap adds a vertex (a drag still pans, two fingers zoom); End line keeps it if it has two points.
  const lineBtn = el("button", { type: "button", text: "Cut line: tap points" });
  const endLine = el("button", { type: "button", text: "End line", onclick: () => finishLine() });
  function finishLine() {
    if (drawing && drawing.points.length >= 2) { lines.push(drawing); added.push(drawing); }
    drawing = null;
    changed();
  }
  function setLining(on) {
    if (!on) finishLine();
    lining = on;
    lineBtn.classList.toggle("toggled", on);
    crosshair();
  }
  lineBtn.addEventListener("click", () => { if (!lining) { setCloseup(false); setMarking(false); } setLining(!lining); });
  const undoBtn = el("button", { type: "button", text: "Undo", onclick: () => {
    if (drawing) { drawing.points.pop(); if (!drawing.points.length) drawing = null; }
    else {
      const last = added.pop();
      if (last) (last.points ? lines : marks).splice((last.points ? lines : marks).indexOf(last), 1);
    }
    changed();
  } });
  const clearMarks = el("button", { type: "button", text: "Clear marks and lines", onclick: () => {
    marks.length = 0; lines.length = 0; added.length = 0; drawing = null; changed();
  } });
  // A frame's tile table, or null without tile_centres. Neighbours: tile boxes that overlap, else centres within
  // 1.5x the median nearest-neighbour spacing (a tile pitch).
  function table(f) {
    if (!f.tile_centres) return null;
    if (tables.has(f.label)) return tables.get(f.label);
    const ids = Object.keys(f.tile_centres), c = ids.map(i => f.tile_centres[i]), n = ids.length;
    const d = (i, j) => Math.hypot(c[i][0] - c[j][0], c[i][1] - c[j][1]);
    const boxes = f.tile_boxes && ids.every(i => f.tile_boxes[i]) ? ids.map(i => f.tile_boxes[i]) : null;
    let near = Infinity;
    if (!boxes) {
      const nn = c.map((_, i) => Math.min(...c.map((__, j) => (i === j ? Infinity : d(i, j))))).sort((a, b) => a - b);
      near = 1.5 * (nn[Math.floor(nn.length / 2)] || 0);
    }
    const pairs = [];
    for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
      const hit = boxes ? boxes[i][0] < boxes[j][2] && boxes[j][0] < boxes[i][2] && boxes[i][1] < boxes[j][3] && boxes[j][1] < boxes[i][3]
        : d(i, j) <= near;
      if (hit) pairs.push([i, j]);
    }
    const t = { ids, c, pairs };
    tables.set(f.label, t);
    return t;
  }
  const tileId = s => (/^\d+$/.test(s) ? Number(s) : s);
  const frameOf = label => frames.find(f => f.label === label);
  // orientation of c against the directed line a -> b ([y, x] points); the sign says which side
  const side = (a, b, c) => (b[1] - a[1]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[1] - a[1]);
  function nearestTiles(t, pt) {
    return t.c.map((c, i) => [Math.hypot(c[0] - pt[0], c[1] - pt[1]), i]).sort((a, b) => a[0] - b[0]).slice(0, 2).map(([, i]) => i);
  }
  function crossings(t, pts) {   // [i, j, crossing point] for each neighbour pair whose centre segment crosses the line
    const out = [];
    for (const [i, j] of t.pairs) {
      const p = t.c[i], q = t.c[j];
      for (let k = 1; k < pts.length; k++) {
        const r = pts[k - 1], s = pts[k], sp = side(r, s, p), sq = side(r, s, q);
        if (sp * sq < 0 && side(p, q, r) * side(p, q, s) <= 0) {
          const u = sp / (sp - sq);
          out.push([i, j, [Math.round(p[0] + u * (q[0] - p[0])), Math.round(p[1] + u * (q[1] - p[1]))]]);
          break;
        }
      }
    }
    return out;
  }
  // what an answer carries: the marks and finished lines (a line still being drawn counts once it has two points),
  // each resolved to tile joins where the frame has tile centres, and cuts, the union of those joins
  function cuts() {
    const all = drawing && drawing.points.length >= 2 ? [...lines, drawing] : lines;
    const seen = new Map();
    const add = (t, i, j, point, frame) => {
      const pair = [tileId(t.ids[i]), tileId(t.ids[j])].sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
      const key = frame + "|" + pair.join("-");
      if (!seen.has(key)) seen.set(key, { tiles: pair, point, frame });
      return pair;
    };
    const outMarks = marks.map(m => {
      const t = table(frameOf(m.frame) || {});
      if (!t || t.ids.length < 2) return { point: m.point.slice(), frame: m.frame };
      const [i, j] = nearestTiles(t, m.point);
      return { point: m.point.slice(), frame: m.frame, tiles: add(t, i, j, m.point.slice(), m.frame) };
    });
    const outLines = all.map(l => {
      const ln = { points: l.points.map(p => p.slice()), frame: l.frame };
      const t = table(frameOf(l.frame) || {});
      if (t) ln.joins = crossings(t, l.points).map(([i, j, pt]) => add(t, i, j, pt, l.frame));
      return ln;
    });
    return { marks: outMarks, lines: outLines, cuts: [...seen.values()] };
  }
  function changed() {
    const n = lines.length + (drawing && drawing.points.length >= 2 ? 1 : 0);
    markCount.textContent = marks.length || n || drawing
      ? ` ${marks.length} mark${marks.length === 1 ? "" : "s"}, ${n} line${n === 1 ? "" : "s"}${drawing ? ` (drawing: ${drawing.points.length} point${drawing.points.length === 1 ? "" : "s"})` : ""}` : "";
    endLine.disabled = !drawing;
    undoBtn.disabled = !drawing && !added.length;
    const cutBtn = answerBar.querySelector('button[data-choice="cut"]');
    if (cutBtn) cutBtn.disabled = !marks.length && !n;
    draw();
  }

  // Candidate questions (choices given) get the tile-placement answers; plain approvals keep approve/reject.
  const candidates = (p.choices || []).length > 0;
  const placeBox = el("div");
  const choices = [...(p.choices || []),
    ...(candidates ? [
      { value: "mismerge", label: "Mis-merge: partly right in each", detail: "The tiles underneath are mis-merged. Mark the wrong seams first (optional)." },
      { value: "more", label: "Show more candidates", detail: "These aren't enough to decide." },
      { value: "none fits", label: p.place ? "None fits: place it myself" : "None fits", detail: p.place ? "Opens the tile on its neighbours to drag into place." : "" },
    ] : []),
    { value: "cut", label: "Cut at marks and redo", detail: "Cut the mosaic at the marked seams and along the lines, then repair the pieces again." },
    { value: "approve", label: "Approve" }, { value: "reject", label: "Reject" }, { value: "needs work", label: "Needs work…" }]
    .filter(c => !candidates || !["approve", "reject"].includes(c.value))
    // payload.answers names the built-in answers to show (the question's own choices always show), so a "where to
    // cut" question can leave out a bare Approve (q000708).
    .filter(c => !p.answers || (p.choices || []).some(x => x.value === c.value) || p.answers.includes(c.value));
  const chosen = ctx.latest && ctx.latest.answer;

  // Mis-merge (James, 2026-12-02, item 101): when the question lists its seams, each marked seam opens a placement
  // of its two tiles in turn; the answer carries the marks and his placements, from which the agent re-translates.
  function seamFor(m) {
    let best = null, bestD = Infinity;
    for (const s of p.seams || []) {
      if (s.frame && s.frame !== m.frame) continue;
      const d = Math.hypot(s.point[0] - m.point[0], s.point[1] - m.point[1]);
      if (d < bestD) { best = s; bestD = d; }
    }
    return best;
  }
  async function mismerge() {
    const seams = [...new Set(marks.map(seamFor).filter(Boolean))];
    if (!seams.length) return ctx.answer("mismerge", { marks: cuts().marks });
    const overlap = await import("./image_overlap.js");
    const placements = [];
    for (const [i, s] of seams.entries()) {
      const result = await new Promise(resolve => {
        const seamCtx = { ...ctx, embedded: true, latest: null, answer: async (value, data) => { resolve({ value, data }); return { status: "open" }; } };
        overlap.view({ ...q, payload: { allow: ["translate"], a: s.a, b: s.b, ...(s.start ? { start: s.start } : {}) } }, seamCtx)
          .then(v => {
            placeBox.replaceChildren(el("h3", { text: `Place the tiles of seam ${s.label} (${i + 1} of ${seams.length})` }), v);
            placeBox.scrollIntoView({ behavior: "smooth" });
          });
      });
      placements.push({ seam: s.label, answer: result.value, ...(result.data || {}) });
    }
    placeBox.replaceChildren(el("p", { class: "meta", text: `${placements.length} seams placed; saving…` }));
    const r = await ctx.answer("mismerge", { marks: cuts().marks, placements });
    placeBox.replaceChildren();
    return r;
  }

  async function choose(value) {
    if (value === "mismerge") return mismerge();
    if (value === "cut") return ctx.answer("cut", cuts());
    if (value === "needs work") {
      const c = cuts();
      return ctx.answer(value, c.marks.length || c.lines.length ? c : undefined);
    }
    if (value === "none fits" && p.place) {
      const overlap = await import("./image_overlap.js");
      placeBox.replaceChildren(el("h3", { text: "Place the tile yourself" }),
        await overlap.view({ ...q, payload: { allow: ["translate"], ...p.place } },
          // only "Save placement" here; restore his last own placement, never another answer's data
          { ...ctx, embedded: true, latest: chosen === "placed" ? ctx.latest : null }));
      placeBox.scrollIntoView({ behavior: "smooth" });
      return;
    }
    return ctx.answer(value);
  }
  const answerBar = el("div", { class: "options" }, choices.map(c => {
    const b = el("button", {
      type: "button", "data-choice": c.value,
      class: (c.value === "approve" ? "primary " : "") + (chosen === c.value || (c.value === "none fits" && chosen === "placed") ? "chosen" : ""),
      onclick: () => choose(c.value),
    }, el("b", { text: c.label }), c.detail ? el("small", { text: c.detail }) : null);
    // a choice tied to a frame (choices[i].frame, or the one frame label it names) wears that frame's colour
    const fl = (p.choices || []).includes(c) ? choiceFrame(c, colours) : null;
    if (fl) { b.classList.add("framed"); paintFrame(b, colours.get(fl)); b.dataset.frame = fl; }
    return b;
  }));

  // One display window per frame (James, q000170: "Completely white after contrast adjustment. Each section needs its
  // own contrast adjustment"): each frame's Auto window comes from its own image, its row (labelled in the frame's
  // colour) moves only that frame, and a canvas wears the window of the frame it shows, so flicker shows each frame
  // in its own window. In One at a time the shown frame's row stays in view when the rows are folded (3+ frames).
  // The window filters the canvases only, so overlay colours stay true.
  look = lookBar(el, () => frames.flatMap((f, i) => {
    const opts = { style: f.style, pinned: mode === "single" && i === cur };
    const on = canvases.filter(c => (c.idx === null ? cur : c.idx) === i);
    return on.length ? on.map(c => [f.label, c.cv, [f.img], opts]) : [[f.label, null, [f.img], opts]];
  }));
  const out = el("div", {}, el("div", { class: "bar" }, modeButtons, flickerBar, showOverlay), frameRow,
    look, holder,
    el("div", { class: "bar" },
      el("button", { type: "button", text: "Zoom +", onclick: () => zoomAt(1.5, ...centre()) }),
      el("button", { type: "button", text: "Zoom −", onclick: () => zoomAt(1 / 1.5, ...centre()) }),
      el("button", { type: "button", text: "Fit", onclick: () => { v.s = 0; v.cx = W0 / 2; v.cy = H0 / 2; draw(); } }),
      closeBtn),
    el("div", { class: "bar" }, markBtn, lineBtn, endLine, undoBtn, clearMarks, markCount),
    metrics(p.metrics, el), answerBar, placeBox);
  function centre() { const r = canvases[0].cv.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2, canvases[0].cv]; }
  build();
  changed();
  window.addEventListener("resize", draw);
  return out;
}

// a small picture icon (a frame with a hill and a sun), so frame chips read as images, not actions
function imageIcon() {
  const SVG = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  for (const [tag, attrs] of [["rect", { x: 2, y: 4, width: 20, height: 16, rx: 2, fill: "none", stroke: "currentColor", "stroke-width": 2 }],
    ["circle", { cx: 8, cy: 9, r: 2, fill: "currentColor" }],
    ["path", { d: "M3 19l6-6 4 4 3-3 5 5z", fill: "currentColor" }]]) {
    const n = document.createElementNS(SVG, tag);
    for (const [k, val] of Object.entries(attrs)) n.setAttribute(k, String(val));
    svg.append(n);
  }
  return svg;
}

function metrics(m, el) {
  if (!m) return null;
  let table;
  if (Array.isArray(m)) {
    const cols = [...new Set(m.flatMap(r => Object.keys(r)))];
    table = el("table", {}, el("tr", {}, cols.map(c => el("th", { text: c }))),
      m.map(r => el("tr", {}, cols.map(c => el("td", { text: r[c] == null ? "" : String(r[c]) })))));
  } else {
    table = el("table", {}, Object.entries(m).map(([k, val]) => el("tr", {}, el("th", { text: k }),
      el("td", { text: typeof val === "object" ? JSON.stringify(val) : String(val) }))));
  }
  return el("div", {}, el("h3", { text: "Metrics" }), table);
}

export function card(q, ctx) {
  return ctx.el("div", { class: "muted", text: `${q.payload.frames.length} image(s): ${q.payload.frames.map(f => f.label).join(", ")}` });
}
