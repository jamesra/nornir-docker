// Colours that carry meaning, in one place (James, 2026-12-05: "Just have a color-blind mode, and we'll fix it if
// user's complain"). The default set is the site's colours as they were; the colour-blind set swaps every red/green
// and magenta/green pair for Okabe-Ito colours (blue #0072B2, orange #E69F00, vermillion #D55E00). The mode is a
// header checkbox, remembered per browser (localStorage); changing it reloads the page.
// JS views read COLOURS; app.css reads the CSS variables set here (--seam, --removed, --selected, and --ok/--warn in
// the colour-blind set).
const KEY = "review-kit-colour-blind";
const OKABE = { blue: "#0072B2", sky: "#56B4E9", orange: "#E69F00", vermillion: "#D55E00" };

const SETS = {
  normal: {
    tintA: "#ff00ff", tintAName: "magenta",       // colour overlay: A (image_overlap), the other pieces (layout_merge)
    tintB: "#00ff00", tintBName: "green",         // B, the selected piece
    seam: "#ff1744",                              // seam-mark rings
    removed: "#ff1744",                           // layout_merge's X over a removed piece
    selected: "#00c853",                          // layout_merge's outline of the selected pieces
    kept: "rgba(120,220,120,.7)", keptBar: "rgba(90,180,90,.9)", keptName: "green",                       // prune
    pruned: "rgba(255,80,80,.9)", prunedFill: "rgba(200,0,0,.55)", prunedBar: "rgba(200,0,0,.8)", prunedName: "red",
  },
  colourBlind: {
    tintA: OKABE.blue, tintAName: "blue",         // A blue and B orange, as image_overlap's A and B tile outlines
    tintB: OKABE.orange, tintBName: "orange",
    seam: OKABE.vermillion,
    removed: OKABE.vermillion,
    selected: OKABE.orange,
    kept: OKABE.blue, keptBar: OKABE.blue, keptName: "blue",
    pruned: OKABE.vermillion, prunedFill: "rgba(213,94,0,.55)", prunedBar: OKABE.vermillion, prunedName: "vermillion",
    ok: OKABE.blue, okDark: OKABE.sky, warn: OKABE.vermillion,   // answered / saved vs error text and borders
  },
};

function load() { try { return localStorage.getItem(KEY) === "1"; } catch { return false; } }
export const colourBlind = load();
export const COLOURS = colourBlind ? SETS.colourBlind : SETS.normal;

/** Turn the mode on or off for this browser and reload, so every view redraws in the new colours. */
export function setColourBlind(on) {
  try { localStorage.setItem(KEY, on ? "1" : "0"); } catch { /* private window: not remembered */ }
  location.reload();
}

(function applyCss() {
  const s = document.documentElement.style;
  s.setProperty("--seam", COLOURS.seam);
  s.setProperty("--removed", COLOURS.removed);
  s.setProperty("--selected", COLOURS.selected);
  if (colourBlind) {
    const dark = window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches;
    s.setProperty("--ok", dark ? COLOURS.okDark : COLOURS.ok);
    s.setProperty("--warn", COLOURS.warn);
  }
  document.documentElement.classList.toggle("colour-blind", colourBlind);
})();

// A colour an agent chose (overlay shapes): in the colour-blind mode red-ish becomes vermillion and green-ish blue
// (questions draw red where a seam got worse, green where it got better); otherwise, and for other colours, as given.
let probe = null;
function rgbaOf(css) {
  probe = probe || document.createElement("canvas").getContext("2d");
  probe.fillStyle = "#010203";
  probe.fillStyle = css;   // an unknown colour leaves the probe value
  const v = probe.fillStyle;
  if (v === "#010203") return null;
  if (v[0] === "#") return [1, 3, 5].map(i => parseInt(v.slice(i, i + 2), 16)).concat(1);
  const m = v.match(/rgba?\(([^)]+)\)/);
  return m ? m[1].split(",").map(Number).concat(1).slice(0, 4) : null;
}
export function agentColour(css) {
  if (!colourBlind || !css) return css;
  const c = rgbaOf(css);
  if (!c) return css;
  const [r, g, b] = c.slice(0, 3).map(x => x / 255), mx = Math.max(r, g, b), mn = Math.min(r, g, b), d = mx - mn;
  const l = (mx + mn) / 2, sat = d ? d / (1 - Math.abs(2 * l - 1)) : 0;
  if (sat < 0.3 || l < 0.12 || l > 0.92) return css;   // greys, near black and near white stay
  const h = (mx === r ? ((g - b) / d + 6) % 6 : mx === g ? (b - r) / d + 2 : (r - g) / d + 4) * 60;
  const to = h >= 330 || h < 25 ? OKABE.vermillion : h >= 75 && h <= 165 ? OKABE.blue : null;
  if (!to) return css;
  if (c[3] >= 1) return to;
  const [R, G, B] = [1, 3, 5].map(i => parseInt(to.slice(i, i + 2), 16));
  return `rgba(${R},${G},${B},${c[3]})`;
}
