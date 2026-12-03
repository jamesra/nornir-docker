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

// Arrow keys nudge the selection by one step, Shift by ten (with pyre: Pyre's steps, Shift ×5, Ctrl ×25, both ×125),
// wherever the focus is (James, 2026-12-03: "I need arrow
// keys to nudge the selected tile/mosaic"; they only worked with the stage focused, and a click on a piece button or
// the note moved the focus away), except while typing in a text box. Listens on the document while target is on
// the page.
const typing = t => t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) && !/^(button|checkbox|radio|range)$/.test(t.type || ""));
export function arrowKeys(target, nudge, signal, { pyre = false } = {}) {
  const onKey = e => {
    if (!target.isConnected) { document.removeEventListener("keydown", onKey); return; }  // the page moved on
    const k = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[e.key];
    if (!k || (e.ctrlKey && !pyre) || e.metaKey || e.altKey || typing(e.target)) return;
    e.preventDefault();
    const m = pyre ? (e.shiftKey ? 5 : 1) * (e.ctrlKey ? 25 : 1) : (e.shiftKey ? 10 : 1);
    nudge(k[0] * m, k[1] * m);
  };
  document.addEventListener("keydown", onKey, { signal });
}

// A one-letter shortcut that clicks button (unless disabled), on the same terms as arrowKeys: anywhere but a text box,
// no Ctrl/Alt/Meta, while the button is on the page.
export function keyButton(letter, button, signal) {
  const onKey = e => {
    if (!button.isConnected) { document.removeEventListener("keydown", onKey); return; }
    if (e.key.toLowerCase() !== letter || e.ctrlKey || e.metaKey || e.altKey || e.repeat || typing(e.target)) return;
    e.preventDefault();
    if (!button.disabled) button.click();
  };
  document.addEventListener("keydown", onKey, { signal });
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
