import { lookBar, windowedImage, windowSinks } from "../look.js";
import { undoStack } from "../undo.js";
import { fullscreenToggle } from "../fullscreen.js";
import { TINT_A, TINT_B, TINT_NAME } from "../tint.js";
import { zoomStage } from "../stage.js";
import { frameColours, paintFrame, drawFrameLabel } from "../frames.js";
import { arrowKeys, dragMove, holdButton, keyButton, nudgePad as makeNudgePad, nudgeStep } from "../controls.js";
// layout_merge: move the layout's rigid fragments (pieces) relative to each other (James, 2026-12-02: when a tile fits
// partly in each candidate place, the merge of the tiles underneath is wrong; fix that instead of choosing a place).
// All pieces share one frame (schema/types/layout_merge.json): full-res px [y, x]; a piece's image origin sits at its
// start, or at a version's offset. The selected piece is green, the others magenta, added together: where they match
// the overlap is grey, any offset shows as magenta and green fringes (the image_overlap convention).
// Each version has a colour (frames.js, James 2026-12-03): the versions view's border while it shows, its label on
// the view, its "is right" button and the "Start from" box while it is chosen.
const round = p => p.map(Math.round);

export async function view(q, ctx) {
  const { el } = ctx;
  const p = q.payload;
  const versions = p.versions || [];
  const colours = frameColours(versions.map(v => v.label));
  const imgs = await Promise.all(p.pieces.map(pc => ctx.loadImage(ctx.imageUrl(pc.image))));
  const pieces = p.pieces.map((pc, i) => ({ ...pc, img: imgs[i], h: imgs[i].naturalHeight * pc.ds, w: imgs[i].naturalWidth * pc.ds,
    hiresState: null }));
  const byLabel = new Map(pieces.map(pc => [pc.label, pc]));
  const startOf = (pc, v) => ((v && v.offsets[pc.label]) || pc.start).slice();
  // the layout of the last answer that saved one (placed or unsure), so a note about it still matches
  const prev = ctx.latest && ctx.latest.data && ctx.latest.data.pieces ? ctx.latest.data : null;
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
  if (versions.length) out.append(versionsView(q, ctx, pieces, versions, { y0, x0, y1, x1 }, d => withMarks(d), colours));

  const movable = pieces.filter(pc => !pc.fixed);
  let selected = movable.length ? movable[0].label : null;
  let colour = true, z = 0;
  const stage = el("div", { class: "stage", "data-viewer": "" });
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
  for (const g of (prev && (prev.grouped || prev.groups)) || []) { const members = g.filter(l => byLabel.has(l)); members.forEach(l => groupOf.set(l, members)); }
  const members = label => groupOf.get(label) || [label];
  const selSet = () => new Set([selected, ...multi].filter(Boolean).flatMap(members));
  const locked = set => [...set].some(l => byLabel.get(l).fixed);
  // Bad seams (James, 2026-12-03, q000595: "I can't mark seam problems" here, as he can on image_overlap): in mark
  // mode (button or M) a tap puts a red ring on the piece under it; the ring moves with that piece. Answers carry
  // data.marks [{piece, point [y, x] in the question's start frame (the piece's tiles as given), at [y, x] where it
  // is in the saved layout, tiles: the piece's two tiles nearest the point}].
  const marks = [];  // {piece, local [y, x] from the piece's origin}
  for (const m of (ctx.latest && ctx.latest.data && ctx.latest.data.marks) || []) {
    const pc = m && byLabel.get(m.piece);
    if (pc && Array.isArray(m.point)) marks.push({ piece: m.piece, local: [m.point[0] - pc.start[0], m.point[1] - pc.start[1]] });
  }
  let marking = false;
  const markCount = el("span", { class: "muted" });
  // Ctrl+Z / Ctrl+Y over moves, groups and removals (not selection).
  const undo = undoStack(
    () => ({ pos: [...pos].map(([k, o]) => [k, o.slice()]), removed: [...removed], groups: [...new Set(groupOf.values())].map(g => g.slice()), from,
             marks: marks.map(m => ({ piece: m.piece, local: m.local.slice() })) }),
    st => {
      from = st.from;
      if (startFrom) { startFrom.value = from || ""; paintStart(); }
      st.pos.forEach(([k, o]) => pos.set(k, o.slice()));
      removed.clear(); st.removed.forEach(l => removed.add(l));
      groupOf.clear(); st.groups.forEach(g => g.forEach(l => groupOf.set(l, g)));
      marks.length = 0; st.marks.forEach(m => marks.push({ piece: m.piece, local: m.local.slice() }));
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
  let look = null;   // the display window bar (made with the placement box below)

  // The pieces show grey; with the colour overlay on, each piece's display window filter tints it after windowing
  // (look.js), green when selected and magenta otherwise, so a window never shifts the tint.
  function paint() {
    const sel = selSet();
    pieces.forEach(pc => {
      if (pc.el.getAttribute("src") !== pc.cur.src) pc.el.src = pc.cur.src;
      pc.el.style.mixBlendMode = colour ? "screen" : "";
      pc.el.classList.toggle("sel", sel.has(pc.label));
      const g = groupOf.get(pc.label);
      pc.el.classList.toggle("grouped", !!g && !locked(g));
      pc.el.classList.toggle("locked", !!g && locked(g));
      // The selected pieces on top so they can always be grabbed (a fixed body stays underneath).
      pc.el.style.zIndex = sel.has(pc.label) && !pc.fixed ? "2" : "1";
    });
    pieceButtons.forEach(b => b.classList.toggle("toggled", sel.has(b.dataset.piece)));
    if (look) look.refresh();   // the tints, and the selected pieces' window rows stay in view while folded
  }
  const dpr = () => window.devicePixelRatio || 1;
  const markEls = [];
  function drawMarks() {
    while (markEls.length > marks.length) markEls.pop().remove();
    while (markEls.length < marks.length) { const m = el("div", { class: "seam-mark" }); world.append(m); markEls.push(m); }
    const rr = 12;  // screen px
    marks.forEach((m, i) => {
      const [py, px] = pos.get(m.piece);
      Object.assign(markEls[i].style, { left: (px + m.local[1] - x0) * z - rr + "px", top: (py + m.local[0] - y0) * z - rr + "px",
        width: 2 * rr + "px", height: 2 * rr + "px" });
    });
    markCount.textContent = marks.length ? `${marks.length} bad seam${marks.length === 1 ? "" : "s"} marked` : "";
  }
  function savedMarks() {
    return marks.map(m => {
      const pc = byLabel.get(m.piece), [py, px] = pos.get(m.piece);
      const out = { piece: m.piece, point: [Math.round(pc.start[0] + m.local[0]), Math.round(pc.start[1] + m.local[1])],
        at: [Math.round(py + m.local[0]), Math.round(px + m.local[1])] };
      if (pc.tiles && pc.tile_centres && pc.tiles.length === pc.tile_centres.length) {
        out.tiles = pc.tile_centres.map((c, i) => [Math.hypot(c[0] - m.local[0], c[1] - m.local[1]), pc.tiles[i]])
          .sort((a, b) => a[0] - b[0]).slice(0, 2).map(([, t]) => t);
      }
      return out;
    });
  }
  const withMarks = data => (marks.length ? { ...data, marks: savedMarks() } : data);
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
    drawMarks();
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
      : (pieces.every(pc => pc.fixed) ? "all pieces are fixed" : "nothing selected: click a piece")) + (removed.size ? ` · removed: ${[...removed].join(", ")}` : "") +
      (groups.length ? ` · groups: ${groups.map(g => "[" + g.join(", ") + (locked(g) ? ", locked" : "") + "]").join(" ")}` : "") +
      (moved.length ? ` · aligned (saved as groups): ${savedGroups().map(g => "[" + g.join(", ") + "]").join(" ") || "none"}` : "");
    const allRemoved = sel.length > 0 && sel.every(l => removed.has(l));
    removeBtn.classList.toggle("toggled", allRemoved);
    removeBtn.textContent = allRemoved ? "Keep selected" : "Remove selected";
    groupBtn.disabled = sel.length < 2 && !groupOf.has(selected);
    groupBtn.textContent = groupOf.has(selected) && sel.every(l => groupOf.get(l) === groupOf.get(selected)) ? "Ungroup (G)" : "Group selected (G)";
    multiBtn.classList.toggle("toggled", multiMode);
  }
  function movedLabels() {
    const b = base();
    return pieces.filter(pc => round(pos.get(pc.label)).join() !== round(b.get(pc.label)).join()).map(pc => pc.label);
  }
  // Fit every piece at its current place on the stage.
  function fitBox() {
    let a = Infinity, b = Infinity, c = -Infinity, d = -Infinity;
    for (const pc of pieces) { const [py, px] = pos.get(pc.label); a = Math.min(a, py); b = Math.min(b, px); c = Math.max(c, py + pc.h); d = Math.max(d, px + pc.w); }
    return [a, b, c, d];
  }
  const zs = zoomStage(stage, { origin: () => [y0, x0], getZ: () => z, setZ: v => { z = v; }, layout, fitBox });
  const fit = zs.fit;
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

  // Drag: a press picks the piece with the nearest tile centre (nearestPiece); if it is selected, the selection moves,
  // otherwise that piece is selected and moves. A press nearest a fixed piece's tile pans instead.
  let dragFrom = null;  // the dragged pieces' positions at the press
  function worldPoint(e) {
    const r = world.getBoundingClientRect();
    return [(e.clientY - r.top) / z + y0, (e.clientX - r.left) / z + x0];
  }
  // The piece whose tile centre is nearest the click, whatever lies on top (James, 2026-12-02: "selection ... based
  // on which tile the click is closest to the center of, even if it is obstructed"). Tile centres come from the
  // payload (tile_centres, full-res offsets from the piece origin); a piece without them counts its box centre.
  // A movable piece's tile under the click wins over the fixed body's tiles around it (James, 2026-12-02, q000568:
  // "I can't easily select individual tiles"): single tiles lying on the body were nearer a body tile's centre.
  function centresOf(pc) { return pc.tile_centres || [[pc.h / 2, pc.w / 2]]; }  // hoisted, like tileHalfOf
  function tileHalfOf() {  // a function declaration (hoisted), so the readout can use it before this line runs
    if (pieces.tileHalf) return pieces.tileHalf;
    const single = pieces.filter(pc => (pc.tiles || []).length === 1);  // a one-tile piece's image is that tile
    if (single.length) {
      const hs = single.map(pc => pc.h).sort((a, b) => a - b), ws = single.map(pc => pc.w).sort((a, b) => a - b);
      return (pieces.tileHalf = [hs[hs.length >> 1] / 2, ws[ws.length >> 1] / 2]);
    }
    const all = pieces.flatMap(centresOf).slice(0, 400);  // else ~half the nearest-neighbour spacing
    const nn = all.map((c, i) => Math.min(...all.filter((_, j) => j !== i).map(d => Math.hypot(c[0] - d[0], c[1] - d[1]))))
      .filter(Number.isFinite).sort((a, b) => a - b);
    const h = nn.length ? 0.55 * nn[nn.length >> 1] : 0;
    return (pieces.tileHalf = [h, h]);
  }
  // Which pieces are aligned with which (James, 2026-12-02: "the answer indicates which layouts are aligned with other
  // layouts"): a piece he moved is aligned with every kept piece one of its tiles overlaps where he left it; those
  // pairs plus his own groups give the answer's `groups`. `grouped` keeps only the groups he made with Group selected.
  function alignedPairs() {
    const [hh, hw] = tileHalfOf(), out = [];
    const kept = pieces.filter(pc => !removed.has(pc.label));
    const at = pc => { const [py, px] = pos.get(pc.label); return centresOf(pc).map(([cy, cx]) => [py + cy, px + cx]); };
    for (const m of kept.filter(pc => movedLabels().includes(pc.label))) {
      const mc = at(m);
      for (const o of kept) {
        if (o === m || out.some(([a, b]) => a === o.label && b === m.label)) continue;
        if (at(o).some(([y, x]) => mc.some(([my, mx]) => Math.abs(my - y) < 2 * hh && Math.abs(mx - x) < 2 * hw))) out.push([m.label, o.label]);
      }
    }
    return out;
  }
  function savedGroups() {
    const parent = new Map(), find = l => { while (parent.has(l) && parent.get(l) !== l) l = parent.get(l); return l; };
    const join = (a, b) => { parent.set(find(a), find(b)); if (!parent.has(find(b))) parent.set(find(b), find(b)); };
    for (const g of new Set(groupOf.values())) g.forEach(l => join(l, g[0]));
    for (const [a, b] of alignedPairs()) join(a, b);
    const out = new Map();
    for (const l of parent.keys()) { const r = find(l); if (!out.has(r)) out.set(r, []); out.get(r).push(l); }
    return [...out.values()].filter(g => g.length > 1);
  }
  function nearestPiece([wy, wx]) {
    let best = null, bestD = Infinity, inTile = null, inD = Infinity;
    for (const pc of pieces) {
      const [py, px] = pos.get(pc.label);
      for (const [cy, cx] of centresOf(pc)) {
        const ddy = py + cy - wy, ddx = px + cx - wx, d = ddy * ddy + ddx * ddx;
        if (d < bestD) { bestD = d; best = pc; }
        if (!pc.fixed && Math.abs(ddy) <= tileHalfOf()[0] && Math.abs(ddx) <= tileHalfOf()[1] && d < inD) { inD = d; inTile = pc; }
      }
    }
    return inTile || best;
  }
  for (const pc of pieces) {
    dragMove(pc.el, {
      begin: e => {
        if (e.button !== 0) return false;
        const hit = nearestPiece(worldPoint(e));
        if (!hit) return false;
        if (e.ctrlKey || e.metaKey || e.shiftKey || multiMode) {
          // Fixed pieces can be added too, to lock a group onto the fixed body.
          e.preventDefault(); toggleSel(hit.label);
          return false;
        }
        let set = selSet();
        if (!set.has(hit.label)) {
          if (hit.fixed) return false;  // nearest tile is the fixed body's: let the stage pan
          select(hit.label);
          set = selSet();
        }
        if (locked(set)) return false;  // grouped onto a fixed piece: it stays put
        dragFrom = new Map([...set].map(l => [l, pos.get(l).slice()]));
        return true;
      },
      move: (dy, dx) => { dragFrom.forEach((o, l) => pos.set(l, [o[0] + dy / z, o[1] + dx / z])); layout(); },
    }, undo, zs.signal);
  }
  function nudge(dy, dx) {
    const set = selSet();
    if (!set.size || locked(set)) return;
    const step = nudgeStep(z);
    undo.push();
    set.forEach(l => { const o = pos.get(l); pos.set(l, [o[0] + dy * step, o[1] + dx * step]); });
    layout();
  }
  stage.tabIndex = 0;
  arrowKeys(stage, nudge, zs.signal);

  const pieceButtons = pieces.map(pc => el("button", {
    type: "button", "data-piece": pc.label,
    text: pc.label + (pc.tiles ? ` (${pc.tiles.length} tile${pc.tiles.length === 1 ? "" : "s"})` : "") + (pc.fixed ? ", fixed" : ""),
    onclick: e => (e.ctrlKey || e.metaKey || e.shiftKey || multiMode || pc.fixed ? toggleSel(pc.label) : select(pc.label)),
  }));
  // A tap marks; a press that moves (panning) does not. Capture phase: in mark mode pieces neither select nor move.
  let tap = null;
  stage.addEventListener("pointerdown", e => {
    if (!marking || e.button !== 0) return;
    e.stopPropagation();
    tap = { id: e.pointerId, x: e.clientX, y: e.clientY };
  }, { capture: true, signal: zs.signal });
  stage.addEventListener("pointerup", e => {
    if (!tap || e.pointerId !== tap.id) return;
    const moved = Math.hypot(e.clientX - tap.x, e.clientY - tap.y) > 8;
    tap = null;
    if (!marking || moved) return;
    const w = worldPoint(e), pc = nearestPiece(w);
    if (!pc) return;
    const [py, px] = pos.get(pc.label);
    undo.push();
    marks.push({ piece: pc.label, local: [w[0] - py, w[1] - px] });
    drawMarks();
  }, { capture: true, signal: zs.signal });
  stage.addEventListener("pointercancel", () => { tap = null; }, { capture: true, signal: zs.signal });
  const markBtn = el("button", { type: "button", text: "Mark bad seams (M)",
    title: "While on, taps put a red ring on a bad seam instead of selecting or moving; the marks go with whatever you answer. Shortcut: M",
    onclick: () => { marking = !marking; markBtn.classList.toggle("toggled", marking); stage.classList.toggle("marking", marking); } });
  keyButton("m", markBtn, zs.signal);
  const clearMarksBtn = el("button", { type: "button", text: "Clear marks", onclick: () => { if (marks.length) undo.push(); marks.length = 0; drawMarks(); } });
  const multiBtn = el("button", { type: "button", text: "Multi-select",
    title: "Taps add or remove pieces from the selection (same as Ctrl- or Shift-click)",
    onclick: () => { multiMode = !multiMode; layout(); } });
  const groupBtn = el("button", { type: "button", text: "Group selected (G)",
    title: "Selected pieces move as one from now on; a group with a fixed piece is locked in place. Shortcut: G",
    onclick: () => {
      const sel = [...selSet()];
      undo.push();
      if (groupOf.has(selected) && sel.every(l => groupOf.get(l) === groupOf.get(selected))) sel.forEach(l => groupOf.delete(l));
      else if (sel.length > 1) sel.forEach(l => groupOf.set(l, sel));
      paint(); layout();
    } });
  keyButton("g", groupBtn, zs.signal);
  const colourBtn = el("button", { type: "button", class: "toggled", text: "Colour overlay",
    title: `Selected piece ${TINT_NAME[TINT_B]}, the others ${TINT_NAME[TINT_A]}: matching detail turns grey, offsets show coloured fringes` });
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
  const hide = holdButton(el, { text: "Hold: hide selected", title: "Hides the selected piece only while held, to see what is under it; it removes nothing" },
    vis => selSet().forEach(l => { byLabel.get(l).el.style.visibility = vis ? "visible" : "hidden"; }));
  const nudgePad = makeNudgePad(el, nudge);
  const startFrom = versions.length ? el("select", {}, el("option", { value: "", text: "Start from: question start" }),
    versions.map(v => el("option", { value: v.label, "data-frame": v.label, text: `Start from: ${v.label}` }))) : null;
  // the box wears the chosen version's colour (none for the question start)
  function paintStart() { if (startFrom) { startFrom.classList.add("framed"); paintFrame(startFrom, from ? colours.get(from) : null); } }
  if (startFrom) {
    startFrom.value = from || "";
    paintStart();
    startFrom.addEventListener("change", () => { undo.push(); from = startFrom.value || null; paintStart(); base().forEach((o, k) => pos.set(k, o)); layout(); });
  }
  const resetBtn = el("button", { type: "button", text: "Reset", onclick: () => { undo.push(); base().forEach((o, k) => pos.set(k, o)); layout(); } });
  const chosen = ctx.latest && ctx.latest.answer;
  const fullBtn = el("button", { type: "button", text: "Full screen" });
  // One display window per piece (Docs RC review, finding 10): each piece's Auto window comes from its own image and
  // a row moves only its piece; with more than two pieces the rows fold, and the selected pieces' rows stay in view.
  look = lookBar(el, () => {
    const sel = selSet();
    return pieces.map(pc => [pc.label, pc.el, [pc.img], { pinned: sel.has(pc.label), tint: colour ? (sel.has(pc.label) ? TINT_B : TINT_A) : null }]);
  });
  const box = el("div", { class: "placement" },
    el("h3", { text: `Move the fragments until the tissue lines up (selected ${TINT_NAME[TINT_B]}, others ${TINT_NAME[TINT_A]})` }), stage,
    el("div", { class: "bar" }, readout), look,
    el("div", { class: "bar pieces" }, el("span", { class: "muted", text: "Piece:" }), pieceButtons),
    el("div", { class: "bar" }, markBtn, clearMarksBtn, markCount),
    el("div", { class: "bar" }, colourBtn, multiBtn, groupBtn, hide, removeBtn,
      ...zs.zoomButtons(el), fullBtn, startFrom, resetBtn, ...undo.buttons(el), nudgePad),
    el("div", { class: "bar answers" },
      el("button", { type: "button", class: "primary" + (chosen === "placed" ? " chosen" : ""), "data-choice": "placed", text: "Save layout",
        onclick: () => {
          const all = {};
          pos.forEach((o, k) => { all[k] = round(o); });
          return ctx.answer("placed", withMarks({ pieces: all, moved: movedLabels(), from, precision: +(1 / z).toFixed(2), removed: [...removed], groups: savedGroups(), grouped: [...new Set(groupOf.values())] }));
        } }),
      // James, 2026-12-05 (q000874): "They do not overlap. There should be an option to indicate this."
      el("button", { type: "button", "data-choice": "no overlap", class: chosen === "no overlap" ? "chosen" : null, text: "No overlap",
        title: "No movable piece shares tissue with the fixed piece or with another piece: they are left where they are, unjoined",
        onclick: () => ctx.answer("no overlap", withMarks(removed.size ? { removed: [...removed] } : {})) }),
      el("button", { type: "button", "data-choice": "unsure", class: chosen === "unsure" ? "chosen" : null, text: "Unsure…", title: "Saves where the pieces are now too, so the agent (or your note) can refer to it",
        onclick: () => {
          const all = {};
          pos.forEach((o, k) => { all[k] = round(o); });
          return ctx.answer("unsure", withMarks({ pieces: all, moved: movedLabels(), from, precision: +(1 / z).toFixed(2), removed: [...removed], groups: savedGroups(), grouped: [...new Set(groupOf.values())] }));
        } })));
  // Full screen as in image_overlap: the Fullscreen API, or a fixed overlay where it is missing (iPhone Safari).
  fullscreenToggle(box, fullBtn, fit, ctx.footer);
  paint();
  requestAnimationFrame(fit);
  out.append(box);
  return out;
}

// ---- versions: flicker the whole layout between versions, or one view per version -------------------------------
// win.get(piece label): its display window (look.js windowSinks); each piece is windowed on its own as it is drawn.
function drawLayout(canvas, pieces, offsets, reg, label, maxPx, focus, style, win) {
  const k = (maxPx || 1000) / Math.max(reg.x1 - reg.x0, reg.y1 - reg.y0);
  canvas.width = Math.round((reg.x1 - reg.x0) * k);
  canvas.height = Math.round((reg.y1 - reg.y0) * k);
  const g = canvas.getContext("2d");
  g.fillStyle = "#000"; g.fillRect(0, 0, canvas.width, canvas.height);
  for (const pc of pieces) {
    const [py, px] = offsets(pc);
    g.drawImage(windowedImage(pc.img, win && win.get(pc.label)) || pc.img, (px - reg.x0) * k, (py - reg.y0) * k, pc.w * k, pc.h * k);
  }
  if (focus) {
    g.lineWidth = 3; g.strokeStyle = "#ffeb3b";
    g.beginPath(); g.arc((focus.point[1] - reg.x0) * k, (focus.point[0] - reg.y0) * k, 300 * k, 0, 2 * Math.PI); g.stroke();
  }
  if (label) drawFrameLabel(g, label, style, 28);
}

function canvasPx(holder, n) {
  const w = (holder.clientWidth || 1000) * (window.devicePixelRatio || 1) / (n && holder.clientWidth > 600 ? Math.min(n, 2) : 1);
  return Math.max(1000, Math.min(2400, Math.round(w)));
}

function versionsView(q, ctx, pieces, versions, reg, withMarks, colours) {  // withMarks: the placement view's seam marks
  const { el } = ctx;
  const focus = q.payload.focus;
  let show = "flicker", i = 0, timer = null, period = 1500;
  const at = v => pc => (v.offsets[pc.label] || pc.start);
  const holder = el("div");
  // One display window per piece, applied to its image before it is drawn (a CSS filter on the canvas gave every
  // piece one window).
  let redrawFlicker = null;
  const win = windowSinks(() => (show === "flicker" && redrawFlicker ? redrawFlicker() : build()));
  function build() {
    clearInterval(timer); timer = null;
    redrawFlicker = null;
    if (show === "flicker") {
      const cv = el("canvas", { class: "view" }), wrap = el("div", { class: "frame-view" }, cv);
      const draw = () => {
        const v = versions[i];
        drawLayout(cv, pieces, at(v), reg, v.label, canvasPx(holder), focus, colours.get(v.label), win);
        paintFrame(wrap, colours.get(v.label)); wrap.dataset.frame = v.label;
      };
      draw();
      redrawFlicker = draw;   // a window change redraws the shown version in place; the flicker keeps its beat
      if (versions.length > 1) timer = setInterval(() => { i = (i + 1) % versions.length; draw(); }, period);
      holder.replaceChildren(wrap);
    } else {
      holder.replaceChildren(el("div", { class: "pairs" }, versions.map(v => {
        const cv = el("canvas", { class: "view" });
        drawLayout(cv, pieces, at(v), reg, v.label, canvasPx(holder, versions.length), focus, colours.get(v.label), win);
        return paintFrame(el("figure", { class: "frame-view", "data-frame": v.label }, cv, el("figcaption", { text: v.label })), colours.get(v.label));
      })));
    }
    showButtons.forEach(b => b.classList.toggle("toggled", b.dataset.show === show));
  }
  const showButtons = [["flicker", "Flicker"], ["pair", "One view per version"]].map(([s, label]) =>
    el("button", { type: "button", "data-show": s, text: label, onclick: () => { show = s; build(); } }));
  const speed = el("input", { type: "range", min: "150", max: "2000", step: "50", value: String(period) });
  speed.addEventListener("input", () => { period = +speed.value; build(); });
  const latest = ctx.latest;
  const pick = versions.map(v => paintFrame(el("button", {
    type: "button", "data-choice": "version", "data-label": v.label, "data-frame": v.label,
    class: "framed" + (latest && latest.answer === "version" && latest.data.label === v.label ? " chosen" : ""),
    text: `${v.label} is right`, onclick: () => ctx.answer("version", withMarks({ label: v.label })),
  }), colours.get(v.label)));
  const box = el("div", {}, el("h3", { text: `Versions (${versions.map(v => v.label).join(", ")})` }),
    el("div", { class: "bar" }, showButtons, el("label", {}, "Frame time", speed)), lookBar(el, () => pieces.map(pc => [pc.label, win.sink(pc.label), [pc.img]])), holder, el("div", { class: "bar" }, pick));
  build();
  return box;
}

export function card(q, ctx) {
  const p = q.payload, v = (p.versions || []).map(x => x.label);
  const movable = p.pieces.filter(pc => !pc.fixed).length;
  return ctx.el("div", { class: "muted", text: `Fix the merge: ${p.pieces.length} fragments (${movable} movable)${v.length ? `; versions ${v.join(", ")}` : ""}` });
}
