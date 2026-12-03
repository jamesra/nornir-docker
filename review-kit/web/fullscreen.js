// Full screen for a placement box: the Fullscreen API, or a fixed overlay where it is missing (iPhone Safari).
// While full, the page's note box and status line move into the box, so a note can be written and "saved" / "NOT
// saved" / "needs a note" is seen without leaving full screen; they go back when it ends.
// In the workspace layout (app.js: image on one side, controls on the other) the whole page goes full screen
// instead, since the stage is no longer inside the box.
export function fullscreenToggle(box0, fullBtn, fit, footer0) {
  const ws = () => document.body.classList.contains("workspace");
  const target = () => (ws() ? document.documentElement : box0);
  const isFull = () => document.fullscreenElement === target() || box0.classList.contains("overlay") || document.body.classList.contains("nohead");
  const overlayOn = on => (ws() ? document.body.classList.toggle("nohead", on) : box0.classList.toggle("overlay", on));
  let box = box0, footer = footer0;
  let home = null;  // [[node, parent, nextSibling]] while the footer is borrowed
  const sync = () => requestAnimationFrame(() => {
    const full = isFull();
    box = box0; footer = ws() ? null : footer0;  // in the workspace the note box is visible anyway
    fullBtn.textContent = full ? "Exit full screen" : "Full screen";
    if (full && footer && !home) {
      home = footer.filter(Boolean).map(n => [n, n.parentNode, n.nextSibling]);
      home.forEach(([n]) => box.append(n));
    } else if (!full && home) {
      [...home].reverse().forEach(([n, parent, next]) => parent && parent.insertBefore(n, next && next.parentNode === parent ? next : null));
      home = null;
    }
    fit();
  });
  fullBtn.addEventListener("click", () => {
    if (isFull()) {
      if (document.fullscreenElement) document.exitFullscreen(); else { overlayOn(false); sync(); }
    } else if (target().requestFullscreen) target().requestFullscreen().catch(() => { overlayOn(true); sync(); });
    else { overlayOn(true); sync(); }
  });
  const onChange = () => { if (!box0.isConnected && !home) document.removeEventListener("fullscreenchange", onChange); else sync(); };
  document.addEventListener("fullscreenchange", onChange);
}
