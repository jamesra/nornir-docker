import { lookBar, windowedImage, windowSinks } from "../look.js";
import { undoStack } from "../undo.js";
import { fullscreenToggle } from "../fullscreen.js";
import { TINT_A, TINT_B, TINT_NAME, FRAME_A, FRAME_B, roleLabel, tintCanvas } from "../tint.js";
import { zoomStage } from "../stage.js";
import { frameColours, paintFrame, drawFrameLabel } from "../frames.js";
import { arrowKeys, dragMove, holdButton, nudgePad as makeNudgePad, nudgeStep } from "../controls.js";
// image_overlap: drag image B (green; orange frame) onto image A (magenta; blue frame); rotation too when payload.allow
// has "rotate". The heading and colour key name the colours from tint.js, so text and view agree.
// Versions (other placements to judge) show as flicker or one view per version, with "<label> is right" buttons.
// Each version has a colour (frames.js, James 2026-12-03): the view's border while it shows, its label on the view and
// its "is right" button. A and B keep their own blue and orange tile outlines; those mark tiles, not versions.
// Transform convention (schema/types/image_overlap.json): B's image in A's image frame, full-res px [dy, dx];
// B is rotated by `rotate` degrees counter-clockwise on screen about its centre, its unrotated origin at translate.

// A frame may carry "hires": {"image", "ds"}, a finer copy of the same image. The views start with the normal image
// and switch to the finer one once they draw it at more than 3/4 of its own pixels ("if there is room").

function frameSize(f, img) { return [img.naturalHeight * f.ds, img.naturalWidth * f.ds]; }

// Lazily loaded finer image for a frame; resolves to null when the frame has none or it fails to load.
function hiresLoader(f, ctx) {
  let promise = null;
  return () => {
    if (!f.hires) return Promise.resolve(null);
    if (!promise) promise = ctx.loadImage(ctx.imageUrl(f.hires.image)).catch(() => null);
    return promise;
  };
}

export async function view(q, ctx) {
  const { el } = ctx;
  const p = q.payload;
  const [imgA, imgB] = await Promise.all([ctx.loadImage(ctx.imageUrl(p.a.image)), ctx.loadImage(ctx.imageUrl(p.b.image))]);
  const [ah, aw] = frameSize(p.a, imgA), [bh, bw] = frameSize(p.b, imgB);
  const sizes = { ah, aw, bh, bw };
  const hires = { a: hiresLoader(p.a, ctx), b: hiresLoader(p.b, ctx) };
  const out = el("div");
  // payload.pyre_stos: the .stos as a Windows path James's PC can open (drive or UNC). Needs Pyre 1.8.15+, which
  // registers pyre:// (James, 2026-12-01: "needs to have a link to open pyre").
  if (p.pyre_stos) {
    out.append(el("p", { class: "bar" }, el("a", { class: "pyre", href: "pyre://open?stos=" + encodeURIComponent(p.pyre_stos),
      text: "Open in Pyre", title: p.pyre_stos }), el("span", { class: "meta", text: " " + p.pyre_stos })));
  }
  const shared = { withMarks: d => d };  // the placement view's seam marks also go with the version answers
  if ((p.versions || []).length) out.append(versionsView(q, ctx, imgA, imgB, sizes, hires, shared));
  out.append(placementView(q, ctx, imgA, imgB, sizes, hires, shared));
  return out;
}

function placementView(q, ctx, imgA, imgB, { ah, aw, bh, bw }, hires, shared) {
  const { el } = ctx;
  const p = q.payload;
  const rotatable = (p.allow || []).includes("rotate");
  // Scale (James, 2026-12-03, q000321: "buttons to adjust scale"): on section-pair (stos) questions, or where allow
  // has "scale". B is scaled about its centre, like the rotation (transform_convention), so the answer maps onto
  // nornir_imageregistration's CenteredSimilarity2DTransform (review_kit/similarity.py), which Pyre also edits.
  const scalable = (p.allow || []).includes("scale") || (q.subject && q.subject.transform && q.subject.transform.kind === "stos");
  // where B was at the last answer that saved one (placed, unsure, remove), so a note about it still matches
  const prev = ctx.latest && ctx.latest.data && ctx.latest.data.transform ? ctx.latest.data.transform : null;
  const initial = () => (p.start || (p.versions && p.versions[0] && p.versions[0].transform) || { translate: [0, Math.round(aw * 0.9)] });
  let off = (prev || initial()).translate.slice(), rot = +((prev || initial()).rotate || 0), scl = +((prev || initial()).scale || 1);
  const r = Math.hypot(bw, bh) / 2;
  const x0 = Math.min(-r * 2.2, off[1] - 0.2 * bw), x1 = Math.max(aw + r * 0.2, off[1] + 2.2 * r);
  const y0 = Math.min(-r * 2.2, off[0] - 0.2 * bh), y1 = Math.max(ah + r * 0.2, off[0] + 2.2 * r);
  const stage = el("div", { class: "stage", "data-viewer": "" });
  const world = el("div", { class: "world" });
  const imA = el("img", { class: "a", src: imgA.src, alt: "A", draggable: "false" });
  const imB = el("img", { class: "b", src: imgB.src, alt: "B", draggable: "false", tabindex: "0" });
  const cur = { a: imgA, b: imgB };  // the images shown (the hires copies once loaded)
  let colour = true, look = null;
  // The images show grey; with the colour overlay on, their display window filters tint them after windowing
  // (look.js), so a window never shifts the tint.
  function applySrc() {
    imA.src = cur.a.src; imB.src = cur.b.src;
    imB.style.mixBlendMode = colour ? "screen" : "";
    if (look) look.refresh();
  }
  world.append(imA, imB);
  stage.append(world);
  const readout = el("span", { class: "readout" });
  let z = 0;
  // Bad seams (James, 2026-12-02, q000451: "a way to mark bad seams in these questions too"): in mark mode a tap adds
  // a red ring at that point of A's frame (full-res [y, x]); every answer carries the marks (data.marks).
  const marks = ((ctx.latest && ctx.latest.data && ctx.latest.data.marks) || []).filter(Array.isArray).map(m => m.slice());
  let marking = false;
  const markEls = [];
  function drawMarks() {
    while (markEls.length > marks.length) markEls.pop().remove();
    while (markEls.length < marks.length) { const m = el("div", { class: "seam-mark" }); world.append(m); markEls.push(m); }
    const rr = 12;  // screen px
    marks.forEach(([my, mx], i) => Object.assign(markEls[i].style, { left: (mx - x0) * z - rr + "px", top: (my - y0) * z - rr + "px", width: 2 * rr + "px", height: 2 * rr + "px" }));
    markCount.textContent = marks.length ? `${marks.length} bad seam${marks.length === 1 ? "" : "s"} marked` : "";
  }
  // A tap marks; a press that moves (scrolling the stage on a phone) does not.
  let tap = null;
  stage.addEventListener("pointerdown", e => {
    if (!marking || e.button !== 0) return;
    e.stopPropagation();  // B does not move while marking
    tap = { id: e.pointerId, x: e.clientX, y: e.clientY };
  }, true);
  stage.addEventListener("pointerup", e => {
    if (!tap || e.pointerId !== tap.id) return;
    const moved = Math.hypot(e.clientX - tap.x, e.clientY - tap.y) > 8;
    tap = null;
    if (!marking || moved) return;
    const wr = world.getBoundingClientRect();
    undo.push();
    marks.push([Math.round((e.clientY - wr.top) / z + y0), Math.round((e.clientX - wr.left) / z + x0)]);
    drawMarks();
  }, true);
  stage.addEventListener("pointercancel", () => { tap = null; }, true);
  const markCount = el("span", { class: "muted" });
  const markBtn = el("button", { type: "button", text: "Mark bad seams: tap them",
    title: "While on, taps put a red ring on a bad seam instead of moving B; the marks go with whatever you answer",
    onclick: () => { marking = !marking; markBtn.classList.toggle("toggled", marking); stage.classList.toggle("marking", marking); } });
  const clearMarksBtn = el("button", { type: "button", text: "Clear marks", onclick: () => { if (marks.length) undo.push(); marks.length = 0; drawMarks(); } });
  // Ctrl+Z / Ctrl+Y over B's moves and turns and the seam marks (box: the placement box, made below).
  let box = null;
  const undo = undoStack(() => ({ off: off.slice(), rot, scl, marks: marks.map(m => m.slice()) }),
    st => { off = st.off.slice(); rot = st.rot; scl = st.scl; marks.length = 0; st.marks.forEach(m => marks.push(m.slice())); layout(); },
    () => !!box && box.isConnected);
  // Removal is not undone downstream ("not asked again"): one confirm.
  const removeWhat = frames => frames.length === 2 ? (tileCount(q, "b") > 1 ? `the ${roleLabel("a")} tile and these ${roleLabel("b")} tiles` : "both tiles")
    : frames[0] === "a" ? `this ${roleLabel("a")} tile` : tileCount(q, "b") > 1 ? `these ${roleLabel("b")} tiles` : `this ${roleLabel("b")} tile`;
  const confirmRemove = frames => window.confirm(`Leave ${removeWhat(frames)} out of the mosaic for good?`);
  const withMarks = data => (marks.length ? { ...(data || {}), marks: marks.map(m => m.slice()) } : data);

  function layout() {
    world.style.width = (x1 - x0) * z + "px";
    world.style.height = (y1 - y0) * z + "px";
    Object.assign(imA.style, { left: -x0 * z + "px", top: -y0 * z + "px", width: aw * z + "px", height: ah * z + "px" });
    Object.assign(imB.style, { left: (off[1] - x0) * z + "px", top: (off[0] - y0) * z + "px", width: bw * z + "px",
      height: bh * z + "px", transform: `rotate(${-rot}deg) scale(${scl})` });
    drawMarks();
    readout.textContent = `B at dy ${Math.round(off[0])}, dx ${Math.round(off[1])}` + (rotatable ? `, ${rot.toFixed(2)}°` : "") + (scalable ? `, scale ${scl.toFixed(4)}` : "") + " full-res px";
    if (rotSlider) rotSlider.value = String(rot);
    upgrade();
  }
  // Swap in the finer images once A or B is drawn larger than the normal image's own pixels.
  const dpr = () => window.devicePixelRatio || 1;
  function upgrade() {
    [["a", imA, imgA, aw, hires.a], ["b", imB, imgB, bw, hires.b]].forEach(([side, im, base, w, load]) => {
      if (im.dataset.hires || w * z * dpr() <= base.naturalWidth * 0.75) return;
      im.dataset.hires = "loading";
      load().then(h => { if (h) { cur[side] = h; im.dataset.hires = "yes"; applySrc(); } else im.dataset.hires = "none"; });
    });
  }
  // Zoom so both tiles fit whole on the stage at the current placement, and centre on them (James, 2026-12-02:
  // "make sure both tiles can fit on the screen"; it used to zoom to the overlap).
  function fitBox() {
    // B turns about its centre, so use its rotated extent.
    const t = rot * Math.PI / 180, c = Math.abs(Math.cos(t)), s = Math.abs(Math.sin(t));
    const hx = scl * (c * bw + s * bh) / 2, hy = scl * (s * bw + c * bh) / 2, bcx = off[1] + bw / 2, bcy = off[0] + bh / 2;
    let ux0 = Math.min(0, bcx - hx), ux1 = Math.max(aw, bcx + hx), uy0 = Math.min(0, bcy - hy), uy1 = Math.max(ah, bcy + hy);
    // A piece on a much larger main body (James, 2026-12-02, q000464: "too much space ... crop the view a bit
    // tighter"): fit B with a margin of 15% of its size instead of all of A. Tile pairs (A about B's size) keep both whole.
    if (aw * ah > 2 * bw * bh) {
      const m = 0.3 * Math.max(hx, hy);
      ux0 = Math.max(ux0, bcx - hx - m); ux1 = Math.min(ux1, bcx + hx + m);
      uy0 = Math.max(uy0, bcy - hy - m); uy1 = Math.min(uy1, bcy + hy + m);
    }
    return [uy0, ux0, uy1, ux1];
  }
  // Section pairs (stos) take Pyre's mouse and keys (James, 2026-12-03: "the same key and mouse shortcuts as pyre.
  // Including where the rotation/scale is centered on the mouse"): left-drag anywhere moves B, right-drag pans,
  // Ctrl+wheel turns B 4° a notch (Ctrl+Shift 0.25°), Shift+wheel scales B 2% a notch (Alt+Shift 0.5%), both about
  // the point under the cursor, plain wheel zooms, arrows move B one B-image pixel (Shift ×5, Ctrl ×25, both ×125).
  // Directions follow Pyre's model change: wheel up lowers Pyre's angle (raises rotate here) and shrinks B.
  const pyre = scalable;
  const zs = zoomStage(stage, { origin: () => [y0, x0], getZ: () => z, setZ: v => { z = v; }, layout, fitBox, rightPan: pyre });
  const fit = zs.fit;
  // B is drawn as off + c + scl * R(rot) (p - c), c = B's centre, R counter-clockwise on screen (y down).
  const rotYX = (deg, [y, x]) => { const t = deg * Math.PI / 180, cs = Math.cos(t), sn = Math.sin(t); return [cs * y - sn * x, sn * y + cs * x]; };
  // Turn and scale B to rot2 and scl2 keeping B's point under A-frame point Q where it is (Pyre's pinned pivot).
  function pinAbout([qy, qx], rot2, scl2) {
    const cy = bh / 2, cx = bw / 2;
    const [ly, lx] = rotYX(-rot, [(qy - off[0] - cy) / scl, (qx - off[1] - cx) / scl]);  // p - c in B's frame
    const [my, mx] = rotYX(rot2, [ly * scl2, lx * scl2]);
    rot = ((rot2 + 540) % 360) - 180; scl = scl2; off = [qy - cy - my, qx - cx - mx];
    layout();
  }
  let wheelUndoAt = 0;
  if (pyre) stage.addEventListener("wheel", e => {
    const turn = e.ctrlKey && rotatable, grow = e.shiftKey && !e.ctrlKey;
    if (!turn && !grow) return;  // plain wheel: zoomStage zooms
    e.preventDefault(); e.stopPropagation();
    const d = e.deltaY || e.deltaX;  // Shift+wheel arrives as deltaX on Windows
    const notches = -d / (e.deltaMode === 1 ? 3 : e.deltaMode === 2 ? 1 / 3 : 100);
    if (!notches) return;
    if (e.timeStamp - wheelUndoAt > 600) undo.push();  // one undo step per wheel gesture
    wheelUndoAt = e.timeStamp;
    const wr = world.getBoundingClientRect(), q = [(e.clientY - wr.top) / z + y0, (e.clientX - wr.left) / z + x0];
    if (turn) {
      const deg = (e.shiftKey ? Math.abs(notches) / 2 : Math.abs(notches) * 2) ** 2;
      pinAbout(q, rot + Math.sign(notches) * deg, scl);
    } else {
      pinAbout(q, rot, Math.max(0.2, Math.min(5, scl * (1 - notches / (e.altKey ? 200 : 50)))));
    }
  }, { capture: true, passive: false, signal: zs.signal });

  let dragFrom = null;
  dragMove(pyre ? stage : imB, {
    begin: e => { if (e.button !== 0 || marking) return false; dragFrom = off.slice(); return true; },
    move: (dy, dx) => { off = [dragFrom[0] + dy / z, dragFrom[1] + dx / z]; layout(); },
  }, undo, zs.signal);
  function nudge(dy, dx) { const step = pyre ? p.b.ds : nudgeStep(z); undo.push(); off = [off[0] + dy * step, off[1] + dx * step]; layout(); }
  arrowKeys(imB, nudge, zs.signal, { pyre });

  const opacity = el("input", { type: "range", min: "0", max: "1", step: "0.05", value: "1" });
  opacity.addEventListener("input", () => { imB.style.opacity = opacity.value; });
  imB.style.opacity = "1";
  const colourBtn = el("button", { type: "button", class: "toggled", text: "Colour overlay",
    title: `${roleLabel("a")}, ${roleLabel("b")}: matching detail turns grey, offsets show coloured fringes` });
  colourBtn.addEventListener("click", () => {
    colour = !colour;
    colourBtn.classList.toggle("toggled", colour);
    opacity.value = colour ? "1" : "0.5"; imB.style.opacity = opacity.value;
    applySrc();
    showKey();
  });
  applySrc();
  // colour key: what A and B look like now (tinted, or plain with their outlines)
  const key = el("span", { class: "meta colour-key" });
  function showKey() {
    const chip = (c, text) => [el("span", { class: "swatch", style: `background:${c}` }), text];
    key.replaceChildren(...(colour
      ? [...chip(TINT_A, ` ${roleLabel("a")}  `), ...chip(TINT_B, ` ${roleLabel("b")}`)]
      : [...chip(FRAME_A.colour, ` A ${FRAME_A.name} frame  `), ...chip(FRAME_B.colour, ` B ${FRAME_B.name} frame`)]));
  }
  showKey();
  const hide = holdButton(el, { text: "Hold: hide B" }, vis => { imB.style.visibility = vis ? "visible" : "hidden"; });
  const nudgePad = makeNudgePad(el, nudge);
  let rotSlider = null, rotBar = null;
  if (rotatable) {
    rotSlider = el("input", { type: "range", min: "-180", max: "180", step: "0.1", value: String(rot) });
    rotSlider.addEventListener("pointerdown", () => undo.push());
    rotSlider.addEventListener("input", () => { rot = +rotSlider.value; layout(); });
    const turn = d => { undo.push(); rot = Math.max(-180, Math.min(180, +(rot + d).toFixed(2))); layout(); };
    rotBar = el("div", { class: "bar" }, el("label", {}, "Rotate B", rotSlider),
      el("button", { type: "button", text: "⟲ 1°", onclick: () => turn(1) }), el("button", { type: "button", text: "⟲ 0.1°", onclick: () => turn(0.1) }),
      el("button", { type: "button", text: "⟳ 0.1°", onclick: () => turn(-0.1) }), el("button", { type: "button", text: "⟳ 1°", onclick: () => turn(-1) }));
  }
  let scaleBar = null;
  if (scalable) {
    const grow = f => { undo.push(); scl = Math.max(0.2, Math.min(5, +(scl * f).toFixed(5))); layout(); };
    scaleBar = el("div", { class: "bar" }, el("span", { class: "muted", text: "Scale B" }),
      el("button", { type: "button", text: "− 1%", onclick: () => grow(1 / 1.01) }), el("button", { type: "button", text: "− 0.1%", onclick: () => grow(1 / 1.001) }),
      el("button", { type: "button", text: "+ 0.1%", onclick: () => grow(1.001) }), el("button", { type: "button", text: "+ 1%", onclick: () => grow(1.01) }),
      el("button", { type: "button", text: "Scale 1", onclick: () => { undo.push(); scl = 1; layout(); } }));
  }
  const chosen = ctx.latest && ctx.latest.answer;
  const transform = () => ({ translate: off.map(Math.round), ...(rotatable ? { rotate: +rot.toFixed(2) } : {}), ...(scalable ? { scale: +scl.toFixed(5) } : {}) });
  // James (2026-12-01): a placement is approximate; the agent may nudge it a few pixels to a higher score.
  // precision = full-res px per screen px when he saved, so "a few pixels" can be measured in his view.
  const precision = () => +(1 / z).toFixed(2);
  const fullBtn = el("button", { type: "button", text: "Full screen" });
  look = lookBar(el, () => [["A", imA, [imgA], { tint: colour ? TINT_A : null }], ["B", imB, [imgB], { tint: colour ? TINT_B : null }]]);
  box = el("div", { class: "placement" },
    el("h3", { text: `Place B (${TINT_NAME[TINT_B]}, ${FRAME_B.name} frame) on A (${TINT_NAME[TINT_A]}, ${FRAME_A.name} frame)` }), stage,
    el("div", { class: "bar" }, readout, key), rotBar, scaleBar, look,
    el("div", { class: "bar" },
      colourBtn, el("label", {}, "B opacity", opacity), hide,
      ...zs.zoomButtons(el), fullBtn,
      el("button", { type: "button", text: "Reset", onclick: () => { undo.push(); const t = initial(); off = t.translate.slice(); rot = +(t.rotate || 0); scl = +(t.scale || 1); layout(); } }),
      ...undo.buttons(el), nudgePad),
    el("div", { class: "bar answers" },
      el("button", { type: "button", class: "primary" + (chosen === "placed" ? " chosen" : ""), "data-choice": "placed", text: "Save placement",
        onclick: () => ctx.answer("placed", withMarks({ transform: transform(), precision: precision() })) }),
      ctx.embedded ? null : el("button", { type: "button", "data-choice": "no overlap", class: chosen === "no overlap" ? "chosen" : null, text: "No overlap", onclick: () => ctx.answer("no overlap", withMarks(undefined)) }),
      ctx.embedded ? null : el("button", { type: "button", "data-choice": "unsure", class: chosen === "unsure" ? "chosen" : null, text: "Unsure", title: "Saves where B is now too, so the agent (or your note) can refer to it",
        onclick: () => ctx.answer("unsure", withMarks({ transform: transform(), precision: precision() })) }),
      // James (2026-12-02, q000565): "I recommend removing green tile from the mosaic. That should be an answer option".
      // James (2026-12-05, q000824): when A is a single tile too, also "Remove magenta tile" and "Remove both tiles".
      ...(ctx.embedded ? [] : removeOptions(q).map(([frames, text]) => el("button", {
        type: "button", "data-choice": "remove", "data-frames": frames.join(),
        class: "danger" + (chosen === "remove" && removedFrames(ctx.latest) === frames.join() ? " chosen" : ""), text,
        title: "Leave these tiles out of the mosaic (damaged, or not worth placing); saves where B is now too",
        onclick: () => confirmRemove(frames) && ctx.answer("remove", withMarks({ frames, transform: transform(), precision: precision() })) })))),
    ctx.embedded ? null : el("div", { class: "bar" }, markBtn, clearMarksBtn, markCount),
    ctx.embedded ? null : notAlignedBar(q, ctx, withMarks));
  shared.withMarks = withMarks;
  // Full screen: the placement box fills the screen (CSS .placement:fullscreen) and refits; falls back to a
  // fixed overlay where the Fullscreen API is missing (iPhone Safari).
  fullscreenToggle(box, fullBtn, fit, ctx.footer);
  requestAnimationFrame(fit);
  return box;
}

// James (2026-12-02, q000414): when A or B is itself a mosaic of several tiles, he can say its tiles are not aligned
// with each other. The owner then fixes that layout first and retries the automatic placement before asking again.
// With two mosaics there is a third button, "Neither mosaic is aligned" (data.frames ["a", "b"]).
function tileCount(q, side) {
  const t = q.payload[side].tiles;
  if (Array.isArray(t)) return t.length;
  if (typeof t === "number") return t;
  // A is the main body around B unless the payload says otherwise; a frame labelled "tile <n>" is that one tile.
  if (side === "a") return /^tile \d+$/.test(q.payload.a.label || "") ? 1 : Infinity;
  return (q.subject.items || []).filter(x => /^tile /.test(x)).length;
}

// Remove answers, [frames, button text]: green (B) always; magenta (A) and both only when A is a single tile, since
// A is otherwise the main body the question joins B to.
function removeOptions(q) {
  const many = tileCount(q, "b") > 1;
  const [A, B] = [roleLabel("a"), roleLabel("b")];   // "A (magenta)", "B (green)": the role reads whatever the colour is called
  const opts = [[["b"], many ? `Remove ${B} tiles from the mosaic` : `Remove ${B} tile from the mosaic`]];
  if (tileCount(q, "a") === 1) {
    opts.push([["a"], `Remove ${A} tile from the mosaic`],
      [["a", "b"], many ? `Remove ${A} and ${B} tiles from the mosaic` : "Remove both tiles from the mosaic"]);
  }
  return opts;
}

// The frames a remove answer took out; answers before 2026-12-05 carry none and mean B.
function removedFrames(latest) {
  return (((latest && latest.data) || {}).frames || ["b"]).slice().sort().join();
}

function notAlignedBar(q, ctx, withMarks) {
  const { el } = ctx;
  const opts = [[["a"], `${roleLabel("a")} mosaic not aligned`], [["b"], `${roleLabel("b")} mosaic not aligned`]].filter(([[s]]) => tileCount(q, s) > 1);
  if (!opts.length) return null;
  // Both sides are mosaics: "Neither mosaic is aligned" (James, 2026-12-02).
  if (opts.length === 2) opts.push([["a", "b"], "Neither mosaic is aligned"]);
  let marked = ctx.latest && ctx.latest.answer === "not aligned" ? ctx.latest.data.frames.slice().sort().join() : "";
  const buttons = opts.map(([frames, label]) => el("button", {
    type: "button", "data-choice": "not aligned", "data-frames": frames.join(), class: marked === frames.join() ? "chosen" : null,
    title: "Its own tiles don't line up with each other: fix that mosaic first, then retry the placement", text: label,
    onclick: async () => {
      await ctx.answer("not aligned", withMarks({ frames }));
      marked = frames.join();
      buttons.forEach(b => b.classList.toggle("chosen", b.dataset.frames === marked));
    },
  }));
  return el("div", { class: "bar answers" }, buttons);
}

// ---- versions: flicker and one view per version ----------------------------------------------------------------
function region(versions, { ah, aw, bh, bw }) {
  let y0 = 0, x0 = 0, y1 = ah, x1 = aw;
  const sc = Math.max(1, ...versions.map(v => v.transform.scale || 1));
  const pad = versions.some(v => v.transform.rotate || (v.transform.scale || 1) !== 1) ? sc * Math.hypot(bw, bh) / 2 - Math.min(bw, bh) / 2 : 0;
  for (const v of versions) {
    const [dy, dx] = v.transform.translate;
    y0 = Math.min(y0, dy - pad); x0 = Math.min(x0, dx - pad);
    y1 = Math.max(y1, dy + bh + pad); x1 = Math.max(x1, dx + bw + pad);
  }
  return { y0, x0, y1, x1 };
}

// win: {a, b} display windows from the versions view's look bar (null until it applies): each image is windowed on
// its own before it is drawn, so A and B keep their own windows on the one canvas.
function drawPair(canvas, imgA, imgB, sizes, reg, t, mode, label, maxPx, style, win) {
  const k = (maxPx || 1000) / Math.max(reg.x1 - reg.x0, reg.y1 - reg.y0);
  canvas.width = Math.round((reg.x1 - reg.x0) * k);
  canvas.height = Math.round((reg.y1 - reg.y0) * k);
  const g = canvas.getContext("2d");
  g.fillStyle = "#000"; g.fillRect(0, 0, canvas.width, canvas.height);
  const ra = [-reg.x0 * k, -reg.y0 * k, sizes.aw * k, sizes.ah * k];
  const [dy, dx] = t.translate;
  const cx = (dx + sizes.bw / 2 - reg.x0) * k, cy = (dy + sizes.bh / 2 - reg.y0) * k;
  const rb = [-sizes.bw * k / 2, -sizes.bh * k / 2, sizes.bw * k, sizes.bh * k];
  const colour = mode === "colour";
  const src = (img, w, tint) => windowedImage(img, w, colour ? tint : null) || (colour ? tintCanvas(img, tint).canvas : img);
  const srcA = src(imgA, win && win.a, TINT_A), srcB = src(imgB, win && win.b, TINT_B);
  const drawA = () => { g.drawImage(srcA, ...ra); g.lineWidth = 2; g.strokeStyle = "#4aa3ff"; g.strokeRect(...ra); };
  const drawB = alpha => {
    g.save(); g.translate(cx, cy); g.rotate(-(t.rotate || 0) * Math.PI / 180); g.scale(t.scale || 1, t.scale || 1); g.globalAlpha = alpha;
    if (colour) g.globalCompositeOperation = "screen";
    g.drawImage(srcB, ...rb); g.globalAlpha = 1; g.globalCompositeOperation = "source-over";
    g.lineWidth = 2; g.strokeStyle = "#ffb000"; g.strokeRect(...rb); g.restore();
  };
  if (mode === "a") { drawB(1); drawA(); } else if (mode === "blend") { drawA(); drawB(0.5); } else { drawA(); drawB(1); }
  if (label) drawFrameLabel(g, label, style, 28);
}

// Canvas resolution: the holder's width in device px (one view per version shares it), 1000 to 2400.
function canvasPx(holder, n) {
  const w = (holder.clientWidth || 1000) * (window.devicePixelRatio || 1) / (n && holder.clientWidth > 600 ? Math.min(n, 2) : 1);
  return Math.max(1000, Math.min(2400, Math.round(w)));
}

function versionsView(q, ctx, imgA, imgB, sizes, hires, shared) {
  const { el } = ctx;
  const versions = q.payload.versions;
  const reg = region(versions, sizes);
  const colours = frameColours(versions.map(v => v.label));
  let mode = "colour", show = "flicker", i = 0, timer = null, period = 1500;
  const holder = el("div");
  // A and B each have a display window (as in the placement view), applied to the image before it is drawn; a CSS
  // filter on the canvas gave both one window, which turned one white when their ranges differ (James, q000170).
  let redrawFlicker = null;
  const looks = windowSinks(() => (show === "flicker" && redrawFlicker ? redrawFlicker() : build()));
  const win = { get a() { return looks.get("A"); }, get b() { return looks.get("B"); } };
  function build() {
    clearInterval(timer); timer = null;
    redrawFlicker = null;
    if (show === "flicker") {
      const cv = el("canvas", { class: "view" }), wrap = el("div", { class: "frame-view" }, cv);
      const draw = () => {
        const v = versions[i];
        drawPair(cv, imgA, imgB, sizes, reg, v.transform, mode, v.label, canvasPx(holder), colours.get(v.label), win);
        paintFrame(wrap, colours.get(v.label)); wrap.dataset.frame = v.label;
      };
      draw();
      redrawFlicker = draw;   // a window change redraws the shown version in place; the flicker keeps its beat
      if (versions.length > 1) timer = setInterval(() => { i = (i + 1) % versions.length; draw(); }, period);
      holder.replaceChildren(wrap);
    } else {
      holder.replaceChildren(el("div", { class: "pairs" }, versions.map(v => {
        const cv = el("canvas", { class: "view" });
        drawPair(cv, imgA, imgB, sizes, reg, v.transform, mode, v.label, canvasPx(holder, versions.length), colours.get(v.label), win);
        const t = v.transform;
        return paintFrame(el("figure", { class: "frame-view", "data-frame": v.label }, cv, el("figcaption", { text: `${v.label}: B at dy ${Math.round(t.translate[0])}, dx ${Math.round(t.translate[1])}${t.rotate ? `, ${t.rotate}°` : ""}${t.scale && t.scale !== 1 ? `, scale ${t.scale}` : ""}` })), colours.get(v.label));
      })));
    }
    showButtons.forEach(b => b.classList.toggle("toggled", b.dataset.show === show));
  }
  const showButtons = [["flicker", "Flicker"], ["pair", "One view per version"]].map(([s, label]) =>
    el("button", { type: "button", "data-show": s, text: label, onclick: () => { show = s; build(); } }));
  const drawSel = el("select", {}, el("option", { value: "colour", text: `Colour overlay (${roleLabel("a")}, ${roleLabel("b")})` }),
    el("option", { value: "b", text: "B on top" }), el("option", { value: "a", text: "A on top" }),
    el("option", { value: "blend", text: "50/50 blend" }));
  drawSel.addEventListener("change", () => { mode = drawSel.value; build(); });
  const speed = el("input", { type: "range", min: "150", max: "2000", step: "50", value: String(period) });
  speed.addEventListener("input", () => { period = +speed.value; build(); });
  const latest = ctx.latest;
  const pick = versions.map(v => paintFrame(el("button", {
    type: "button", "data-choice": "version", "data-label": v.label, "data-frame": v.label,
    class: "framed" + (latest && latest.answer === "version" && latest.data.label === v.label ? " chosen" : ""),
    text: `${v.label} is right`, onclick: () => ctx.answer("version", shared.withMarks({ label: v.label })),
  }), colours.get(v.label)));
  pick.push(el("button", { type: "button", "data-choice": "all wrong", class: latest && latest.answer === "all wrong" ? "chosen" : null,
    text: "All versions wrong", onclick: () => ctx.answer("all wrong", shared.withMarks(undefined)) }));
  const box = el("div", {}, el("h3", { text: `Versions (${versions.map(v => v.label).join(", ")})` }),
    el("div", { class: "bar" }, showButtons, el("label", {}, "Draw", drawSel), el("label", {}, "Frame time", speed)),
    lookBar(el, () => [["A", looks.sink("A"), [imgA]], ["B", looks.sink("B"), [imgB]]]), holder, el("div", { class: "bar" }, pick));
  build();
  // Canvas px per full-res px vs the normal images' own resolution: load the finer images when they would show.
  requestAnimationFrame(() => {
    const k = canvasPx(holder) / Math.max(reg.x1 - reg.x0, reg.y1 - reg.y0);
    if (k * sizes.aw <= imgA.naturalWidth * 0.75 && k * sizes.bw <= imgB.naturalWidth * 0.75) return;
    Promise.all([hires.a(), hires.b()]).then(([ha, hb]) => {
      if (!ha && !hb) return;
      imgA = ha || imgA; imgB = hb || imgB;
      build();
    });
  });
  return box;
}

export function card(q, ctx) {
  const v = (q.payload.versions || []).map(x => x.label);
  return ctx.el("div", { class: "muted", text: `Place B on A${v.length ? `; versions ${v.join(", ")}` : ""}${(q.payload.allow || []).includes("rotate") ? "; rotation allowed" : ""}` });
}
