// Contrast and brightness sliders for image views (James, 2026-12-02: "Contrast needs improvement, or slider
// controls"). They set a CSS filter on the given elements (img or canvas), so they never change answers or data.
// The setting is remembered per browser (localStorage) and shared by every question.
const KEY = "review-kit-look";
const DEFAULT = { contrast: 1, brightness: 1, autoGamma: true };
const users = new Set();  // live apply functions, so sliders on one view move the others

function load() {
  try { return { ...DEFAULT, ...JSON.parse(localStorage.getItem(KEY) || "{}") }; } catch { return { ...DEFAULT }; }
}
let look = load();

function save() { try { localStorage.setItem(KEY, JSON.stringify(look)); } catch { /* private window: per page only */ } }

export function filterText() { return `contrast(${look.contrast}) brightness(${look.brightness})`; }

// Auto gamma (James, 2026-12-03: "gamma anchored to make the most common value 50% gray by default like it is in
// pyre and Viking", with an "Auto Gamma" checkbox that sets gamma 1.0): Pyre's image_contrast.auto_gamma over the
// full 0-255 window. The median pixel (bin 0 and transparent pixels left out: masked and empty borders) is shown at
// mid grey: gamma = log(t) / log(0.5) for the median at fraction t (t kept in 0.02-0.98, gamma in 0.25-4), and
// display = value ** (1 / gamma), done by an SVG gamma filter on the image elements (sRGB, so 8-bit values).
const histograms = new WeakMap();  // image -> 256 bins
function histogram(img) {
  if (histograms.has(img)) return histograms.get(img);
  const bins = new Float64Array(256);
  try {
    const w0 = img.naturalWidth || img.width, h0 = img.naturalHeight || img.height;
    const k = Math.min(1, 512 / Math.max(w0, h0, 1));
    const cv = document.createElement("canvas");
    cv.width = Math.max(1, Math.round(w0 * k)); cv.height = Math.max(1, Math.round(h0 * k));
    const g = cv.getContext("2d", { willReadFrequently: true });
    g.drawImage(img, 0, 0, cv.width, cv.height);
    const d = g.getImageData(0, 0, cv.width, cv.height).data;
    for (let i = 0; i < d.length; i += 4) if (d[i + 3] > 0) bins[Math.max(d[i], d[i + 1], d[i + 2])]++;
  } catch { /* cross-origin image without CORS: no histogram, gamma 1 */ }
  histograms.set(img, bins);
  return bins;
}
export function autoGamma(images) {
  const bins = new Float64Array(256);
  for (const img of images) if (img) histogram(img).forEach((c, i) => { bins[i] += c; });
  let total = 0;
  for (let i = 1; i < 256; i++) total += bins[i];
  if (!total) return 1;
  let run = 0, median = 255;
  for (let i = 1; i < 256; i++) { run += bins[i]; if (run * 2 >= total) { median = i; break; } }
  const t = Math.min(0.98, Math.max(0.02, median / 255));
  return Math.min(4, Math.max(0.25, Math.log(t) / Math.log(0.5)));
}
function gammaFilter(gamma) {
  if (Math.abs(gamma - 1) < 0.005) return "";
  const id = `review-gamma-${Math.round(gamma * 1000)}`;
  if (!document.getElementById(id)) {
    let svg = document.getElementById("review-gamma-filters");
    if (!svg) {
      svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      svg.id = "review-gamma-filters";
      svg.setAttribute("style", "position:absolute;width:0;height:0;overflow:hidden");
      document.body.append(svg);
    }
    const e = (1 / gamma).toFixed(4);
    svg.insertAdjacentHTML("beforeend", `<filter id="${id}" color-interpolation-filters="sRGB"><feComponentTransfer>` +
      ["R", "G", "B"].map(c => `<feFunc${c} type="gamma" amplitude="1" exponent="${e}" offset="0"/>`).join("") +
      "</feComponentTransfer></filter>");
  }
  return `url(#${id})`;
}

// A bar with the sliders, Auto gamma and Reset; targets() returns the elements to filter (re-read on each change,
// so elements created later, such as version canvases, are included). gammaTargets() returns [element, images]
// pairs: each element gets the auto gamma of those images (one gamma for several images keeps a mosaic's pieces
// alike); without it the targets get the gamma of nothing (1).
export function lookBar(el, targets, gammaTargets = () => []) {
  const gammaCache = new Map();  // element -> gamma, recomputed when its image list changes
  const apply = () => {
    const filters = new Map();  // node -> CSS filter; gamma first, then contrast and brightness on the same node
    for (const [node, images] of gammaTargets()) {
      if (!node) continue;
      let g = 1;
      if (look.autoGamma) {
        const key = images.filter(Boolean);
        const hit = gammaCache.get(node);
        if (hit && hit.images.length === key.length && hit.images.every((x, i) => x === key[i])) g = hit.g;
        else { g = autoGamma(key); gammaCache.set(node, { images: key, g }); }
      }
      node.dataset.gamma = g.toFixed(3);
      filters.set(node, gammaFilter(g));
    }
    for (const t of targets()) if (t) filters.set(t, [filters.get(t), filterText()].filter(Boolean).join(" "));
    filters.forEach((f, node) => { node.style.filter = f; });
    sync();
  };
  const autoBox = el("input", { type: "checkbox" });
  autoBox.checked = look.autoGamma;
  autoBox.addEventListener("change", () => { look = { ...look, autoGamma: autoBox.checked }; save(); users.forEach(f => f()); });
  const contrast = el("input", { type: "range", min: "0.5", max: "6", step: "0.1", value: String(look.contrast) });
  const brightness = el("input", { type: "range", min: "0.3", max: "3", step: "0.05", value: String(look.brightness) });
  const sync = () => { contrast.value = String(look.contrast); brightness.value = String(look.brightness); autoBox.checked = look.autoGamma; };
  const change = () => { look = { ...look, contrast: +contrast.value, brightness: +brightness.value }; save(); users.forEach(f => f()); };
  contrast.addEventListener("input", change);
  brightness.addEventListener("input", change);
  users.add(apply);
  requestAnimationFrame(apply);
  return el("div", { class: "bar" },
    el("label", { title: "Show the median pixel at mid grey (gamma), as Pyre and Viking do; off = gamma 1.0" }, autoBox, "Auto gamma"),
    el("label", {}, "Contrast", contrast), el("label", {}, "Brightness", brightness),
    el("button", { type: "button", text: "Reset look", onclick: () => { look = { ...DEFAULT }; save(); users.forEach(f => f()); } }));
}
