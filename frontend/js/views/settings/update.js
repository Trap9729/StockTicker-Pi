// "Uppdatering": check GitHub for a newer signed release, install it, follow the updater's progress.
// The install itself runs in a separate root-owned service; this screen only asks and reports.

import { api } from "../../api.js";
import { el as h } from "../../dom.js";
import { subscribeEvents } from "../../event-hub.js";
import { t } from "../../i18n.js";
import { frame } from "./screen.js";
import { btn } from "./ui.js";

export const TERMINAL_STATES = ["idle", "done", "failed", "rolled_back"];
export const isBusy = (status) => Boolean(status?.state) && !TERMINAL_STATES.includes(status.state);

// Pure: the status object from the updater ({state, version?, message?}) -> the text to show.
// `fallbackVersion` is used where the updater did not say which version it means.
export function updateText(status, fallbackVersion = "") {
  const version = status?.version || fallbackVersion;
  switch (status?.state) {
    case "requested":
      return t("update.requested");
    case "downloading":
      return t("update.downloading");
    case "verifying":
      return t("update.verifying");
    case "installing":
      return t("update.installing");
    case "switching":
      return t("update.switching");
    case "waiting_health":
      return t("update.waitingHealth");
    case "done":
      return t("update.done", { version });
    case "rolled_back":
      return t("update.rolledBack", { version });
    case "failed":
      return t("update.failed", { message: status.message ?? "" });
    default:
      return ""; // idle, or a state a newer updater invented
  }
}

export function renderUpdate(ctx) {
  const f = frame(ctx, { title: t("update.title"), back: t("settings.back"), backHash: "#/settings", editable: false });
  const current = ctx.state.version;
  const info = h("p", "hint", t("update.current", { version: current }));
  const result = h("p", "update-result");
  const notes = h("pre", "update-notes"); // release notes are plain text: textContent only, never HTML
  const progress = h("p", "update-progress");
  const error = h("p", "error");
  const checkBtn = btn(t("update.check"), "", check);
  const installBtn = btn("", "primary", install);
  installBtn.hidden = true;
  notes.hidden = true;
  const card = h("div", "card");
  card.append(info, result, notes, progress, error, h("div", "button-row"));
  card.lastChild.append(checkBtn, installBtn);
  f.body.append(card);

  let offered = null; // version the install button refers to
  let status = { state: "idle" };

  function showStatus(s) {
    status = s;
    progress.textContent = updateText(s, offered ?? current);
    const busy = isBusy(s);
    checkBtn.disabled = busy;
    installBtn.disabled = busy;
  }

  async function check() {
    error.textContent = "";
    result.textContent = t("update.checking");
    installBtn.hidden = true;
    notes.hidden = true;
    offered = null;
    checkBtn.disabled = true;
    try {
      const r = await api("GET", "/api/update/check");
      if (r.error) {
        result.textContent = "";
        error.textContent = r.error;
      } else if (r.available) {
        offered = r.latest;
        result.textContent = t("update.available", { latest: r.latest, current: r.current });
        notes.textContent = r.notes || "";
        notes.hidden = !r.notes;
        installBtn.textContent = t("update.install", { version: r.latest });
        installBtn.hidden = false;
      } else {
        result.textContent = t("update.upToDate", { version: r.current ?? current });
      }
    } catch {
      result.textContent = "";
      error.textContent = t("update.noContact");
    }
    checkBtn.disabled = isBusy(status);
  }

  async function install() {
    if (!offered) return;
    error.textContent = "";
    installBtn.disabled = checkBtn.disabled = true;
    try {
      showStatus((await api("POST", "/api/update/install", { version: offered })) ?? { state: "downloading" });
    } catch (err) {
      error.textContent = err?.body?.error ?? t("update.startFailed");
      showStatus(status);
    }
  }

  const unsubscribe = subscribeEvents((ev) => {
    if (ev?.type !== "update") return;
    const { type, ...s } = ev;
    showStatus(s);
  });
  // Resume: the page may have been reloaded (or the app restarted) in the middle of an install.
  api("GET", "/api/update/status").then(showStatus, () => {});

  return { root: f.root, destroy: unsubscribe };
}
