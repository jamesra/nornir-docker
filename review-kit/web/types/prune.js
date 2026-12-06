// prune: which tiles of a section to keep (James, 2026-12-02, q000232): "choose between prune options, ideally with a
// slider along the prune histogram, and an ability to manually toggle the prune state of each tile."
// The base set comes from a preset or the slider (score below the line = pruned; no score = kept); taps on tiles
// toggle them by hand on top of that base, and the hand toggles survive preset and slider changes until cleared.
// The answer "kept" carries the final kept ids, the threshold (null after a preset without one), the preset and the
// ids whose state differs from the base (toggled).
// Display window (Docs RC review, finding 11): the look bar the other types have, one window for the section (its
// layout image, or all its tile images), applied to the images as they are drawn so the kept/pruned marks keep their
// colours. Kept and pruned differ by more than colour (finding: colour-blind mode): pruned tiles are shaded with a
// dashed outline, kept ones solid; colours come from palette.js.
import { lookBar, windowedImage, windowSinks } from "../look.js";
import { COLOURS } from "../palette.js";

export async function view(q, ctx) {
  const { el } = ctx;
  const p = q.payload;
  const tiles = p.tiles;
  const byId = new Map(tiles.map(t => [t.id, t]));
  const scored = tiles.filter(t => typeof t.score === "number");
  const label = p.score_label || "prune score";
  const sMin = scored.length ? Math.min(...scored.map(t => t.score)) : 0;
  const sMax = scored.length ? Math.max(...scored.map(t => t.score)) : 1;

  let threshold = typeof p.threshold === "number" ? p.threshold : null, preset = null;
  let base = new Set(p.kept || (threshold === null ? tiles.map(t => t.id) : byThreshold(threshold)));
  const overrides = new Map();   // id -> kept (only where it differs from base)
  function byThreshold(th) { return tiles.filter(t => typeof t.score !== "number" || t.score >= th).map(t => t.id); }
  const isKept = id => overrides.has(id) ? overrides.get(id) : base.has(id);

  // Images: one layout image, or each tile's own image drawn into its box (drawn as they arrive).
  const layout = p.layout ? { ...p.layout, origin: p.layout.origin || [0, 0], img: await ctx.loadImage(ctx.imageUrl(p.layout.image)) } : null;
  const tileImgs = new Map();
  const looks = windowSinks(() => scheduleDraw());
  const shown = img => windowedImage(img, looks.get("")) || img;
  let look = null, relook = 0;   // the look bar; tiles arriving re-measure its Auto window, at most every 300 ms
  if (!layout) for (const t of tiles) if (t.image) ctx.loadImage(ctx.imageUrl(t.image)).then(img => {
    tileImgs.set(t.id, img); scheduleDraw();
    if (look && !relook) relook = setTimeout(() => { relook = 0; look.refresh(); }, 300);
  }, () => {});

  const x0 = Math.min(...tiles.map(t => t.x)), y0 = Math.min(...tiles.map(t => t.y));
  const x1 = Math.max(...tiles.map(t => t.x + t.w)), y1 = Math.max(...tiles.map(t => t.y + t.h));
  const v = { cx: (x0 + x1) / 2, cy: (y0 + y1) / 2, s: 0 };
  const cv = el("canvas", { class: "view pan", "data-viewer": "" });
  let pending = false;
  function scheduleDraw() { if (!pending) { pending = true; requestAnimationFrame(() => { pending = false; draw(); }); } }

  function draw() {
    const r = cv.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
    cv.width = Math.max(1, Math.round(r.width * dpr)); cv.height = Math.max(1, Math.round(r.height * dpr));
    if (!v.s) v.s = 0.95 * Math.min(r.width / (x1 - x0), r.height / (y1 - y0));
    const g = cv.getContext("2d"), k = v.s * dpr;
    const sx = x => cv.width / 2 + (x - v.cx) * k, sy = y => cv.height / 2 + (y - v.cy) * k;
    g.setTransform(1, 0, 0, 1, 0, 0);
    g.fillStyle = "#000"; g.fillRect(0, 0, cv.width, cv.height);
    if (layout) {
      g.imageSmoothingEnabled = k * layout.ds < 2;
      g.drawImage(shown(layout.img), sx(layout.origin[1]), sy(layout.origin[0]), layout.img.naturalWidth * layout.ds * k, layout.img.naturalHeight * layout.ds * k);
    } else {
      for (const t of tiles) { const img = tileImgs.get(t.id); if (img) g.drawImage(shown(img), sx(t.x), sy(t.y), t.w * k, t.h * k); }
    }
    const big = Math.min(...tiles.map(t => Math.min(t.w, t.h))) * k > 60 * dpr;
    g.lineWidth = Math.max(1, dpr);
    for (const t of tiles) {
      const kept = isKept(t.id), X = sx(t.x), Y = sy(t.y), W = t.w * k, H = t.h * k;
      if (!kept) { g.fillStyle = COLOURS.prunedFill; g.fillRect(X, Y, W, H); }
      g.strokeStyle = overrides.has(t.id) ? "#ffeb3b" : kept ? COLOURS.kept : COLOURS.pruned;
      g.lineWidth = (overrides.has(t.id) ? 3 : 1) * dpr;
      g.setLineDash(kept ? [] : [6 * dpr, 4 * dpr]);   // pruned: dashed, so it reads without colour
      g.strokeRect(X, Y, W, H);
      g.setLineDash([]);
      if (big) {
        g.font = `${12 * dpr}px system-ui, sans-serif`; g.fillStyle = "#fff";
        g.fillText(t.id + (typeof t.score === "number" ? ` · ${fmt(t.score)}` : ""), X + 4 * dpr, Y + 14 * dpr);
      }
    }
  }
  const fmt = x => Math.abs(x) >= 100 ? x.toFixed(0) : Math.abs(x) >= 1 ? x.toFixed(2) : x.toPrecision(3);

  // Pan, zoom, tap to toggle (the smallest tile under the tap).
  const pts = new Map();
  let moved = false, pinch = null;
  const toWorld = (cx, cy) => { const r = cv.getBoundingClientRect(); return [v.cx + (cx - r.left - r.width / 2) / v.s, v.cy + (cy - r.top - r.height / 2) / v.s]; };
  function zoomAt(f, cx, cy) {
    const r = cv.getBoundingClientRect(), [wx, wy] = toWorld(cx, cy);
    v.s *= f; v.cx = wx - (cx - r.left - r.width / 2) / v.s; v.cy = wy - (cy - r.top - r.height / 2) / v.s; draw();
  }
  const tileAt = (wx, wy) => tiles.filter(t => wx >= t.x && wx < t.x + t.w && wy >= t.y && wy < t.y + t.h)
    .sort((a, b) => a.w * a.h - b.w * b.h || Math.hypot(a.x + a.w / 2 - wx, a.y + a.h / 2 - wy) - Math.hypot(b.x + b.w / 2 - wx, b.y + b.h / 2 - wy))[0];
  cv.addEventListener("pointerdown", e => { cv.setPointerCapture(e.pointerId); pts.set(e.pointerId, [e.clientX, e.clientY]); moved = false; pinch = null; });
  cv.addEventListener("pointermove", e => {
    if (!pts.has(e.pointerId)) {
      const t = tileAt(...toWorld(e.clientX, e.clientY));
      hover.textContent = t ? `${t.id}${typeof t.score === "number" ? `, ${label} ${fmt(t.score)}` : ""}: ${isKept(t.id) ? "kept" : "pruned"}` : "";
      return;
    }
    const [px, py] = pts.get(e.pointerId);
    if (pts.size === 1) {
      if (Math.abs(e.clientX - px) + Math.abs(e.clientY - py) > 3) moved = true;
      if (moved) { v.cx -= (e.clientX - px) / v.s; v.cy -= (e.clientY - py) / v.s; pts.set(e.pointerId, [e.clientX, e.clientY]); draw(); }
    } else if (pts.size === 2) {
      pts.set(e.pointerId, [e.clientX, e.clientY]);
      const [a, b] = [...pts.values()], d = Math.hypot(a[0] - b[0], a[1] - b[1]);
      if (pinch) zoomAt(d / pinch, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2);
      pinch = d; moved = true;
    }
  });
  const up = e => {
    if (!pts.has(e.pointerId)) return;
    pts.delete(e.pointerId);
    if (!moved && pts.size === 0) {
      const t = tileAt(...toWorld(e.clientX, e.clientY));
      if (t) {
        const want = !isKept(t.id);
        if (want === base.has(t.id)) overrides.delete(t.id); else overrides.set(t.id, want);
        hover.textContent = `${t.id}: ${want ? "kept" : "pruned"} by hand`;
        update();
      }
    }
    if (pts.size < 2) pinch = null;
  };
  cv.addEventListener("pointerup", up);
  cv.addEventListener("pointercancel", up);
  cv.addEventListener("wheel", e => { e.preventDefault(); zoomAt(Math.exp(-e.deltaY / 400), e.clientX, e.clientY); }, { passive: false });

  // Histogram of scores with the threshold slider under it.
  const BINS = 40;
  const hist = el("canvas", { class: "histogram", style: "width:100%;height:90px;display:block;touch-action:none" });
  const step = (sMax - sMin) / 400 || 1;
  const slider = el("input", { type: "range", min: String(sMin), max: String(sMax + step), step: String(step), value: String(threshold ?? sMin), style: "width:100%" });
  const thLabel = el("span", { class: "meta" });
  function drawHist() {
    const r = hist.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
    hist.width = Math.max(1, Math.round(r.width * dpr)); hist.height = Math.max(1, Math.round(r.height * dpr));
    const g = hist.getContext("2d"), span = (sMax - sMin) || 1;
    const counts = Array.from({ length: BINS }, () => [0, 0]);   // [kept, pruned] by final state
    for (const t of scored) counts[Math.min(BINS - 1, Math.floor((t.score - sMin) / span * BINS))][isKept(t.id) ? 0 : 1]++;
    const top = Math.max(1, ...counts.map(c => c[0] + c[1])), bw = hist.width / BINS;
    g.clearRect(0, 0, hist.width, hist.height);
    counts.forEach(([kc, pc], i) => {
      const hk = kc / top * (hist.height - 4), hp = pc / top * (hist.height - 4);
      g.fillStyle = COLOURS.prunedBar; g.fillRect(i * bw + 1, hist.height - hp, bw - 2, hp);
      g.fillStyle = COLOURS.keptBar; g.fillRect(i * bw + 1, hist.height - hp - hk, bw - 2, hk);
    });
    if (threshold !== null) {
      const x = (threshold - sMin) / span * hist.width;
      g.strokeStyle = "#ffeb3b"; g.lineWidth = 2 * dpr; g.beginPath(); g.moveTo(x, 0); g.lineTo(x, hist.height); g.stroke();
    }
  }
  function setThreshold(th) {
    threshold = th; preset = null; base = new Set(byThreshold(th));
    for (const [id, k] of overrides) if (k === base.has(id)) overrides.delete(id);
    update();
  }
  slider.addEventListener("input", () => setThreshold(+slider.value));
  hist.addEventListener("pointerdown", e => {
    const r = hist.getBoundingClientRect();
    const th = sMin + (e.clientX - r.left) / r.width * (sMax - sMin);
    slider.value = String(th); setThreshold(+slider.value);
  });

  // Presets.
  const presetButtons = (p.presets || []).map(pr => el("button", {
    type: "button", "data-preset": pr.value,
    onclick: () => {
      preset = pr.value; base = new Set(pr.kept.filter(id => byId.has(id)));
      threshold = typeof pr.threshold === "number" ? pr.threshold : null;
      if (threshold !== null) slider.value = String(threshold);
      for (const [id, k] of overrides) if (k === base.has(id)) overrides.delete(id);
      update();
    },
  }, el("b", { text: pr.label }), el("small", { text: `${pr.kept.length} kept${typeof pr.threshold === "number" ? `, ${label} ≥ ${fmt(pr.threshold)}` : ""}${pr.detail ? ". " + pr.detail : ""}` })));

  const count = el("span", { class: "meta" });
  const hover = el("span", { class: "meta" });
  const clearBtn = el("button", { type: "button", text: "Clear hand toggles", onclick: () => { overrides.clear(); update(); } });
  function kept() { return tiles.filter(t => isKept(t.id)).map(t => t.id); }
  function update() {
    const n = kept().length;
    count.textContent = `${n} of ${tiles.length} kept, ${tiles.length - n} pruned` + (overrides.size ? `, ${overrides.size} by hand` : "");
    thLabel.textContent = threshold === null ? (preset ? `preset ${preset}` : "no threshold") : `${label} ≥ ${fmt(threshold)}` + (preset ? ` (preset ${preset})` : "");
    presetButtons.forEach(b => b.classList.toggle("toggled", b.dataset.preset === preset));
    clearBtn.disabled = !overrides.size;
    scheduleDraw(); drawHist();
  }

  const chosen = ctx.latest && ctx.latest.answer;
  const save = el("button", {
    type: "button", class: "primary" + (chosen === "kept" ? " chosen" : ""), "data-choice": "kept",
    onclick: () => ctx.answer("kept", { kept: kept(), threshold, preset, toggled: [...overrides.keys()] }),
  }, el("b", { text: "Save tile set" }), el("small", { text: "Use the kept tiles for the mosaic." }));
  const unsure = el("button", { type: "button", "data-choice": "unsure", class: chosen === "unsure" ? "chosen" : null, onclick: () => ctx.answer("unsure") },
    el("b", { text: "Unsure" }), el("small", { text: "Say why in the note." }));

  // A saved answer reopens with its tile set.
  if (chosen === "kept" && ctx.latest.data) {
    const d = ctx.latest.data;
    threshold = typeof d.threshold === "number" ? d.threshold : null; preset = d.preset || null;
    const pr = (p.presets || []).find(x => x.value === preset);
    base = new Set(pr ? pr.kept : threshold !== null ? byThreshold(threshold) : p.kept || tiles.map(t => t.id));
    const k = new Set(d.kept);
    for (const t of tiles) if (k.has(t.id) !== base.has(t.id)) overrides.set(t.id, k.has(t.id));
    if (threshold !== null) slider.value = String(threshold);
  }

  // what the marks mean, in words as well as colours
  const swatch = c => el("span", { class: "swatch", style: `background:${c}` });
  const key = el("div", { class: "meta colour-key" },
    swatch(COLOURS.keptBar), ` kept (${COLOURS.keptName}): solid outline${scored.length ? ", upper bars" : ""} · `,
    swatch(COLOURS.prunedBar), ` pruned (${COLOURS.prunedName}): shaded, dashed outline${scored.length ? ", lower bars" : ""} · `,
    swatch("#ffeb3b"), " thick yellow: toggled by hand");
  look = lookBar(el, () => [["", looks.sink(""), layout ? [layout.img] : [...tileImgs.values()]]]);
  const out = el("div", {},
    presetButtons.length ? el("div", { class: "options" }, presetButtons) : null,
    scored.length ? el("div", {}, hist, slider, el("div", { class: "bar" }, thLabel)) : null,
    cv,
    el("div", { class: "bar" },
      el("button", { type: "button", text: "Zoom +", onclick: () => { const r = cv.getBoundingClientRect(); zoomAt(1.5, r.left + r.width / 2, r.top + r.height / 2); } }),
      el("button", { type: "button", text: "Zoom −", onclick: () => { const r = cv.getBoundingClientRect(); zoomAt(1 / 1.5, r.left + r.width / 2, r.top + r.height / 2); } }),
      el("button", { type: "button", text: "Fit", onclick: () => { v.s = 0; v.cx = (x0 + x1) / 2; v.cy = (y0 + y1) / 2; draw(); } }),
      clearBtn, count, hover),
    key, look,
    el("div", { class: "options" }, save, unsure));
  requestAnimationFrame(update);
  window.addEventListener("resize", () => { draw(); drawHist(); });
  return out;
}

export function card(q, ctx) {
  const p = q.payload;
  return ctx.el("div", { class: "muted", text: `${p.tiles.length} tiles` + ((p.presets || []).length ? `; presets: ${p.presets.map(x => x.label).join(", ")}` : "") });
}
