// Touch widgets for the settings screens. Every control is at least 56 px high (see settings.css).
// Only dropIndex is pure; the rest builds DOM and is exercised by hand on the kiosk.

import { el as h } from "../../dom.js";
import { t } from "../../i18n.js";

export function btn(label, className = "", onTap) {
  const b = h("button", `sbtn ${className}`.trim(), label);
  b.type = "button";
  if (onTap) b.addEventListener("click", onTap);
  return b;
}

// Square arrow/stepper button with an accessible name.
export function iconButton(glyph, ariaLabel, onTap) {
  const b = h("button", "sbtn sq", glyph);
  b.type = "button";
  b.setAttribute("aria-label", ariaLabel);
  b.addEventListener("click", onTap);
  return b;
}

export function chip(label, selected, onTap) {
  const b = h("button", `chip-btn${selected ? " on" : ""}`, label);
  b.type = "button";
  b.setAttribute("aria-pressed", String(selected));
  b.addEventListener("click", onTap);
  return b;
}

export function switchEl(on, onToggle, ariaLabel) {
  const b = h("button", `switch${on ? " on" : ""}`);
  b.type = "button";
  b.setAttribute("role", "switch");
  b.setAttribute("aria-checked", String(on));
  b.setAttribute("aria-label", ariaLabel);
  b.title = on ? t("settings.on") : t("settings.off");
  b.append(h("span", "knob"));
  b.addEventListener("click", onToggle);
  return b;
}

// Two or more big buttons side by side, one selected.
export function segmented(options, value, onPick) {
  const box = h("div", "segmented");
  for (const o of options) {
    const b = h("button", `seg${o.value === value ? " on" : ""}`, o.label);
    b.type = "button";
    b.setAttribute("aria-pressed", String(o.value === value));
    b.addEventListener("click", () => onPick(o.value));
    box.append(b);
  }
  return box;
}

export function stepper({ text, onMinus, onPlus, minusDisabled = false, plusDisabled = false }) {
  const box = h("div", "stepper");
  const minus = iconButton("−", t("display.minus"), onMinus);
  const plus = iconButton("+", t("display.plus"), onPlus);
  minus.disabled = minusDisabled;
  plus.disabled = plusDisabled;
  box.append(minus, h("span", "step-val", text), plus);
  return box;
}

// Index of the slot whose midpoint is nearest to y (all slots the same kind of row).
export function dropIndex(mids, y) {
  let best = 0;
  let bestDist = Infinity;
  mids.forEach((m, i) => {
    const d = Math.abs(m - y);
    if (d < bestDist) {
      bestDist = d;
      best = i;
    }
  });
  return best;
}

// Drag-to-reorder with pointer events on a ".handle" inside each row (touch and mouse alike).
// The row follows the finger; on release onMove(from, to) is called and the caller re-renders.
// The arrow buttons next to every row do the same via the same callback: they are the fallback
// for resistive screens where a precise drag is hard.
export function makeSortable(list, { rowSelector, handleSelector = ".handle", onMove }) {
  list.addEventListener("pointerdown", (e) => {
    const handle = e.target.closest?.(handleSelector);
    if (!handle || (e.pointerType === "mouse" && e.button !== 0)) return;
    const row = handle.closest(rowSelector);
    if (!row) return;
    const rows = [...list.querySelectorAll(rowSelector)];
    const from = rows.indexOf(row);
    if (from < 0) return;
    e.preventDefault();
    const mids = rows.map((r) => {
      const b = r.getBoundingClientRect();
      return b.top + b.height / 2;
    });
    const startY = e.clientY;
    let to = from;
    try {
      handle.setPointerCapture(e.pointerId);
    } catch {
      /* pointer already gone: the drag simply ends on pointerup */
    }
    row.classList.add("dragging");

    const mark = () => rows.forEach((r, i) => r.classList.toggle("drop-target", i === to && to !== from));
    const move = (ev) => {
      const dy = ev.clientY - startY;
      row.style.transform = `translateY(${dy}px)`;
      to = dropIndex(mids, mids[from] + dy);
      mark();
    };
    const finish = (ev) => {
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", finish);
      handle.removeEventListener("pointercancel", finish);
      try {
        handle.releasePointerCapture(e.pointerId);
      } catch {
        /* capture was never taken or is already released */
      }
      row.classList.remove("dragging");
      row.style.transform = "";
      rows.forEach((r) => r.classList.remove("drop-target"));
      if (ev.type === "pointerup" && to !== from) onMove(from, to);
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", finish);
    handle.addEventListener("pointercancel", finish);
  });
}

// Small in-page dialog (not window.confirm: the kiosk browser has no good place for it).
// actions: [{ label, primary?, onTap }]. Returns close().
export function dialog(message, actions) {
  const overlay = h("div", "dialog-overlay");
  const box = h("div", "dialog");
  box.setAttribute("role", "dialog");
  box.setAttribute("aria-modal", "true");
  const close = () => overlay.remove();
  const row = h("div", "dialog-actions");
  for (const a of actions) {
    row.append(
      btn(a.label, a.primary ? "primary" : "", () => {
        close();
        a.onTap?.();
      }),
    );
  }
  box.append(h("p", "", message), row);
  overlay.append(box);
  document.body.append(overlay);
  return close;
}
