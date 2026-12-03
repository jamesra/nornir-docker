// Undo / redo for the placement views (James, 2026-12-02: "I need CTRL+Z to work when adjusting layouts of mosaics
// and tiles"). A view calls push() before each change (a drag, a nudge, a group, a mark...); Ctrl+Z restores the
// state before it, Ctrl+Y or Ctrl+Shift+Z redoes. Keys typed in a text box (the note) keep their own undo.
const LIMIT = 200;

export function undoStack(snapshot, restore, isLive) {
  const done = [], undone = [];
  let buttons = [];
  const sync = () => buttons.forEach(([b, list]) => { b.disabled = !list.length; });
  const stack = {
    push() { done.push(snapshot()); if (done.length > LIMIT) done.shift(); undone.length = 0; sync(); },
    undo() { if (!done.length) return; undone.push(snapshot()); restore(done.pop()); sync(); },
    redo() { if (!undone.length) return; done.push(snapshot()); restore(undone.pop()); sync(); },
    // Undo and Redo buttons, for phones and for anyone who prefers them.
    buttons(el) {
      const u = el("button", { type: "button", text: "Undo", title: "Ctrl+Z", onclick: () => stack.undo() });
      const r = el("button", { type: "button", text: "Redo", title: "Ctrl+Y or Ctrl+Shift+Z", onclick: () => stack.redo() });
      buttons = [[u, done], [r, undone]];
      sync();
      return [u, r];
    },
  };
  function onKey(e) {
    if (!isLive()) { document.removeEventListener("keydown", onKey); return; }  // the page moved on
    const t = e.target;
    if (t && (t.tagName === "TEXTAREA" || (t.tagName === "INPUT" && t.type !== "range") || t.isContentEditable)) return;
    if (!(e.ctrlKey || e.metaKey)) return;
    const k = e.key.toLowerCase();
    if (k === "z" && !e.shiftKey) { e.preventDefault(); stack.undo(); }
    else if (k === "y" || (k === "z" && e.shiftKey)) { e.preventDefault(); stack.redo(); }
  }
  document.addEventListener("keydown", onKey);
  return stack;
}
