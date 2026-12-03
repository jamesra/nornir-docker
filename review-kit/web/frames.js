// Frame colours (James, 2026-12-03): "When showing frames with different sources (layout, relaxed, fixed, etc...)
// each frame should have a distinct color of border that also changes with the frame. The border color matches
// appearances of that frame in the UI, in particular the options to choose which image alignment the user is
// selecting to answer the question."
// One palette for approve_images frames and image_overlap / layout_merge versions, given out in payload order, so a
// label has one colour everywhere in its question: the view's border, chips, version buttons, answer options and the
// label drawn on the view. The colours stay clear of the colour overlay's tints (magenta, green) and image_overlap's
// tile outlines (blue, orange) in tint.js, read on the dark stage, and differ in lightness as well as hue so they
// stay apart for the common colour-vision deficiencies. Past 8 labels the colours repeat with a dashed border.
export const PALETTE = [
  { colour: "#ffe000", name: "gold" },
  { colour: "#00e5ff", name: "cyan" },
  { colour: "#ffffff", name: "white" },
  { colour: "#ff3b3b", name: "red" },
  { colour: "#b47cff", name: "violet" },
  { colour: "#d2a679", name: "tan" },
  { colour: "#8f979c", name: "grey" },
  { colour: "#ff9ecf", name: "pink" },
];

/** Colours for the labels, in order: Map label -> {colour, name, dashed, index}. A repeated label keeps its first. */
export function frameColours(labels) {
  const out = new Map();
  for (const label of labels) {
    if (out.has(label)) continue;
    const i = out.size, p = PALETTE[i % PALETTE.length];
    out.set(label, { ...p, dashed: i >= PALETTE.length, index: i });
  }
  return out;
}

/** Give node the frame's colour as --frame (and the dashed class past 8); null clears it. */
export function paintFrame(node, style) {
  if (!node) return node;
  node.style.setProperty("--frame", style ? style.colour : "transparent");
  node.classList.toggle("frame-dashed", !!(style && style.dashed));
  if (style) node.dataset.frameColour = style.colour; else delete node.dataset.frameColour;
  return node;
}

const word = s => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** The frame label a choice belongs to: its own `frame` field, else the one frame its label or value names, by the
 * whole label or, failing that, by its short name (the label before " (", e.g. "relaxed" for "relaxed (offsets +
 * translate + grid)"), as a whole word; a name inside a longer matching name counts as the longer one. null when the
 * choice names no frame or several. */
export function choiceFrame(choice, colours) {
  if (choice.frame != null) return colours.has(choice.frame) ? choice.frame : null;
  const text = `${choice.label || ""} ${choice.value || ""}`;
  const named = names => {
    let hits = names.filter(([n]) => n && new RegExp(`(^|[^A-Za-z0-9_])${word(n)}($|[^A-Za-z0-9_])`, "i").test(text));
    hits = hits.filter(([n]) => !hits.some(([o]) => o !== n && o.toLowerCase().includes(n.toLowerCase())));
    const labels = [...new Set(hits.map(([, l]) => l))];
    return labels.length === 1 ? labels[0] : labels.length ? undefined : null;   // undefined: several
  };
  const labels = [...colours.keys()];
  const full = named(labels.map(l => [l, l]));
  if (full !== null) return full || null;
  return named(labels.map(l => [l.split(" (")[0].trim(), l]).filter(([n], _, all) => all.filter(([o]) => o === n).length === 1)) || null;
}

/** Draw a frame's label in the view's top-left corner: a dark box, a colour bar and the label in the frame's colour. */
export function drawFrameLabel(g, label, style, px, k = 1) {
  g.save();
  g.font = `bold ${px * k}px system-ui, sans-serif`;
  const pad = 6 * k, h = px * k * 1.6, bar = 6 * k;
  g.fillStyle = "rgba(0,0,0,.65)"; g.fillRect(pad, pad, g.measureText(label).width + bar + 3 * pad, h);
  g.fillStyle = style ? style.colour : "#ffeb3b";
  g.fillRect(pad, pad, bar, h);
  g.fillText(label, 2 * pad + bar, pad + h * 0.72);
  g.restore();
}
