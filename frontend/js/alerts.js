// Price-limit alerts: banner text, de-duplication and the tap-to-dismiss banner.
// Importable in Node without a DOM: DOM nodes are only created inside showAlerts().

import { ackAlert } from "./api.js";
import { el as h } from "./dom.js";
import { fmtPrice } from "./format.js";
import { t } from "./i18n.js";

export function bannerText(alert) {
  const name = alert.name || alert.symbol || "";
  return `${name} ${t(alert.direction === "above" ? "alert.above" : "alert.below")} ${fmtPrice(alert.level)}`;
}

export function summaryText(n) {
  return t("alert.summary", { n });
}

// SSE can deliver the same alert twice (an `alert` event, then the morning summary, then a
// reconnect resync). Keep one per id; the incoming version wins and goes last.
export function mergeAlerts(existing, incoming) {
  const ids = new Set(incoming.map((a) => a.id));
  return [...(existing ?? []).filter((a) => !ids.has(a.id)), ...incoming];
}

// What the banner shows, as a string: the DOM is rebuilt only when this changes, so a redraw
// triggered by a quote event never replaces the button under a finger.
export function bannerKey({ alerts, summary } = {}) {
  return `${summary || 0}#${(alerts ?? []).map((a) => `${a.id}:${a.direction}:${a.level}`).join("|")}`;
}

let layer = null;
let shownKey = null;

// showAlerts(state, root): redraws the banner stack from state.alerts (newest on top) and
// state.summary (number of alerts released in the morning summary, or null). Tapping an alert
// acks it and removes it at once; the `alerts` event from the server then confirms. Tapping
// the summary only dismisses the summary line.
export function showAlerts(state, root = document.getElementById("app")) {
  if (!layer) {
    layer = h("div", "alert-layer");
    layer.setAttribute("role", "alert");
  }
  if (layer.parentNode !== root) root.append(layer);
  const key = bannerKey(state);
  if (key === shownKey) return;
  shownKey = key;

  const lines = [];
  if (state.summary) {
    const b = h("button", "banner summary", summaryText(state.summary));
    b.type = "button";
    b.addEventListener("click", () => {
      state.summary = null;
      showAlerts(state, root);
    });
    lines.push(b);
  }
  for (const alert of [...(state.alerts ?? [])].reverse()) {
    const b = h("button", `banner ${alert.direction === "above" ? "up" : "down"}`, bannerText(alert));
    b.type = "button";
    b.addEventListener("click", () => {
      state.alerts = state.alerts.filter((a) => a.id !== alert.id);
      showAlerts(state, root);
      ackAlert(alert.id).catch((err) => console.warn("alert ack failed", err));
    });
    lines.push(b);
  }
  layer.replaceChildren(...lines);
}
