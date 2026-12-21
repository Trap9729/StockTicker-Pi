// Full-screen touch calibration. The backend runs the calibration script and streams which
// corner to touch ({"type":"calibrate","corner":0..3}), then {"done":true} or {"error":"..."}.
// Corner order: 0 top-left, 1 top-right, 2 bottom-right, 3 bottom-left.

import { api } from "../api.js";
import { el as h } from "../dom.js";
import { subscribeEvents } from "../event-hub.js";
import { t } from "../i18n.js";
import { showToast } from "../toast.js";

export const CORNER_CLASSES = ["tl", "tr", "br", "bl"];

// Pure: next view state from one SSE event. Unrelated events leave it untouched.
export function calibrateStep(view, ev) {
  if (ev?.type !== "calibrate") return view;
  if (ev.error) return { ...view, error: String(ev.error), done: false };
  if (ev.done) return { ...view, done: true };
  if (Number.isInteger(ev.corner) && ev.corner >= 0 && ev.corner < CORNER_CLASSES.length) return { ...view, corner: ev.corner };
  return view;
}

// openCalibrate({ onClose }) -> { close() }. Covers the whole screen until finished or cancelled.
export function openCalibrate({ onClose } = {}) {
  const overlay = h("div", "calibrate");
  const cross = h("div", "calibrate-cross");
  cross.hidden = true;
  const center = h("div", "calibrate-center");
  const text = h("p", "calibrate-text", t("calibrate.touch"));
  const cancel = h("button", "sbtn", t("calibrate.cancel"));
  cancel.type = "button";
  center.append(text, cancel);
  overlay.append(cross, center);
  document.body.append(overlay);

  let view = { corner: null, done: false, error: null };
  let closed = false;
  let unsubscribe = () => {};

  function close() {
    if (closed) return;
    closed = true;
    unsubscribe();
    clearTimeout(errorTimer);
    overlay.remove();
    onClose?.();
  }
  let errorTimer = null;

  function draw() {
    if (view.corner !== null) {
      cross.hidden = false;
      cross.className = `calibrate-cross ${CORNER_CLASSES[view.corner]}`;
    }
    if (view.done) {
      showToast(t("calibrate.done"));
      close();
    } else if (view.error) {
      text.textContent = view.error;
      cross.hidden = true;
      clearTimeout(errorTimer);
      errorTimer = setTimeout(close, 3000);
    }
  }

  unsubscribe = subscribeEvents((ev) => {
    view = calibrateStep(view, ev);
    draw();
  });
  cancel.addEventListener("click", async () => {
    try {
      await api("POST", "/api/system/calibrate/cancel");
    } catch (err) {
      console.warn("cancel calibration failed", err);
    }
    close();
  });

  api("POST", "/api/system/calibrate").catch((err) => {
    view = { ...view, error: err?.body?.error ?? t("calibrate.startFailed") };
    draw();
  });
  return { close };
}
