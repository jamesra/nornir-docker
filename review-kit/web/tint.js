// Colour overlay (James, 2026-12-01): A (or the other pieces) magenta, B (or the selected piece) green, added
// together. Where they match the overlap is grey; any offset shows as magenta and green fringes. The colours come from
// palette.js (blue and orange in the colour-blind mode).
import { COLOURS } from "./palette.js";
export const TINT_A = COLOURS.tintA, TINT_B = COLOURS.tintB;
// What the text calls them (James, 2026-12-03, q000632: the prompt said blue and orange while he saw magenta and
// green). image_overlap's heading and colour key use these; build_questions.py's default prompt names the tints too.
export const TINT_NAME = { [TINT_A]: COLOURS.tintAName, [TINT_B]: COLOURS.tintBName };
// A layer by its role and its colour, "A (magenta)" / "B (green)" (Docs RC review, finding 14: people call magenta
// "purple"; the role letter reads the same whatever the colour is called). Answer values and data keep "a" / "b".
export const roleLabel = side => (side === "a" ? `A (${COLOURS.tintAName})` : `B (${COLOURS.tintBName})`);
// The outlines of A and B (app.css .world img.a / img.b), shown when the colour overlay is off.
export const FRAME_A = { colour: "#4aa3ff", name: "blue" }, FRAME_B = { colour: "#ffb000", name: "orange" };
const cache = new Map();

// A canvas holding img multiplied by colour (keeps grey levels in that colour's channels), made once per image and
// colour. Keeps the image's own transparency: a fragment of several tiles is transparent outside its tiles.
export function tintCanvas(img, colour) {
  const key = img.src + "|" + colour;
  if (!cache.has(key)) {
    const c = document.createElement("canvas");
    c.width = img.naturalWidth; c.height = img.naturalHeight;
    const g = c.getContext("2d");
    g.drawImage(img, 0, 0);
    g.globalCompositeOperation = "multiply";
    g.fillStyle = colour; g.fillRect(0, 0, c.width, c.height);
    g.globalCompositeOperation = "destination-in";
    g.drawImage(img, 0, 0);
    cache.set(key, { canvas: c, url: null });
  }
  return cache.get(key);
}
// The placement views (<img> elements) tint in their display window's filter instead (look.js lookBar opts.tint).
