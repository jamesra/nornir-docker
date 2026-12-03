// Full screen for a placement box: the Fullscreen API, or a fixed overlay where it is missing (iPhone Safari).
// While full, the page's note box and status line move into the box, so a note can be written and "saved" / "NOT
// saved" / "needs a note" is seen without leaving full screen; they go back when it ends.
export function fullscreenToggle(box, fullBtn, fit, footer) {
  const isFull = () => document.fullscreenElement === box || box.classList.contains("overlay");
  let home = null;  // [[node, parent, nextSibling]] while the footer is borrowed
  const sync = () => requestAnimationFrame(() => {
    const full = isFull();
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
      if (document.fullscreenElement) document.exitFullscreen(); else { box.classList.remove("overlay"); sync(); }
    } else if (box.requestFullscreen) box.requestFullscreen().catch(() => { box.classList.add("overlay"); sync(); });
    else { box.classList.add("overlay"); sync(); }
  });
  const onChange = () => { if (!box.isConnected && !home) document.removeEventListener("fullscreenchange", onChange); else sync(); };
  document.addEventListener("fullscreenchange", onChange);
}
