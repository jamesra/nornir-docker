// Contrast and brightness sliders for image views (James, 2026-12-02: "Contrast needs improvement, or slider
// controls"). They set a CSS filter on the given elements (img or canvas), so they never change answers or data.
// The setting is remembered per browser (localStorage) and shared by every question.
const KEY = "review-kit-look";
const DEFAULT = { contrast: 1, brightness: 1 };
const users = new Set();  // live apply functions, so sliders on one view move the others

function load() {
  try { return { ...DEFAULT, ...JSON.parse(localStorage.getItem(KEY) || "{}") }; } catch { return { ...DEFAULT }; }
}
let look = load();

function save() { try { localStorage.setItem(KEY, JSON.stringify(look)); } catch { /* private window: per page only */ } }

export function filterText() { return `contrast(${look.contrast}) brightness(${look.brightness})`; }

// A bar with the two sliders and Reset; targets() returns the elements to filter (re-read on each change, so
// elements created later, such as version canvases, are included).
export function lookBar(el, targets) {
  const apply = () => { for (const t of targets()) if (t) t.style.filter = filterText(); sync(); };
  const contrast = el("input", { type: "range", min: "0.5", max: "6", step: "0.1", value: String(look.contrast) });
  const brightness = el("input", { type: "range", min: "0.3", max: "3", step: "0.05", value: String(look.brightness) });
  const sync = () => { contrast.value = String(look.contrast); brightness.value = String(look.brightness); };
  const change = () => { look = { contrast: +contrast.value, brightness: +brightness.value }; save(); users.forEach(f => f()); };
  contrast.addEventListener("input", change);
  brightness.addEventListener("input", change);
  users.add(apply);
  requestAnimationFrame(apply);
  return el("div", { class: "bar" },
    el("label", {}, "Contrast", contrast), el("label", {}, "Brightness", brightness),
    el("button", { type: "button", text: "Reset look", onclick: () => { look = { ...DEFAULT }; save(); users.forEach(f => f()); } }));
}
