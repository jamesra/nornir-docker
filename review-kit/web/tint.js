// Colour overlay (James, 2026-12-01): A (or the other pieces) magenta, B (or the selected piece) green, added
// together. Where they match the overlap is grey; any offset shows as magenta and green fringes.
export const MAGENTA = "#ff00ff", GREEN = "#00ff00";
// What the text calls them (James, 2026-12-03, q000632: the prompt said blue and orange while he saw magenta and
// green). image_overlap's heading and colour key use these; build_questions.py's default prompt names the tints too.
export const TINT_NAME = { [MAGENTA]: "magenta", [GREEN]: "green" };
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

// Promise of an object URL of the tinted image (for <img>), made once per image and colour.
export function tintUrl(img, colour) {
  const t = tintCanvas(img, colour);
  // A linked image from another host taints the canvas (no read-back): show it untinted then.
  if (!t.url) {
    t.url = new Promise(resolve => {
      try { t.canvas.toBlob(b => resolve(b ? URL.createObjectURL(b) : img.src), "image/png"); } catch { resolve(img.src); }
    });
  }
  return t.url;
}
