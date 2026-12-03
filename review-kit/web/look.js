// Display window for image views, as Pyre's Contrast Adjustment (James, 2026-12-03, Pending 118): min and max
// sliders per image, an Auto button (0.5% of pixels clipped at each end, black borders left out) and Auto gamma
// inside that window. They set an SVG filter on the image elements, so they never change answers or data.
// Windows start at Auto for each question; the Auto gamma checkbox is remembered per browser (localStorage).
const KEY = "review-kit-look";
const AUTO_CLIP = 0.005;          // pyre image_contrast.AUTO_MIN_PERCENTILE / AUTO_MAX_PERCENTILE
const GAMMA_EDGE = 0.02, GAMMA_MIN = 0.25, GAMMA_MAX = 4;  // pyre image_contrast auto_gamma, Viking CrushInfo
const users = new Set();  // live apply functions, so the Auto gamma box on one view moves the others

function loadAutoGamma() {
  try { return JSON.parse(localStorage.getItem(KEY) || "{}").autoGamma !== false; } catch { return true; }
}
let autoGammaOn = loadAutoGamma();
function saveAutoGamma() {
  try { localStorage.setItem(KEY, JSON.stringify({ autoGamma: autoGammaOn })); } catch { /* private window */ }
}

// 256-bin histogram of an image's max(R, G, B), transparent pixels left out; sampled at up to 512 px. An image that
// has not loaded yet gives null (not cached), and the bar re-applies when it loads.
const histograms = new WeakMap();
function histogram(img) {
  if (histograms.has(img)) return histograms.get(img);
  const w0 = img.naturalWidth || img.width, h0 = img.naturalHeight || img.height;
  if (!w0 || !h0 || (img instanceof HTMLImageElement && !img.complete)) return null;
  const bins = new Float64Array(256);
  try {
    const k = Math.min(1, 512 / Math.max(w0, h0));
    const cv = document.createElement("canvas");
    cv.width = Math.max(1, Math.round(w0 * k)); cv.height = Math.max(1, Math.round(h0 * k));
    const g = cv.getContext("2d", { willReadFrequently: true });
    g.drawImage(img, 0, 0, cv.width, cv.height);
    const d = g.getImageData(0, 0, cv.width, cv.height).data;
    for (let i = 0; i < d.length; i += 4) if (d[i + 3] > 0) bins[Math.max(d[i], d[i + 1], d[i + 2])]++;
  } catch { /* cross-origin image without CORS: an empty histogram, so the full window and gamma 1 */ }
  histograms.set(img, bins);
  return bins;
}
function pooled(images) {
  const bins = new Float64Array(256);
  for (const img of images) { const h = img && histogram(img); if (h) h.forEach((c, i) => { bins[i] += c; }); }
  return bins;
}

// Pyre's auto_contrast: min and max at 0.5% and 99.5% of the pixels, bin 0 left out (masked and empty borders put
// most pixels there); the full window when nothing is measured.
export function autoWindow(bins) {
  let total = 0;
  for (let i = 1; i < 256; i++) total += bins[i];
  if (!total) return { lo: 0, hi: 255 };
  let run = 0, lo = 1, hi = 255;
  for (let i = 1; i < 256; i++) { run += bins[i]; if (run >= total * AUTO_CLIP) { lo = i; break; } }
  run = 0;
  for (let i = 255; i >= 1; i--) { run += bins[i]; if (run >= total * AUTO_CLIP) { hi = i; break; } }
  if (hi <= lo) hi = Math.min(255, lo + 1), lo = hi - 1;
  return { lo, hi };
}

// Pyre's auto_gamma: the median pixel inside the window (bin 0 left out) is shown at mid grey; gamma = log(t) /
// log(0.5) for the median at fraction t of the window (t in 0.02-0.98, gamma in 0.25-4); display = t ** (1 / gamma).
export function autoGamma(bins, lo = 0, hi = 255) {
  let total = 0;
  for (let i = Math.max(1, lo); i <= hi; i++) total += bins[i];
  if (!total || !(hi > lo)) return 1;
  let run = 0, median = hi;
  for (let i = Math.max(1, lo); i <= hi; i++) { run += bins[i]; if (run * 2 >= total) { median = i; break; } }
  const t = Math.min(1 - GAMMA_EDGE, Math.max(GAMMA_EDGE, (median - lo) / (hi - lo)));
  return Math.min(GAMMA_MAX, Math.max(GAMMA_MIN, Math.log(t) / Math.log(0.5)));
}

// One SVG filter per window: values below min go black, above max white, gamma in between (a 256-entry table on
// R, G and B, sRGB values as Pyre's shader sees 8-bit levels). Moving a slider rewrites the table in place.
let filterCount = 0;
function makeFilter() {
  let svg = document.getElementById("review-look-filters");
  if (!svg) {
    svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.id = "review-look-filters";
    svg.setAttribute("style", "position:absolute;width:0;height:0;overflow:hidden");
    document.body.append(svg);
  }
  const id = `review-look-${++filterCount}`;
  svg.insertAdjacentHTML("beforeend", `<filter id="${id}" color-interpolation-filters="sRGB"><feComponentTransfer>` +
    ["R", "G", "B"].map(c => `<feFunc${c} type="table" tableValues="0 1"/>`).join("") + "</feComponentTransfer></filter>");
  const funcs = [...document.getElementById(id).querySelectorAll("feFuncR, feFuncG, feFuncB")];
  return {
    url: `url(#${id})`,
    set(lo, hi, gamma) {
      const values = [];
      for (let v = 0; v < 256; v++) {
        const t = Math.min(1, Math.max(0, (v - lo) / (hi - lo)));
        values.push((t ** (1 / gamma)).toFixed(4));
      }
      const text = values.join(" ");
      for (const f of funcs) f.setAttribute("tableValues", text);
    },
  };
}

// A bar with Auto, Auto gamma and one row of min/max sliders per window, for any number of windows. groups() returns
// [label, node, images] entries (re-read on each change, so nodes created later are included): the nodes with one
// label share one window and gamma, measured over its images (one window keeps a mosaic's pieces alike).
// The rows are one grid, so every row's sliders line up (James, 2026-12-03: "the A and B (etc...) slider rows need to
// align on the X axis for however many images need adjusting"); with more than two windows the rows fold behind an
// arrow ("Have an arrow to expand/hide if there are more than two images to adjust"), folded at first.
const FOLD_AFTER = 2;
export function lookBar(el, groups) {
  const windows = new Map();  // label -> { auto, lo, hi, gamma, filter, min, max, readout }
  const rows = el("div", { class: "look-rows" });
  let unfolded = false;
  const toggle = el("button", { type: "button", class: "look-toggle", hidden: true,
    onclick: () => { unfolded = !unfolded; fold(); } });
  const fold = () => {
    const many = windows.size > FOLD_AFTER;
    toggle.hidden = !many;
    rows.hidden = many && !unfolded;
    toggle.textContent = `${many && unfolded ? "▾" : "▸"} ${windows.size} image windows`;
    toggle.setAttribute("aria-expanded", String(!rows.hidden));
  };
  const pending = new WeakSet();
  const apply = () => {
    const byLabel = new Map();
    for (const [label, node, images] of groups()) {
      if (!node) continue;
      if (!byLabel.has(label)) byLabel.set(label, { nodes: [], images: new Set() });
      byLabel.get(label).nodes.push(node);
      for (const img of images) if (img) byLabel.get(label).images.add(img);
    }
    for (const [label, { nodes, images }] of byLabel) {
      let w = windows.get(label);
      if (!w) w = addWindow(label);
      for (const img of images) {
        if (!histogram(img) && !pending.has(img) && img.addEventListener) {
          pending.add(img);
          img.addEventListener("load", () => { pending.delete(img); apply(); }, { once: true });
        }
      }
      const bins = pooled([...images]);
      if (w.auto) Object.assign(w, autoWindow(bins));
      w.gamma = autoGammaOn ? autoGamma(bins, w.lo, w.hi) : 1;
      w.filter.set(w.lo, w.hi, w.gamma);
      w.min.value = String(w.lo); w.max.value = String(w.hi);
      w.readout.textContent = `${w.lo}-${w.hi}, gamma ${w.gamma.toFixed(2)}`;
      for (const node of nodes) {
        node.style.filter = w.filter.url;
        Object.assign(node.dataset, { gamma: w.gamma.toFixed(3), window: `${w.lo}-${w.hi}` });
      }
    }
    autoBox.checked = autoGammaOn;
  };
  const addWindow = label => {
    const min = el("input", { type: "range", min: "0", max: "254", step: "1", value: "0" });
    const max = el("input", { type: "range", min: "1", max: "255", step: "1", value: "255" });
    const w = { auto: true, lo: 0, hi: 255, gamma: 1, filter: makeFilter(), min, max, readout: el("span", { style: "color: var(--muted); font-size: 12px" }) };
    min.addEventListener("input", () => {
      w.auto = false; w.lo = Math.min(+min.value, w.hi - 1); apply();
    });
    max.addEventListener("input", () => {
      w.auto = false; w.hi = Math.max(+max.value, w.lo + 1); apply();
    });
    const tip = "Display window of this image: values below min show black, above max white";
    rows.append(el("span", { class: "look-name", title: tip }, label || "Image"), el("span", { class: "look-unit" }, "min"), min,
      el("span", { class: "look-unit" }, "max"), max, w.readout);
    windows.set(label, w);
    fold();
    return w;
  };
  const autoBox = el("input", { type: "checkbox" });
  autoBox.checked = autoGammaOn;
  autoBox.addEventListener("change", () => { autoGammaOn = autoBox.checked; saveAutoGamma(); users.forEach(f => f()); });
  users.add(apply);
  requestAnimationFrame(apply);
  return el("div", { class: "bar" },
    el("button", { type: "button", text: "Auto", title: "Min and max with 0.5% of the pixels clipped at each end (black borders left out), as Pyre's Auto",
      onclick: () => { windows.forEach(w => { w.auto = true; }); apply(); } }),
    el("label", { title: "Show the median pixel inside the window at mid grey (gamma), as Pyre and Viking do; off = gamma 1.0" }, autoBox, "Auto gamma"),
    toggle, rows);
}
