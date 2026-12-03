import { lookBar } from "../look.js";
import { undoStack } from "../undo.js";
// layout_merge: move the layout's rigid fragments (pieces) relative to each other (James, 2026-12-02: when a tile fits
// partly in each candidate place, the merge of the tiles underneath is wrong; fix that instead of choosing a place).
// All pieces share one frame (schema/types/layout_merge.json): full-res px [y, x]; a piece's image origin sits at its
// start, or at a version's offset. The selected piece is green, the others magenta, added together: where they match
// the overlap is grey, any offset shows as magenta and green fringes (the image_overlap convention).
const MAGENTA = "#ff00ff", GREEN = "#00ff00";
const tintCache = new Map();

// Object URL of img multiplied by colour, keeping its transparency (a piece is transparent outside its tiles).
function tintUrl(img, colour) {
  const key = img.src + "|" + colour;
  if (!tintCache.has(key)) {
    tintCache.set(key, new Promise(resolve => {
      const c = document.createElement("canvas");
      c.width = img.naturalWidth; c.height = img.naturalHeight;
      const g = c.getContext("2d");
      g.drawImage(img, 0, 0);
      g.globalCompositeOperation = "multiply";
      g.fillStyle = colour; g.fillRect(0, 0, c.width, c.height);
      g.globalCompositeOperation = "destination-in";
      g.drawImage(img, 0, 0);
      // A linked image from another host taints the canvas (no read-back): show it untinted then.
      try { c.toBlob(b => resolve(b ? URL.createObjectURL(b) : img.src), "image/png"); } catch { resolve(img.src); }
    }));
  }
  return tintCache.get(key);
}

const round = p => p.map(Math.round);

export async function view(q, ctx) {
  const { el } = ctx;
  const p = q.payload;
  const versions = p.versions || [];
  const imgs = await Promise.all(p.pieces.map(pc => ctx.loadImage(ctx.imageUrl(pc.image))));
  const pieces = p.pieces.map((pc, i) => ({ ...pc, img: imgs[i], h: imgs[i].naturalHeight * pc.ds, w: imgs[i].naturalWidth * pc.ds,
    hiresState: null }));
  const byLabel = new Map(pieces.map(pc => [pc.label, pc]));
  const startOf = (pc, v) => ((v && v.offsets[pc.label]) || pc.start).slice();
  const prev = ctx.latest && ctx.latest.answer === "placed" ? ctx.latest.data : null;
  let from = prev ? prev.from || null : null;
  const pos = new Map(pieces.map(pc => [pc.label, prev && prev.pieces[pc.label] ? prev.pieces[pc.label].slice() : startOf(pc)]));
  const base = () => new Map(pieces.map(pc => [pc.label, startOf(pc, versions.find(v => v.label === from))]));

  // World bounds: every piece at the start, at every version and where the saved answer put it, plus a margin.
  let y0 = Infinity, x0 = Infinity, y1 = -Infinity, x1 = -Infinity;
  const grow = (pc, o) => { y0 = Math.min(y0, o[0]); x0 = Math.min(x0, o[1]); y1 = Math.max(y1, o[0] + pc.h); x1 = Math.max(x1, o[1] + pc.w); };
  for (const pc of pieces) { grow(pc, pc.start); versions.forEach(v => grow(pc, startOf(pc, v))); grow(pc, pos.get(pc.label)); }
  const margin = 0.5 * Math.max(...pieces.map(pc => Math.max(pc.h, pc.w)));
  y0 -= margin; x0 -= margin; y1 += margin; x1 += margin;

  const out = el("div");
  if (versions.length) out.append(versionsView(q, ctx, pieces, versions, { y0, x0, y1, x1 }));

  const movable = pieces.filter(pc => !pc.fixed);
  let selected = movable.length ? movable[0].label : null;
  let colour = true, z = 0;
  const stage = el("div", { class: "stage" });
  const world = el("div", { class: "world" });
  const focusBox = p.focus ? el("div", { class: "focus", title: p.focus.label || "" }) : null;
  // Removed pieces (James, 2026-12-02, q000552: "a way to remove unplaceable/damaged tiles entirely ... a red x
  // over the tile"): toggled per piece, drawn with a red X, saved in the answer's `removed`.
  const removed = new Set(prev && prev.removed ? prev.removed : []);
  // Multi-select and groups (James, 2026-12-02: "multi-select images ... and group them so they move as one (or lock
  // in place if I merge to the largest mosaic that is fixed in space)"). Ctrl/Shift-click (or Multi-select on a
  // phone) adds a piece to the selection; everything selected moves together. Group selected keeps them together; a
  // group holding a fixed piece is locked in place. Groups are saved in the answer's `groups`.
  const multi = new Set();
  let multiMode = false;
  const groupOf = new Map();
  for (const g of (prev && prev.groups) || []) { const members = g.filter(l => byLabel.has(l)); members.forEach(l => groupOf.set(l, members)); }
  const members = label => groupOf.get(label) || [label];
  const selSet = () => new Set([selected, ...multi].filter(Boolean).flatMap(members));
  const locked = set => [...set].some(l => byLabel.get(l).fixed);
  // Ctrl+Z / Ctrl+Y over moves, groups and removals (not selection).
  const undo = undoStack(
    () => ({ pos: [...pos].map(([k, o]) => [k, o.slice()]), removed: [...removed], groups: [...new Set(groupOf.values())].map(g => g.slice()) }),
    st => {
      st.pos.forEach(([k, o]) => pos.set(k, o.slice()));
      removed.clear(); st.removed.forEach(l => removed.add(l));
      groupOf.clear(); st.groups.forEach(g => g.forEach(l => groupOf.set(l, g)));
      paint(); layout();
    },
    () => box.isConnected);
  const SVG = "http://www.w3.org/2000/svg";
  for (const pc of pieces) {
    pc.el = el("img", { class: pc.fixed ? "fixed" : "piece", src: pc.img.src, alt: pc.label, draggable: "false", "data-piece": pc.label });
    pc.cur = pc.img;
    pc.x = document.createElementNS(SVG, "svg");
    pc.x.setAttribute("class", "removed-x");
    pc.x.setAttribute("viewBox", "0 0 100 100");
    pc.x.setAttribute("preserveAspectRatio", "none");
    for (const [a, b, c, d] of [[4, 4, 96, 96], [96, 4, 4, 96]]) {
      const line = document.createElementNS(SVG, "line");
      Object.entries({ x1: a, y1: b, x2: c, y2: d }).forEach(([k, v]) => line.setAttribute(k, v));
      pc.x.append(line);
    }
    world.append(pc.el, pc.x);
  }
  if (focusBox) world.append(focusBox);
  stage.append(world);
  const readout = el("span", { class: "readout" });

  async function paint() {
    const want = colour;
    const sel = selSet();
    const srcs = await Promise.all(pieces.map(pc => (colour ? tintUrl(pc.cur, sel.has(pc.label) ? GREEN : MAGENTA) : Promise.resolve(pc.cur.src))));
    if (want !== colour) return;
    pieces.forEach((pc, i) => {
      pc.el.src = srcs[i];
      pc.el.style.mixBlendMode = colour ? "screen" : "";
      pc.el.classList.toggle("sel", sel.has(pc.label));
      const g = groupOf.get(pc.label);
      pc.el.classList.toggle("grouped", !!g && !locked(g));
      pc.el.classList.toggle("locked", !!g && locked(g));
      // The selected pieces on top so they can always be grabbed (a fixed body stays underneath).
      pc.el.style.zIndex = sel.has(pc.label) && !pc.fixed ? "2" : "1";
    });
    pieceButtons.forEach(b => b.classList.toggle("toggled", sel.has(b.dataset.piece)));
  }
  const dpr = () => window.devicePixelRatio || 1;
  function layout() {
    world.style.width = (x1 - x0) * z + "px";
    world.style.height = (y1 - y0) * z + "px";
    for (const pc of pieces) {
      const [py, px] = pos.get(pc.label);
      const box = { left: (px - x0) * z + "px", top: (py - y0) * z + "px", width: pc.w * z + "px", height: pc.h * z + "px" };
      Object.assign(pc.el.style, box);
      Object.assign(pc.x.style, box, { display: removed.has(pc.label) ? "block" : "none" });
      // Swap in the finer image once the piece is drawn larger than the normal image's own pixels.
      if (pc.hires && !pc.hiresState && pc.w * z * dpr() > pc.img.naturalWidth * 0.75) {
        pc.hiresState = "loading";
        ctx.loadImage(ctx.imageUrl(pc.hires.image)).then(h => { pc.cur = h; pc.hiresState = "yes"; paint(); }).catch(() => { pc.hiresState = "none"; });
      }
    }
    if (focusBox) {
      const r = 300;  // a ring of ~half a ds16 tile around the point, in full-res px
      Object.assign(focusBox.style, { left: (p.focus.point[1] - r - x0) * z + "px", top: (p.focus.point[0] - r - y0) * z + "px",
        width: 2 * r * z + "px", height: 2 * r * z + "px" });
    }
    const moved = movedLabels();
    const sel = [...selSet()];
    const groups = [...new Set(groupOf.values())];
    readout.textContent = (selected
      ? (sel.length > 1 ? `selected ${sel.join(", ")}${locked(sel) ? " (locked: holds a fixed piece)" : ""}; ` : "") +
        `${selected} at y ${Math.round(pos.get(selected)[0])}, x ${Math.round(pos.get(selected)[1])} full-res px` +
        (moved.length ? ` · moved: ${moved.join(", ")}` : "")
      : "all pieces are fixed") + (removed.size ? ` · removed: ${[...removed].join(", ")}` : "") +
      (groups.length ? ` · groups: ${groups.map(g => "[" + g.join(", ") + (locked(g) ? ", locked" : "") + "]").join(" ")}` : "");
    const allRemoved = sel.length > 0 && sel.every(l => removed.has(l));
    removeBtn.classList.toggle("toggled", allRemoved);
    removeBtn.textContent = allRemoved ? "Keep selected" : "Remove selected";
    groupBtn.disabled = sel.length < 2 && !groupOf.has(selected);
    groupBtn.textContent = groupOf.has(selected) && sel.every(l => groupOf.get(l) === groupOf.get(selected)) ? "Ungroup" : "Group selected";
    multiBtn.classList.toggle("toggled", multiMode);
  }
  function movedLabels() {
    const b = base();
    return pieces.filter(pc => round(pos.get(pc.label)).join() !== round(b.get(pc.label)).join()).map(pc => pc.label);
  }
  function centreOn(fy, fx) {
    stage.scrollLeft = (fx - x0) * z - stage.clientWidth / 2;
    stage.scrollTop = (fy - y0) * z - stage.clientHeight / 2;
  }
  // Fit every piece at its current place on the stage.
  function fit() {
    let a = Infinity, b = Infinity, c = -Infinity, d = -Infinity;
    for (const pc of pieces) { const [py, px] = pos.get(pc.label); a = Math.min(a, py); b = Math.min(b, px); c = Math.max(c, py + pc.h); d = Math.max(d, px + pc.w); }
    z = 0.95 * Math.min((stage.clientWidth || 600) / (d - b), (stage.clientHeight || 400) / (c - a));
    layout(); centreOn((a + c) / 2, (b + d) / 2);
  }
  function setZoom(nz) {
    const cx = (stage.scrollLeft + stage.clientWidth / 2) / z + x0, cy = (stage.scrollTop + stage.clientHeight / 2) / z + y0;
    z = nz; layout(); centreOn(cy, cx);
  }
  function select(label) { selected = label; multi.clear(); paint(); layout(); }
  // Add or take a piece out of the selection (Ctrl/Shift-click, or any tap in Multi-select mode).
  function toggleSel(label) {
    if (!selected) selected = label;
    else if (label === selected || multi.has(label)) {
      multi.delete(label);
      if (label === selected) { const rest = [...multi]; selected = rest.length ? rest[0] : null; multi.delete(selected); }
    } else multi.add(label);
    paint(); layout();
  }

  // Middle button (James, 2026-12-02): drag pans the whole view, the frames and everything in them together.
  let pan = null;
  stage.addEventListener("pointerdown", e => {
    if (e.button !== 1) return;
    e.preventDefault(); e.stopPropagation();
    stage.setPointerCapture(e.pointerId);
    pan = { id: e.pointerId, x: e.clientX, y: e.clientY, left: stage.scrollLeft, top: stage.scrollTop };
  }, true);
  stage.addEventListener("pointermove", e => {
    if (!pan || e.pointerId !== pan.id) return;
    stage.scrollLeft = pan.left - (e.clientX - pan.x);
    stage.scrollTop = pan.top - (e.clientY - pan.y);
  });
  const endPan = e => { if (pan && e.pointerId === pan.id) pan = null; };
  stage.addEventListener("pointerup", endPan);
  stage.addEventListener("pointercancel", endPan);
  stage.addEventListener("mousedown", e => { if (e.button === 1) e.preventDefault(); });  // no autoscroll cursor

  // Wheel (James, 2026-12-02): over an image it zooms about the cursor; anywhere else on the stage it scrolls the
  // page, never the stage itself (pan the stage by its scrollbars or touch).
  stage.addEventListener("wheel", e => {
    e.preventDefault();
    if (e.target.tagName !== "IMG") { window.scrollBy(0, e.deltaY); return; }
    const r = stage.getBoundingClientRect();
    const fx = (stage.scrollLeft + e.clientX - r.left) / z + x0, fy = (stage.scrollTop + e.clientY - r.top) / z + y0;
    z *= Math.exp(-e.deltaY / 400);
    layout();
    stage.scrollLeft = (fx - x0) * z - (e.clientX - r.left);
    stage.scrollTop = (fy - y0) * z - (e.clientY - r.top);
  }, { passive: false });


  // Drag: a press picks the piece with the nearest tile centre (nearestPiece); if it is selected, the selection moves,
  // otherwise that piece is selected and moves. A press nearest a fixed piece's tile pans instead.
  let drag = null;
  function worldPoint(e) {
    const r = world.getBoundingClientRect();
    return [(e.clientY - r.top) / z + y0, (e.clientX - r.left) / z + x0];
  }
  // The piece whose tile centre is nearest the click, whatever lies on top (James, 2026-12-02: "selection ... based
  // on which tile the click is closest to the center of, even if it is obstructed"). Tile centres come from the
  // payload (tile_centres, full-res offsets from the piece origin); a piece without them counts its box centre.
  function nearestPiece([wy, wx]) {
    let best = null, bestD = Infinity;
    for (const pc of pieces) {
      const [py, px] = pos.get(pc.label);
      for (const [cy, cx] of pc.tile_centres || [[pc.h / 2, pc.w / 2]]) {
        const d = (py + cy - wy) ** 2 + (px + cx - wx) ** 2;
        if (d < bestD) { bestD = d; best = pc; }
      }
    }
    return best;
  }
  for (const pc of pieces) {
    pc.el.addEventListener("pointerdown", e => {
      if (e.button !== 0) return;
      const hit = nearestPiece(worldPoint(e));
      if (!hit) return;
      if (e.ctrlKey || e.metaKey || e.shiftKey || multiMode) {
        // Fixed pieces can be added too, to lock a group onto the fixed body.
        e.preventDefault(); toggleSel(hit.label);
        return;
      }
      let set = selSet();
      if (!set.has(hit.label)) {
        if (hit.fixed) return;  // nearest tile is the fixed body's: let the stage pan
        select(hit.label);
        set = selSet();
      }
      if (locked(set)) return;  // grouped onto a fixed piece: it stays put
      e.preventDefault();
      pc.el.setPointerCapture(e.pointerId);
      drag = { id: e.pointerId, x: e.clientX, y: e.clientY, at: new Map([...set].map(l => [l, pos.get(l).slice()])), pushed: false };
    });
    pc.el.addEventListener("pointermove", e => {
      if (!drag || e.pointerId !== drag.id) return;
      const dy = (e.clientY - drag.y) / z, dx = (e.clientX - drag.x) / z;
      if (!drag.pushed) { undo.push(); drag.pushed = true; }  // one undo step per drag
      drag.at.forEach((o, l) => pos.set(l, [o[0] + dy, o[1] + dx]));
      layout();
    });
    const end = e => { if (drag && e.pointerId === drag.id) drag = null; };
    pc.el.addEventListener("pointerup", end);
    pc.el.addEventListener("pointercancel", end);
  }
  function nudge(dy, dx) {
    const set = selSet();
    if (!set.size || locked(set)) return;
    const step = Math.max(1, Math.round(2 / z));
    undo.push();
    set.forEach(l => { const o = pos.get(l); pos.set(l, [o[0] + dy * step, o[1] + dx * step]); });
    layout();
  }
  stage.tabIndex = 0;
  stage.addEventListener("keydown", e => {
    const k = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[e.key];
    if (k) { e.preventDefault(); nudge(k[0] * (e.shiftKey ? 10 : 1), k[1] * (e.shiftKey ? 10 : 1)); }
  });

  const pieceButtons = pieces.map(pc => el("button", {
    type: "button", "data-piece": pc.label,
    text: pc.label + (pc.tiles ? ` (${pc.tiles.length} tile${pc.tiles.length === 1 ? "" : "s"})` : "") + (pc.fixed ? ", fixed" : ""),
    onclick: e => (e.ctrlKey || e.metaKey || e.shiftKey || multiMode || pc.fixed ? toggleSel(pc.label) : select(pc.label)),
  }));
  const multiBtn = el("button", { type: "button", text: "Multi-select",
    title: "Taps add or remove pieces from the selection (same as Ctrl- or Shift-click)",
    onclick: () => { multiMode = !multiMode; layout(); } });
  const groupBtn = el("button", { type: "button", text: "Group selected",
    title: "Selected pieces move as one from now on; a group with a fixed piece is locked in place",
    onclick: () => {
      const sel = [...selSet()];
      undo.push();
      if (groupOf.has(selected) && sel.every(l => groupOf.get(l) === groupOf.get(selected))) sel.forEach(l => groupOf.delete(l));
      else if (sel.length > 1) sel.forEach(l => groupOf.set(l, sel));
      paint(); layout();
    } });
  const colourBtn = el("button", { type: "button", class: "toggled", text: "Colour overlay",
    title: "Selected piece green, the others magenta: matching detail turns grey, offsets show coloured fringes" });
  colourBtn.addEventListener("click", () => { colour = !colour; colourBtn.classList.toggle("toggled", colour); paint(); });
  const removeBtn = el("button", { type: "button", class: "danger", text: "Remove selected",
    title: "Leave the selected piece's tiles out of the mosaic (damaged or unplaceable); press again to keep it",
    onclick: () => {
      const sel = [...selSet()];
      if (!sel.length) return;
      const keep = sel.every(l => removed.has(l));
      undo.push();
      sel.forEach(l => (keep ? removed.delete(l) : removed.add(l)));
      layout();
    } });
  const hide = el("button", { type: "button", text: "Hold: hide selected", title: "Hides the selected piece only while held, to see what is under it; it removes nothing" });
  const show = vis => selSet().forEach(l => { byLabel.get(l).el.style.visibility = vis ? "visible" : "hidden"; });
  hide.addEventListener("pointerdown", () => show(false));
  ["pointerup", "pointerleave", "pointercancel"].forEach(ev => hide.addEventListener(ev, () => show(true)));
  const nudgePad = el("div", { class: "nudge" },
    el("span"), el("button", { type: "button", text: "↑", onclick: () => nudge(-1, 0) }), el("span"),
    el("button", { type: "button", text: "←", onclick: () => nudge(0, -1) }), el("span"),
    el("button", { type: "button", text: "→", onclick: () => nudge(0, 1) }),
    el("span"), el("button", { type: "button", text: "↓", onclick: () => nudge(1, 0) }), el("span"));
  const startFrom = versions.length ? el("select", {}, el("option", { value: "", text: "Start from: question start" }),
    versions.map(v => el("option", { value: v.label, text: `Start from: ${v.label}` }))) : null;
  if (startFrom) {
    startFrom.value = from || "";
    startFrom.addEventListener("change", () => { undo.push(); from = startFrom.value || null; base().forEach((o, k) => pos.set(k, o)); layout(); });
  }
  const resetBtn = el("button", { type: "button", text: "Reset", onclick: () => { undo.push(); base().forEach((o, k) => pos.set(k, o)); layout(); } });
  const chosen = ctx.latest && ctx.latest.answer;
  const fullBtn = el("button", { type: "button", text: "Full screen" });
  const box = el("div", { class: "placement" },
    el("h3", { text: "Move the fragments until the tissue lines up (selected green, others magenta)" }), stage,
    el("div", { class: "bar" }, readout), lookBar(el, () => [world]),
    el("div", { class: "bar pieces" }, el("span", { class: "muted", text: "Piece:" }), pieceButtons),
    el("div", { class: "bar" }, colourBtn, multiBtn, groupBtn, hide, removeBtn,
      el("button", { type: "button", text: "Zoom +", onclick: () => setZoom(z * 1.5) }),
      el("button", { type: "button", text: "Zoom −", onclick: () => setZoom(z / 1.5) }),
      el("button", { type: "button", text: "Fit", onclick: fit }), fullBtn, startFrom, resetBtn, ...undo.buttons(el), nudgePad),
    el("div", { class: "bar" },
      el("button", { type: "button", class: "primary" + (chosen === "placed" ? " chosen" : ""), "data-choice": "placed", text: "Save layout",
        onclick: () => {
          const all = {};
          pos.forEach((o, k) => { all[k] = round(o); });
          return ctx.answer("placed", { pieces: all, moved: movedLabels(), from, precision: +(1 / z).toFixed(2), removed: [...removed], groups: [...new Set(groupOf.values())] });
        } }),
      el("button", { type: "button", "data-choice": "unsure", class: chosen === "unsure" ? "chosen" : null, text: "Unsure…", title: "Saves where the pieces are now too, so the agent (or your note) can refer to it",
        onclick: () => {
          const all = {};
          pos.forEach((o, k) => { all[k] = round(o); });
          return ctx.answer("unsure", { pieces: all, moved: movedLabels(), from, precision: +(1 / z).toFixed(2), removed: [...removed], groups: [...new Set(groupOf.values())] });
        } })));
  // Full screen as in image_overlap: the Fullscreen API, or a fixed overlay where it is missing (iPhone Safari).
  const isFull = () => document.fullscreenElement === box || box.classList.contains("overlay");
  const refit = () => requestAnimationFrame(() => { fullBtn.textContent = isFull() ? "Exit full screen" : "Full screen"; fit(); });
  fullBtn.addEventListener("click", () => {
    if (isFull()) {
      if (document.fullscreenElement) document.exitFullscreen(); else { box.classList.remove("overlay"); refit(); }
    } else if (box.requestFullscreen) box.requestFullscreen().catch(() => { box.classList.add("overlay"); refit(); });
    else { box.classList.add("overlay"); refit(); }
  });
  document.addEventListener("fullscreenchange", refit);
  paint();
  requestAnimationFrame(fit);
  out.append(box);
  return out;
}

// ---- versions: flicker the whole layout between versions, or one view per version -------------------------------
function drawLayout(canvas, pieces, offsets, reg, label, maxPx, focus) {
  const k = (maxPx || 1000) / Math.max(reg.x1 - reg.x0, reg.y1 - reg.y0);
  canvas.width = Math.round((reg.x1 - reg.x0) * k);
  canvas.height = Math.round((reg.y1 - reg.y0) * k);
  const g = canvas.getContext("2d");
  g.fillStyle = "#000"; g.fillRect(0, 0, canvas.width, canvas.height);
  for (const pc of pieces) {
    const [py, px] = offsets(pc);
    g.drawImage(pc.img, (px - reg.x0) * k, (py - reg.y0) * k, pc.w * k, pc.h * k);
  }
  if (focus) {
    g.lineWidth = 3; g.strokeStyle = "#ffeb3b";
    g.beginPath(); g.arc((focus.point[1] - reg.x0) * k, (focus.point[0] - reg.y0) * k, 300 * k, 0, 2 * Math.PI); g.stroke();
  }
  if (label) {
    g.font = "bold 28px system-ui, sans-serif";
    g.fillStyle = "rgba(0,0,0,.6)"; g.fillRect(8, 8, g.measureText(label).width + 16, 40);
    g.fillStyle = "#ffeb3b"; g.fillText(label, 16, 38);
  }
}

function canvasPx(holder, n) {
  const w = (holder.clientWidth || 1000) * (window.devicePixelRatio || 1) / (n && holder.clientWidth > 600 ? Math.min(n, 2) : 1);
  return Math.max(1000, Math.min(2400, Math.round(w)));
}

function versionsView(q, ctx, pieces, versions, reg) {
  const { el } = ctx;
  const focus = q.payload.focus;
  let show = "flicker", i = 0, timer = null, period = 700;
  const at = v => pc => (v.offsets[pc.label] || pc.start);
  const holder = el("div");
  function build() {
    clearInterval(timer); timer = null;
    if (show === "flicker") {
      const cv = el("canvas", { class: "view" });
      const draw = () => drawLayout(cv, pieces, at(versions[i]), reg, versions[i].label, canvasPx(holder), focus);
      draw();
      if (versions.length > 1) timer = setInterval(() => { i = (i + 1) % versions.length; draw(); }, period);
      holder.replaceChildren(cv);
    } else {
      holder.replaceChildren(el("div", { class: "pairs" }, versions.map(v => {
        const cv = el("canvas", { class: "view" });
        drawLayout(cv, pieces, at(v), reg, v.label, canvasPx(holder, versions.length), focus);
        return el("figure", {}, cv, el("figcaption", { text: v.label }));
      })));
    }
    showButtons.forEach(b => b.classList.toggle("toggled", b.dataset.show === show));
  }
  const showButtons = [["flicker", "Flicker"], ["pair", "One view per version"]].map(([s, label]) =>
    el("button", { type: "button", "data-show": s, text: label, onclick: () => { show = s; build(); } }));
  const speed = el("input", { type: "range", min: "150", max: "2000", step: "50", value: String(period) });
  speed.addEventListener("input", () => { period = +speed.value; build(); });
  const latest = ctx.latest;
  const pick = versions.map(v => el("button", {
    type: "button", "data-choice": "version", "data-label": v.label,
    class: latest && latest.answer === "version" && latest.data.label === v.label ? "chosen" : null,
    text: `${v.label} is right`, onclick: () => ctx.answer("version", { label: v.label }),
  }));
  const box = el("div", {}, el("h3", { text: `Versions (${versions.map(v => v.label).join(", ")})` }),
    el("div", { class: "bar" }, showButtons, el("label", {}, "Frame time", speed)), lookBar(el, () => [holder]), holder, el("div", { class: "bar" }, pick));
  build();
  return box;
}

export function card(q, ctx) {
  const p = q.payload, v = (p.versions || []).map(x => x.label);
  const movable = p.pieces.filter(pc => !pc.fixed).length;
  return ctx.el("div", { class: "muted", text: `Fix the merge: ${p.pieces.length} fragments (${movable} movable)${v.length ? `; versions ${v.join(", ")}` : ""}` });
}
