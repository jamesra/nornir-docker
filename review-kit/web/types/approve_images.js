import { lookBar } from "../look.js";
// approve_images: flicker / side by side / one at a time, all frames sharing one pan and zoom (drag, wheel, pinch).
// A metrics table from payload.metrics. Close-up: press it, then tap a spot; the answer carries the full-res point
// in that frame and the visible radius, and the question stays open until the agent's follow-up is answered.
// Where a tile goes (James, 2026-12-01): "Mis-merge" (tap the wrong seams first; the answer carries the marks),
// "Show more candidates" (keeps it open), and "None fits": with payload.place it opens the image_overlap placement
// of the tile (place.b) on its neighbourhood (place.a) and answers "placed".

export async function view(q, ctx) {
  const { el } = ctx;
  const p = q.payload;
  const frames = await Promise.all(p.frames.map(async f => ({ ...f, ds: f.ds || 1, img: await ctx.loadImage(ctx.imageUrl(f.image)) })));
  const W0 = Math.max(...frames.map(f => f.img.naturalWidth * f.ds)), H0 = Math.max(...frames.map(f => f.img.naturalHeight * f.ds));
  const v = { cx: W0 / 2, cy: H0 / 2, s: 0 };   // full-res centre and screen px per full-res px (0: fit on first draw)
  let mode = frames.length > 1 ? "flicker" : "single", cur = 0, timer = null, period = 700, closeup = false, mark = null, marking = false;
  const marks = [];
  const holder = el("div", { "data-viewer": "" });
  let canvases = [];

  function fit(cv) { if (!v.s) v.s = Math.min(cv.width / W0, cv.height / H0); }

  function draw() {
    canvases.forEach(({ cv, idx }) => {
      const r = cv.getBoundingClientRect();
      const dpr = window.devicePixelRatio || 1;
      cv.width = Math.max(1, Math.round(r.width * dpr)); cv.height = Math.max(1, Math.round(r.height * dpr));
      fit({ width: r.width, height: r.height });
      const g = cv.getContext("2d");
      g.setTransform(1, 0, 0, 1, 0, 0);
      g.fillStyle = "#000"; g.fillRect(0, 0, cv.width, cv.height);
      const f = frames[idx === null ? cur : idx];
      const k = v.s * dpr;
      g.imageSmoothingEnabled = v.s * f.ds < 2;
      g.setTransform(k * f.ds, 0, 0, k * f.ds, cv.width / 2 - v.cx * k, cv.height / 2 - v.cy * k);
      g.drawImage(f.img, 0, 0);
      g.setTransform(1, 0, 0, 1, 0, 0);
      g.strokeStyle = "#ffeb3b"; g.lineWidth = 3 * dpr;
      for (const m of marks) {
        if (m.frame !== f.label) continue;
        const x = cv.width / 2 + (m.point[1] - v.cx) * k, y = cv.height / 2 + (m.point[0] - v.cy) * k, r = 10 * dpr;
        g.beginPath(); g.moveTo(x - r, y - r); g.lineTo(x + r, y + r); g.moveTo(x + r, y - r); g.lineTo(x - r, y + r); g.stroke();
      }
      if (mark && mark.frame === f.label) {
        g.strokeStyle = "#ff3b30"; g.lineWidth = 3 * dpr;
        g.beginPath();
        g.arc(cv.width / 2 + (mark.point[1] - v.cx) * k, cv.height / 2 + (mark.point[0] - v.cy) * k, Math.max(8 * dpr, mark.radius * k), 0, 7);
        g.stroke();
      }
      g.font = `bold ${16 * dpr}px system-ui, sans-serif`;
      const label = f.label;
      g.fillStyle = "rgba(0,0,0,.6)"; g.fillRect(6 * dpr, 6 * dpr, g.measureText(label).width + 12 * dpr, 26 * dpr);
      g.fillStyle = "#ffeb3b"; g.fillText(label, 12 * dpr, 25 * dpr);
    });
  }

  function attach(cv, idx) {
    const pts = new Map();
    let moved = false, pinch = null;
    const toWorld = (x, y) => {
      const r = cv.getBoundingClientRect();
      return [v.cy + (y - r.top - r.height / 2) / v.s, v.cx + (x - r.left - r.width / 2) / v.s];
    };
    cv.addEventListener("pointerdown", e => { cv.setPointerCapture(e.pointerId); pts.set(e.pointerId, [e.clientX, e.clientY]); moved = false; pinch = null; });
    cv.addEventListener("pointermove", e => {
      if (!pts.has(e.pointerId)) return;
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
        marks.push({ point: toWorld(e.clientX, e.clientY).map(Math.round), frame: f.label });
        markCount.textContent = ` ${marks.length} marked`;
        draw();
      } else if (!moved && closeup && pts.size === 0) {
        const point = toWorld(e.clientX, e.clientY);
        const r = cv.getBoundingClientRect();
        const f = frames[idx === null ? cur : idx];
        mark = { point: point.map(Math.round), frame: f.label, radius: Math.round(Math.min(r.width, r.height) / 4 / v.s) };
        setCloseup(false);
        draw();
        ctx.answer("closeup", mark);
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
    let body;
    if (mode === "side") {
      canvases = frames.map((f, i) => ({ cv: el("canvas", { class: "view pan" + (closeup ? " closeup" : "") }), idx: i }));
      body = el("div", { class: "pairs" }, canvases.map(c => el("figure", {}, c.cv)));
    } else {
      canvases = [{ cv: el("canvas", { class: "view pan" + (closeup ? " closeup" : "") }), idx: null }];
      body = canvases[0].cv;
    }
    canvases.forEach(c => attach(c.cv, c.idx));
    holder.replaceChildren(body);
    requestAnimationFrame(draw);
    if (mode === "flicker") timer = setInterval(() => { cur = (cur + 1) % frames.length; draw(); }, period);
    modeButtons.forEach(b => b.classList.toggle("toggled", b.dataset.mode === mode));
    frameButtons.style.display = mode === "single" && frames.length > 1 ? "" : "none";
    flickerBar.style.display = mode === "flicker" ? "" : "none";
  }

  const modeButtons = [["flicker", "Flicker"], ["side", "Side by side"], ["single", "One at a time"]]
    .filter(([m]) => frames.length > 1 || m === "single")
    .map(([m, label]) => el("button", { type: "button", "data-mode": m, text: label, onclick: () => { mode = m; build(); } }));
  const frameButtons = el("span", { class: "bar" }, frames.map((f, i) => el("button", { type: "button", text: f.label, onclick: () => { cur = i; draw(); } })));
  const speed = el("input", { type: "range", min: "150", max: "2000", step: "50", value: String(period) });
  speed.addEventListener("input", () => { period = +speed.value; build(); });
  const flickerBar = el("label", {}, "Frame time", speed);
  const closeBtn = el("button", { type: "button", text: "Close-up: tap a spot" });
  function setCloseup(on) {
    closeup = on;
    closeBtn.classList.toggle("toggled", on);
    canvases.forEach(c => c.cv.classList.toggle("closeup", on));
  }
  closeBtn.addEventListener("click", () => { if (!closeup) setMarking(false); setCloseup(!closeup); });
  const markBtn = el("button", { type: "button", text: "Mark wrong seams: tap them" });
  const markCount = el("span", { class: "meta" });
  function setMarking(on) {
    marking = on;
    markBtn.classList.toggle("toggled", on);
    canvases.forEach(c => c.cv.classList.toggle("closeup", on || closeup));
  }
  markBtn.addEventListener("click", () => { if (!marking) setCloseup(false); setMarking(!marking); });
  const clearMarks = el("button", { type: "button", text: "Clear marks", onclick: () => { marks.length = 0; markCount.textContent = ""; draw(); } });

  // Candidate questions (choices given) get the tile-placement answers; plain approvals keep approve/reject.
  const candidates = (p.choices || []).length > 0;
  const placeBox = el("div");
  const choices = [...(p.choices || []),
    ...(candidates ? [
      { value: "mismerge", label: "Mis-merge: partly right in each", detail: "The tiles underneath are mis-merged. Mark the wrong seams first (optional)." },
      { value: "more", label: "Show more candidates", detail: "These aren't enough to decide." },
      { value: "none fits", label: p.place ? "None fits: place it myself" : "None fits", detail: p.place ? "Opens the tile on its neighbours to drag into place." : "" },
    ] : []),
    { value: "approve", label: "Approve" }, { value: "reject", label: "Reject" }, { value: "needs work", label: "Needs work…" }]
    .filter(c => !candidates || !["approve", "reject"].includes(c.value));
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
    if (!seams.length) return ctx.answer("mismerge", { marks: marks.slice() });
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
    const r = await ctx.answer("mismerge", { marks: marks.slice(), placements });
    placeBox.replaceChildren();
    return r;
  }

  async function choose(value) {
    if (value === "mismerge") return mismerge();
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
  const answerBar = el("div", { class: "options" }, choices.map(c => el("button", {
    type: "button", "data-choice": c.value,
    class: (c.value === "approve" ? "primary " : "") + (chosen === c.value || (c.value === "none fits" && chosen === "placed") ? "chosen" : ""),
    onclick: () => choose(c.value),
  }, el("b", { text: c.label }), c.detail ? el("small", { text: c.detail }) : null)));

  const out = el("div", {}, el("div", { class: "bar" }, modeButtons, frameButtons, flickerBar), lookBar(el, () => [holder], () => (holder.querySelector(".placement") ? [] : [[holder, frames.map(f => f.img)]])), holder,
    el("div", { class: "bar" },
      el("button", { type: "button", text: "Zoom +", onclick: () => zoomAt(1.5, ...centre()) }),
      el("button", { type: "button", text: "Zoom −", onclick: () => zoomAt(1 / 1.5, ...centre()) }),
      el("button", { type: "button", text: "Fit", onclick: () => { v.s = 0; v.cx = W0 / 2; v.cy = H0 / 2; draw(); } }),
      closeBtn, candidates ? markBtn : null, candidates ? clearMarks : null, markCount),
    metrics(p.metrics, el), answerBar, placeBox);
  function centre() { const r = canvases[0].cv.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2, canvases[0].cv]; }
  build();
  window.addEventListener("resize", draw);
  return out;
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
