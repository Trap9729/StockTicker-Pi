import { mergeAlerts, showAlerts } from "./alerts.js";
import { getState, openEvents, reportUiHealthy } from "./api.js";
import { t } from "./i18n.js";
import { helloAction } from "./sync.js";
import { showToast } from "./toast.js";
import { renderBoard } from "./views/board.js";
import { renderStatusbar } from "./views/statusbar.js";

const root = document.getElementById("app");

// Kiosk hygiene: no long-press context menu, and a passive touchstart listener so :active
// press states show on touch.
document.addEventListener("contextmenu", (e) => {
  if (!e.target.closest?.("input, textarea")) e.preventDefault();
});
document.addEventListener("touchstart", () => {}, { passive: true });

let state = null;
let board = null;
let statusbar = null;
let drawTimer = null;
let seenHello = false;

// A burst of events (one quotes + several series + source per poll round) redraws once.
function scheduleDraw() {
  if (drawTimer !== null) return;
  drawTimer = setTimeout(() => {
    drawTimer = null;
    board?.update();
    statusbar?.update();
    showAlerts(state);
  }, 120);
}

function upsertSeries(s) {
  state.series = [...state.series.filter((x) => !(x.symbol === s.symbol && x.period === s.period)), s];
}

// Board and status bar hold the `state` object, so refresh it in place.
async function resync() {
  try {
    Object.assign(state, await getState());
    scheduleDraw();
  } catch (err) {
    console.warn("resync failed", err);
  }
}

function onEvent(ev) {
  if (!state) return;
  switch (ev?.type) {
    case "hello":
      switch (helloAction({ seenHello, loadedVersion: state.version }, ev)) {
        case "reload": // backend updated while the page was open: load the new frontend
          location.reload();
          return;
        case "resync": // stream reconnected: refetch what we may have missed
          resync();
          return;
      }
      seenHello = true;
      return;
    case "quotes":
      Object.assign(state.quotes, ev.quotes);
      break;
    case "series":
      upsertSeries(ev.series);
      break;
    case "source":
      state.source = {
        ok: ev.ok,
        error: ev.error,
        last_ok: ev.last_ok,
        interval_s: ev.interval_s,
        symbol_errors: ev.symbol_errors ?? {},
      };
      break;
    case "settings":
      state.settings = ev.settings;
      break;
    case "alert":
      state.alerts = mergeAlerts(state.alerts, [ev.alert]);
      break;
    case "alerts":
      state.alerts = ev.active;
      break;
    case "alert_summary":
      state.alerts = mergeAlerts(state.alerts, ev.alerts);
      state.summary = ev.alerts.length || null; // own banner line, dismissed independently
      break;
    default:
      return;
  }
  scheduleDraw();
}

function goto(hash) {
  // Settings screens arrive in a later task; the route is already stable.
  location.hash = hash;
}

async function boot() {
  try {
    state = await getState();
  } catch (err) {
    console.warn("state not available yet, retrying", err);
    root.textContent = t("board.loading");
    setTimeout(boot, 2000);
    return;
  }
  root.replaceChildren();
  statusbar = renderStatusbar(root, state, {
    onWifi: () => goto("#/settings/wifi"),
    onSettings: () => goto("#/settings"),
  });
  board = renderBoard(root, state);
  showAlerts(state); // alerts already active at page load

  const notice = { backup: "notice.settings.backup", defaults: "notice.settings.defaults" }[state.settings_source];
  if (notice) showToast(t(notice), 8000);

  openEvents(onEvent);
  // Tell the updater this version rendered: after two frames the first board is on screen.
  requestAnimationFrame(() => requestAnimationFrame(() => reportUiHealthy(state.version)));
}

boot();
