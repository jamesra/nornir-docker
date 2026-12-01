// image_overlap: drag image B (orange) onto image A (blue); rotation too when payload.allow has "rotate".
// Versions (other placements to judge) show as flicker or one view per version, with "<label> is right" buttons.
// Transform convention (schema/types/image_overlap.json): B's image in A's image frame, full-res px [dy, dx];
// B is rotated by `rotate` degrees counter-clockwise on screen about its centre, its unrotated origin at translate.

function frameSize(f, img) { return [img.naturalHeight * f.ds, img.naturalWidth * f.ds]; }

export async function view(q, ctx) {
  const { el } = ctx;
  const p = q.payload;
  const [imgA, imgB] = await Promise.all([ctx.loadImage(ctx.imageUrl(p.a.image)), ctx.loadImage(ctx.imageUrl(p.b.image))]);
  const [ah, aw] = frameSize(p.a, imgA), [bh, bw] = frameSize(p.b, imgB);
  const sizes = { ah, aw, bh, bw };
  const out = el("div");
  if ((p.versions || []).length) out.append(versionsView(q, ctx, imgA, imgB, sizes));
  out.append(placementView(q, ctx, imgA, imgB, sizes));
  return out;
}

function placementView(q, ctx, imgA, imgB, { ah, aw, bh, bw }) {
  const { el } = ctx;
  const p = q.payload;
  const rotatable = (p.allow || []).includes("rotate");
  const prev = ctx.latest && ctx.latest.answer === "placed" ? ctx.latest.data.transform : null;
  const initial = () => (p.start || (p.versions && p.versions[0] && p.versions[0].transform) || { translate: [0, Math.round(aw * 0.9)] });
  let off = (prev || initial()).translate.slice(), rot = +((prev || initial()).rotate || 0);
  const r = Math.hypot(bw, bh) / 2;
  const x0 = Math.min(-r * 2.2, off[1] - 0.2 * bw), x1 = Math.max(aw + r * 0.2, off[1] + 2.2 * r);
  const y0 = Math.min(-r * 2.2, off[0] - 0.2 * bh), y1 = Math.max(ah + r * 0.2, off[0] + 2.2 * r);
  const stage = el("div", { class: "stage" });
  const world = el("div", { class: "world" });
  const imA = el("img", { class: "a", src: imgA.src, alt: "A", draggable: "false" });
  const imB = el("img", { class: "b", src: imgB.src, alt: "B", draggable: "false", tabindex: "0" });
  world.append(imA, imB);
  stage.append(world);
  const readout = el("span", { class: "readout" });
  let z = 0;

  function layout() {
    world.style.width = (x1 - x0) * z + "px";
    world.style.height = (y1 - y0) * z + "px";
    Object.assign(imA.style, { left: -x0 * z + "px", top: -y0 * z + "px", width: aw * z + "px", height: ah * z + "px" });
    Object.assign(imB.style, { left: (off[1] - x0) * z + "px", top: (off[0] - y0) * z + "px", width: bw * z + "px",
      height: bh * z + "px", transform: `rotate(${-rot}deg)` });
    readout.textContent = `B at dy ${Math.round(off[0])}, dx ${Math.round(off[1])}` + (rotatable ? `, ${rot.toFixed(2)}°` : "") + " full-res px";
    if (rotSlider) rotSlider.value = String(rot);
  }
  function centreOn(fy, fx) {
    stage.scrollLeft = (fx - x0) * z - stage.clientWidth / 2;
    stage.scrollTop = (fy - y0) * z - stage.clientHeight / 2;
  }
  function setZoom(nz) {
    const cx = (stage.scrollLeft + stage.clientWidth / 2) / z + x0, cy = (stage.scrollTop + stage.clientHeight / 2) / z + y0;
    z = nz; layout(); centreOn(cy, cx);
  }

  let drag = null;
  imB.addEventListener("pointerdown", e => { e.preventDefault(); imB.setPointerCapture(e.pointerId); drag = { id: e.pointerId, x: e.clientX, y: e.clientY, off: off.slice() }; });
  imB.addEventListener("pointermove", e => {
    if (!drag || e.pointerId !== drag.id) return;
    off = [drag.off[0] + (e.clientY - drag.y) / z, drag.off[1] + (e.clientX - drag.x) / z];
    layout();
  });
  const endDrag = e => { if (drag && e.pointerId === drag.id) drag = null; };
  imB.addEventListener("pointerup", endDrag);
  imB.addEventListener("pointercancel", endDrag);
  function nudge(dy, dx) { const step = Math.max(1, Math.round(2 / z)); off = [off[0] + dy * step, off[1] + dx * step]; layout(); }
  imB.addEventListener("keydown", e => {
    const k = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[e.key];
    if (k) { e.preventDefault(); nudge(k[0] * (e.shiftKey ? 10 : 1), k[1] * (e.shiftKey ? 10 : 1)); }
  });

  const opacity = el("input", { type: "range", min: "0", max: "1", step: "0.05", value: "0.5" });
  opacity.addEventListener("input", () => { imB.style.opacity = opacity.value; });
  imB.style.opacity = "0.5";
  const hide = el("button", { type: "button", text: "Hold: hide B" });
  const show = vis => { imB.style.visibility = vis ? "visible" : "hidden"; };
  hide.addEventListener("pointerdown", () => show(false));
  ["pointerup", "pointerleave", "pointercancel"].forEach(ev => hide.addEventListener(ev, () => show(true)));
  const nudgePad = el("div", { class: "nudge" },
    el("span"), el("button", { type: "button", text: "↑", onclick: () => nudge(-1, 0) }), el("span"),
    el("button", { type: "button", text: "←", onclick: () => nudge(0, -1) }), el("span"),
    el("button", { type: "button", text: "→", onclick: () => nudge(0, 1) }),
    el("span"), el("button", { type: "button", text: "↓", onclick: () => nudge(1, 0) }), el("span"));
  let rotSlider = null, rotBar = null;
  if (rotatable) {
    rotSlider = el("input", { type: "range", min: "-180", max: "180", step: "0.1", value: String(rot) });
    rotSlider.addEventListener("input", () => { rot = +rotSlider.value; layout(); });
    const turn = d => { rot = Math.max(-180, Math.min(180, +(rot + d).toFixed(2))); layout(); };
    rotBar = el("div", { class: "bar" }, el("label", {}, "Rotate B", rotSlider),
      el("button", { type: "button", text: "⟲ 1°", onclick: () => turn(1) }), el("button", { type: "button", text: "⟲ 0.1°", onclick: () => turn(0.1) }),
      el("button", { type: "button", text: "⟳ 0.1°", onclick: () => turn(-0.1) }), el("button", { type: "button", text: "⟳ 1°", onclick: () => turn(-1) }));
  }
  const chosen = ctx.latest && ctx.latest.answer;
  const transform = () => (rotatable ? { translate: off.map(Math.round), rotate: +rot.toFixed(2) } : { translate: off.map(Math.round) });
  const box = el("div", {},
    el("h3", { text: "Place B (orange) on A (blue)" }), stage, el("div", { class: "bar" }, readout), rotBar,
    el("div", { class: "bar" },
      el("label", {}, "B opacity", opacity), hide,
      el("button", { type: "button", text: "Zoom +", onclick: () => setZoom(z * 1.5) }),
      el("button", { type: "button", text: "Zoom −", onclick: () => setZoom(z / 1.5) }),
      el("button", { type: "button", text: "Reset", onclick: () => { const t = initial(); off = t.translate.slice(); rot = +(t.rotate || 0); layout(); } }),
      nudgePad),
    el("div", { class: "bar" },
      el("button", { type: "button", class: "primary" + (chosen === "placed" ? " chosen" : ""), "data-choice": "placed", text: "Save placement",
        onclick: () => ctx.answer("placed", { transform: transform() }) }),
      el("button", { type: "button", "data-choice": "no overlap", class: chosen === "no overlap" ? "chosen" : null, text: "No overlap", onclick: () => ctx.answer("no overlap") }),
      el("button", { type: "button", "data-choice": "unsure", class: chosen === "unsure" ? "chosen" : null, text: "Unsure", onclick: () => ctx.answer("unsure") })));
  requestAnimationFrame(() => {
    const width = stage.clientWidth || 600;
    z = Math.max(0.45 * width, Math.min(0.8 * width, 320)) / aw;
    layout();
    centreOn((off[0] + bh / 2 + ah / 2) / 2, (off[1] + bw / 2 + aw / 2) / 2);
  });
  return box;
}

// ---- versions: flicker and one view per version ----------------------------------------------------------------
function region(versions, { ah, aw, bh, bw }) {
  let y0 = 0, x0 = 0, y1 = ah, x1 = aw;
  const pad = versions.some(v => v.transform.rotate) ? Math.hypot(bw, bh) / 2 - Math.min(bw, bh) / 2 : 0;
  for (const v of versions) {
    const [dy, dx] = v.transform.translate;
    y0 = Math.min(y0, dy - pad); x0 = Math.min(x0, dx - pad);
    y1 = Math.max(y1, dy + bh + pad); x1 = Math.max(x1, dx + bw + pad);
  }
  return { y0, x0, y1, x1 };
}

function drawPair(canvas, imgA, imgB, sizes, reg, t, mode, label) {
  const k = 1000 / Math.max(reg.x1 - reg.x0, reg.y1 - reg.y0);
  canvas.width = Math.round((reg.x1 - reg.x0) * k);
  canvas.height = Math.round((reg.y1 - reg.y0) * k);
  const g = canvas.getContext("2d");
  g.fillStyle = "#000"; g.fillRect(0, 0, canvas.width, canvas.height);
  const ra = [-reg.x0 * k, -reg.y0 * k, sizes.aw * k, sizes.ah * k];
  const [dy, dx] = t.translate;
  const cx = (dx + sizes.bw / 2 - reg.x0) * k, cy = (dy + sizes.bh / 2 - reg.y0) * k;
  const rb = [-sizes.bw * k / 2, -sizes.bh * k / 2, sizes.bw * k, sizes.bh * k];
  const drawA = () => { g.drawImage(imgA, ...ra); g.lineWidth = 2; g.strokeStyle = "#4aa3ff"; g.strokeRect(...ra); };
  const drawB = alpha => {
    g.save(); g.translate(cx, cy); g.rotate(-(t.rotate || 0) * Math.PI / 180); g.globalAlpha = alpha;
    g.drawImage(imgB, ...rb); g.globalAlpha = 1; g.lineWidth = 2; g.strokeStyle = "#ffb000"; g.strokeRect(...rb); g.restore();
  };
  if (mode === "a") { drawB(1); drawA(); } else if (mode === "blend") { drawA(); drawB(0.5); } else { drawA(); drawB(1); }
  if (label) {
    g.font = "bold 28px system-ui, sans-serif";
    g.fillStyle = "rgba(0,0,0,.6)"; g.fillRect(8, 8, g.measureText(label).width + 16, 40);
    g.fillStyle = "#ffeb3b"; g.fillText(label, 16, 38);
  }
}

function versionsView(q, ctx, imgA, imgB, sizes) {
  const { el } = ctx;
  const versions = q.payload.versions;
  const reg = region(versions, sizes);
  let mode = "b", show = "flicker", i = 0, timer = null, period = 700;
  const holder = el("div");
  function build() {
    clearInterval(timer); timer = null;
    if (show === "flicker") {
      const cv = el("canvas", { class: "view" });
      const draw = () => drawPair(cv, imgA, imgB, sizes, reg, versions[i].transform, mode, versions[i].label);
      draw();
      if (versions.length > 1) timer = setInterval(() => { i = (i + 1) % versions.length; draw(); }, period);
      holder.replaceChildren(cv);
    } else {
      holder.replaceChildren(el("div", { class: "pairs" }, versions.map(v => {
        const cv = el("canvas", { class: "view" });
        drawPair(cv, imgA, imgB, sizes, reg, v.transform, mode, v.label);
        const t = v.transform;
        return el("figure", {}, cv, el("figcaption", { text: `${v.label}: B at dy ${Math.round(t.translate[0])}, dx ${Math.round(t.translate[1])}${t.rotate ? `, ${t.rotate}°` : ""}` }));
      })));
    }
    showButtons.forEach(b => b.classList.toggle("toggled", b.dataset.show === show));
  }
  const showButtons = [["flicker", "Flicker"], ["pair", "One view per version"]].map(([s, label]) =>
    el("button", { type: "button", "data-show": s, text: label, onclick: () => { show = s; build(); } }));
  const drawSel = el("select", {}, el("option", { value: "b", text: "B on top" }), el("option", { value: "a", text: "A on top" }),
    el("option", { value: "blend", text: "50/50 blend" }));
  drawSel.addEventListener("change", () => { mode = drawSel.value; build(); });
  const speed = el("input", { type: "range", min: "150", max: "2000", step: "50", value: String(period) });
  speed.addEventListener("input", () => { period = +speed.value; build(); });
  const latest = ctx.latest;
  const pick = versions.map(v => el("button", {
    type: "button", "data-choice": "version", class: latest && latest.answer === "version" && latest.data.label === v.label ? "chosen" : null,
    text: `${v.label} is right`, onclick: () => ctx.answer("version", { label: v.label }),
  }));
  pick.push(el("button", { type: "button", "data-choice": "all wrong", class: latest && latest.answer === "all wrong" ? "chosen" : null,
    text: "All versions wrong", onclick: () => ctx.answer("all wrong") }));
  const box = el("div", {}, el("h3", { text: `Versions (${versions.map(v => v.label).join(", ")})` }),
    el("div", { class: "bar" }, showButtons, el("label", {}, "Draw", drawSel), el("label", {}, "Frame time", speed)),
    holder, el("div", { class: "bar" }, pick));
  build();
  return box;
}

export function card(q, ctx) {
  const v = (q.payload.versions || []).map(x => x.label);
  return ctx.el("div", { class: "muted", text: `Place B on A${v.length ? `; versions ${v.join(", ")}` : ""}${(q.payload.allow || []).includes("rotate") ? "; rotation allowed" : ""}` });
}
