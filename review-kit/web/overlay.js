// Overlay layer for image views (James, 2026-12-03, q000701: "we need to add a mechanism to questions with images
// for an overlay layer ... This allows the agent to highlight regions, such as seams that got worse").
// A payload gives a frame (or image) an optional `overlay`: shapes {type: line | polyline | circle | rect | text,
// points: [[y, x], ...] in that frame's full-res px, r (circle radius, full-res px), colour, label, width (screen px)}.
// It is drawn as an SVG over the view's canvas, following its pan and zoom with a constant stroke width on screen.
// Short labels sit beside their shape; every label shows on hover or tap. "Show overlay" hides it; the choice is
// remembered per browser (localStorage), like look.js's Auto gamma.
import { agentColour } from "./palette.js";
const SVG = "http://www.w3.org/2000/svg";
const KEY = "review-kit-overlay";
const SHORT = 16;      // labels up to this many characters are drawn beside the shape
const HIT_PX = 8;      // a tap or hover this close to a shape (screen px) shows its label
const users = new Set();

function loadShown() {
  try { return JSON.parse(localStorage.getItem(KEY) || "{}").shown !== false; } catch { return true; }
}
let shown = loadShown();

/** The "Show overlay" checkbox; null when no shape list is given. onChange redraws the views. */
export function overlayToggle(el, any, onChange) {
  if (!any) return null;
  const box = el("input", { type: "checkbox" });
  box.checked = shown;
  const apply = () => { box.checked = shown; onChange(); };
  users.add(apply);
  box.addEventListener("change", () => {
    shown = box.checked;
    try { localStorage.setItem(KEY, JSON.stringify({ shown })); } catch { /* private window */ }
    users.forEach(f => f());
  });
  return el("label", { class: "overlay-toggle" }, box, "Show overlay");
}

/** An overlay for one canvas: call draw(shapes, map) after each canvas draw, where map([y, x]) gives CSS px in the
 * canvas and scale is CSS px per full-res px; hit(x, y) (CSS px in the canvas) gives the shape there, or null. */
export function overlayLayer(cv) {
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("class", "overlay");
  const tip = document.createElement("span");   // not a div: the workspace sizes the viewer's div children
  tip.className = "overlay-tip";
  tip.hidden = true;
  let placed = [];   // [shape, screen points, screen radius]

  function mount() {
    const parent = cv.parentElement;
    if (!parent) return;
    if (svg.parentElement !== parent) {
      if (getComputedStyle(parent).position === "static") parent.style.position = "relative";
      parent.append(svg, tip);
    }
    Object.assign(svg.style, { left: `${cv.offsetLeft}px`, top: `${cv.offsetTop}px`, width: `${cv.offsetWidth}px`, height: `${cv.offsetHeight}px` });
  }

  function node(tag, attrs) {
    const n = document.createElementNS(SVG, tag);
    for (const [k, v] of Object.entries(attrs)) if (v !== undefined && v !== null) n.setAttribute(k, String(v));
    return n;
  }

  function draw(shapes, map, scale) {
    mount();
    svg.replaceChildren();
    placed = [];
    tip.hidden = true;
    svg.style.display = shown && shapes && shapes.length ? "" : "none";
    if (!shown || !shapes) return;
    for (const s of shapes) {
      const pts = (s.points || []).map(map);
      if (!pts.length) continue;
      // the agent's colour; in the colour-blind mode red-ish shows vermillion and green-ish blue (palette.js)
      const colour = agentColour(s.colour) || "#ffeb3b", width = s.width || 2;
      const style = { stroke: colour, "stroke-width": width, fill: "none", "stroke-linejoin": "round", "stroke-linecap": "round" };
      let r = 0, shape = null;
      if (s.type === "circle") {
        r = Math.max(4, (s.r || 0) * scale);
        shape = node("circle", { cx: pts[0][0], cy: pts[0][1], r, ...style });
      } else if (s.type === "rect" && pts.length >= 2) {
        const [a, b] = pts;
        shape = node("rect", { x: Math.min(a[0], b[0]), y: Math.min(a[1], b[1]), width: Math.abs(b[0] - a[0]), height: Math.abs(b[1] - a[1]), ...style });
      } else if ((s.type === "line" || s.type === "polyline") && pts.length >= 2) {
        shape = node("polyline", { points: pts.map(p => p.join(",")).join(" "), ...style });
      } else if (s.type !== "text") continue;
      if (shape) {
        const title = s.label ? node("title", {}) : null;
        if (title) { title.textContent = s.label; shape.append(title); }
        svg.append(shape);
      }
      const label = s.label || "";
      if (s.type === "text" || (label && label.length <= SHORT)) {
        const [x, y] = s.type === "circle" ? [pts[0][0] + r + 4, pts[0][1] + 4] : s.type === "text" ? pts[0] : [pts[0][0] + 6, pts[0][1] - 6];
        const t = node("text", { x, y, fill: colour, class: "overlay-label" });
        t.textContent = label;
        svg.append(t);
      }
      placed.push([s, pts, r]);
    }
  }

  function segDist(p, a, b) {
    const dx = b[0] - a[0], dy = b[1] - a[1], L = dx * dx + dy * dy;
    const u = L ? Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L)) : 0;
    return Math.hypot(p[0] - a[0] - u * dx, p[1] - a[1] - u * dy);
  }

  /** The labelled shape at canvas CSS px (x, y), or null; shows its label there (hides it on null). */
  function hit(x, y) {
    let best = null, bestD = HIT_PX;
    if (shown) {
      for (const [s, pts, r] of placed) {
        if (!s.label) continue;
        const p = [x, y];
        let d;
        if (s.type === "circle") d = Math.max(0, Math.hypot(x - pts[0][0], y - pts[0][1]) - r);
        else if (s.type === "rect" && pts.length >= 2) {
          const [a, b] = pts;
          const inside = x >= Math.min(a[0], b[0]) && x <= Math.max(a[0], b[0]) && y >= Math.min(a[1], b[1]) && y <= Math.max(a[1], b[1]);
          d = inside ? 0 : Math.min(...[[a, [b[0], a[1]]], [[b[0], a[1]], b], [b, [a[0], b[1]]], [[a[0], b[1]], a]].map(([u, w]) => segDist(p, u, w)));
        } else if (pts.length >= 2) d = Math.min(...pts.slice(1).map((q, i) => segDist(p, pts[i], q)));
        else d = Math.hypot(x - pts[0][0], y - pts[0][1]);
        if (d <= bestD) { best = s; bestD = d; }
      }
    }
    tip.hidden = !best;
    if (best) {
      tip.textContent = best.label;
      Object.assign(tip.style, { left: `${cv.offsetLeft + x + 12}px`, top: `${cv.offsetTop + y + 12}px` });
    }
    return best;
  }

  return { draw, hit };
}
