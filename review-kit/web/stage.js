// Zoom and pan for a placement stage (image_overlap, layout_merge): a scrolling .stage holding a .world whose
// children sit at (full-res px - world origin) * z.
//   const zs = zoomStage(stage, { origin: () => [y0, x0], getZ: () => z, setZ: v => { z = v; }, layout,
//                                 fitBox: () => [ya, xa, yb, xb] });
// The view keeps z (its layout reads it); zoomStage changes it through setZ and then calls layout().
// fitBox is the full-res box fit() shows whole, centred. stage.refit = fit, for the page (workspace layout).

export function zoomStage(stage, { origin, getZ, setZ, layout, fitBox, rightPan = false }) {
  const abort = new AbortController();
  const signal = abort.signal;
  function centreOn(fy, fx) {
    const [y0, x0] = origin(), z = getZ();
    stage.scrollLeft = (fx - x0) * z - stage.clientWidth / 2;
    stage.scrollTop = (fy - y0) * z - stage.clientHeight / 2;
  }
  function fit() {
    const [ya, xa, yb, xb] = fitBox();
    setZ(0.95 * Math.min((stage.clientWidth || 600) / (xb - xa), (stage.clientHeight || 400) / (yb - ya)));
    layout();
    centreOn((ya + yb) / 2, (xa + xb) / 2);
  }
  // Zoom to nz keeping the stage centre where it is.
  function setZoom(nz) {
    const [y0, x0] = origin(), z = getZ();
    const cx = (stage.scrollLeft + stage.clientWidth / 2) / z + x0, cy = (stage.scrollTop + stage.clientHeight / 2) / z + y0;
    setZ(nz); layout(); centreOn(cy, cx);
  }

  // Wheel (James, 2026-12-02): over an image it zooms about the cursor; anywhere else on the stage it scrolls the
  // page, never the stage itself (pan the stage by its scrollbars or touch). In the workspace layout the page does
  // not scroll, so the wheel zooms anywhere on the stage.
  stage.addEventListener("wheel", e => {
    e.preventDefault();
    if (e.target.tagName !== "IMG" && !document.body.classList.contains("workspace")) { window.scrollBy(0, e.deltaY); return; }
    const [y0, x0] = origin(), z = getZ();
    const r = stage.getBoundingClientRect();
    const fx = (stage.scrollLeft + e.clientX - r.left) / z + x0, fy = (stage.scrollTop + e.clientY - r.top) / z + y0;
    const nz = z * Math.exp(-e.deltaY / 400);
    setZ(nz);
    layout();
    stage.scrollLeft = (fx - x0) * nz - (e.clientX - r.left);
    stage.scrollTop = (fy - y0) * nz - (e.clientY - r.top);
  }, { passive: false, signal });

  // Middle button (James, 2026-12-02): drag pans the whole view, the frames and everything in them together.
  // rightPan: the right button pans too, as in Pyre (section-pair views), with no context menu on the stage.
  let pan = null;
  if (rightPan) stage.addEventListener("contextmenu", e => e.preventDefault(), { signal });
  stage.addEventListener("pointerdown", e => {
    if (e.button !== 1 && !(rightPan && e.button === 2)) return;
    e.preventDefault(); e.stopPropagation();
    stage.setPointerCapture(e.pointerId);
    pan = { id: e.pointerId, x: e.clientX, y: e.clientY, left: stage.scrollLeft, top: stage.scrollTop };
  }, { capture: true, signal });
  stage.addEventListener("pointermove", e => {
    if (!pan || e.pointerId !== pan.id) return;
    stage.scrollLeft = pan.left - (e.clientX - pan.x);
    stage.scrollTop = pan.top - (e.clientY - pan.y);
  }, { signal });
  const endPan = e => { if (pan && e.pointerId === pan.id) pan = null; };
  stage.addEventListener("pointerup", endPan, { signal });
  stage.addEventListener("pointercancel", endPan, { signal });
  stage.addEventListener("mousedown", e => { if (e.button === 1) e.preventDefault(); }, { signal });  // no autoscroll cursor

  stage.refit = fit;  // the page calls it after moving the stage into the workspace layout
  return {
    fit, setZoom, centreOn, signal,
    // Zoom +, Zoom − and Fit buttons.
    zoomButtons(el) {
      return [
        el("button", { type: "button", text: "Zoom +", onclick: () => setZoom(getZ() * 1.5) }),
        el("button", { type: "button", text: "Zoom −", onclick: () => setZoom(getZ() / 1.5) }),
        el("button", { type: "button", text: "Fit", onclick: fit }),
      ];
    },
    dispose() { abort.abort(); },
  };
}
