// Controls shared by the placement views (image_overlap, layout_merge).

// Nudge step in full-res px: about 2 screen px at zoom z, at least 1.
export const nudgeStep = z => Math.max(1, Math.round(2 / z));

// The ↑ ← → ↓ pad; nudge(dy, dx) moves by that many steps.
export function nudgePad(el, nudge) {
  return el("div", { class: "nudge" },
    el("span"), el("button", { type: "button", text: "↑", onclick: () => nudge(-1, 0) }), el("span"),
    el("button", { type: "button", text: "←", onclick: () => nudge(0, -1) }), el("span"),
    el("button", { type: "button", text: "→", onclick: () => nudge(0, 1) }),
    el("span"), el("button", { type: "button", text: "↓", onclick: () => nudge(1, 0) }), el("span"));
}

// Arrow keys on target nudge by one step, Shift by ten.
export function arrowKeys(target, nudge, signal) {
  target.addEventListener("keydown", e => {
    const k = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[e.key];
    if (k) { e.preventDefault(); nudge(k[0] * (e.shiftKey ? 10 : 1), k[1] * (e.shiftKey ? 10 : 1)); }
  }, { signal });
}

// A button that hides something only while held: setVisible(false) on press, setVisible(true) on release.
export function holdButton(el, attrs, setVisible) {
  const b = el("button", { type: "button", ...attrs });
  b.addEventListener("pointerdown", () => setVisible(false));
  ["pointerup", "pointerleave", "pointercancel"].forEach(ev => b.addEventListener(ev, () => setVisible(true)));
  return b;
}

// Drag on node with one undo step per drag. begin(e) decides whether a press starts a drag (it may do other work
// and return false); move(dy, dx) gets the screen px moved since the press. The undo step is pushed on the first move,
// so a click that does not move leaves none.
export function dragMove(node, { begin, move }, undo, signal) {
  let drag = null;
  node.addEventListener("pointerdown", e => {
    if (!begin(e)) return;
    e.preventDefault();
    node.setPointerCapture(e.pointerId);
    drag = { id: e.pointerId, x: e.clientX, y: e.clientY, pushed: false };
  }, { signal });
  node.addEventListener("pointermove", e => {
    if (!drag || e.pointerId !== drag.id) return;
    if (!drag.pushed) { undo.push(); drag.pushed = true; }
    move(e.clientY - drag.y, e.clientX - drag.x);
  }, { signal });
  const end = e => { if (drag && e.pointerId === drag.id) drag = null; };
  node.addEventListener("pointerup", end, { signal });
  node.addEventListener("pointercancel", end, { signal });
}
