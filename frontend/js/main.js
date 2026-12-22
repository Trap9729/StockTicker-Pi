import { mergeAlerts, showAlerts } from "./alerts.js";
import { api, getState, openEvents, reportUiHealthy } from "./api.js";
import { emitEvent } from "./event-hub.js";
import { t } from "./i18n.js";
import { initKeyboard } from "./keyboard.js";
import { isKioskHost } from "./keyboard-logic.js";
import { createNightOverlay } from "./night-overlay.js";
import { createPortalBar } from "./portal-bar.js";
import { helloAction } from "./sync.js";
import { showToast } from "./toast.js";
import { createWifiStore } from "./wifi-state.js";
import { renderBoard } from "./views/board.js";
import { renderSettings } from "./views/settings/index.js";
import { parseRoute } from "./views/settings/route.js";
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
let settingsView = null; // while a settings route is open the board is torn down (no timers, no charts)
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

const night = createNightOverlay({ wake: wakeDisplay });

async function wakeDisplay() {
  try {
    await api("POST", "/api/display/wake");
  } catch (err) {
    console.warn("wake failed", err); // the overlay stays: tap again
    return;
  }
  // Also covers a "night" event lost while the stream was down.
  if (state) state.night = "day";
  night.set("day");
}

const wifiStore = createWifiStore({
  state: () => state,
  get: () => api("GET", "/api/wifi"),
  onChange: (status) => {
    statusbar?.update();
    emitEvent({ type: "wifi", status }); // the Wi-Fi settings screen, when open
  },
});

function refreshWifi() {
  wifiStore.refresh().catch((err) => console.warn("wifi status not available", err));
}

// The "Klar" bar over the hotel login window: it lives on <body>, outside the screens.
const portalBar = createPortalBar({
  api,
  onClosed: refreshWifi, // most likely logged in now: do not wait for the next periodic check
  onError: () => showToast(t("wifi.portalFailed")),
});

const wifi = { refresh: () => wifiStore.refresh(), set: wifiStore.set, openPortal: () => portalBar.open() };

function upsertSeries(s) {
  state.series = [...state.series.filter((x) => !(x.symbol === s.symbol && x.period === s.period)), s];
}

// Board and status bar hold the `state` object, so refresh it in place.
async function resync() {
  try {
    Object.assign(state, await getState());
    night.set(state.night);
    scheduleDraw();
    refreshWifi();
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
      settingsView?.rebase();
      break;
    case "wifi":
      wifiStore.set(ev.status);
      return;
    case "night":
      state.night = ev.state;
      night.set(ev.state);
      return;
    case "clock":
      state.time_synced = ev.synced;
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
      emitEvent(ev); // update progress, calibration steps: whoever has that screen open
      return;
  }
  scheduleDraw();
}

function goto(hash) {
  location.hash = hash;
}

function mountBoard() {
  root.replaceChildren();
  statusbar = renderStatusbar(root, state, {
    onWifi: () => goto("#/settings/wifi"),
    onSettings: () => goto("#/settings"),
  });
  board = renderBoard(root, state);
  showAlerts(state); // alerts already active at page load
}

function unmountBoard() {
  board?.destroy();
  statusbar?.destroy();
  board = null;
  statusbar = null;
}

// Hash router: board at #/, settings screens under #/settings. Entering settings destroys the
// board (its page timer and uPlot charts); leaving rebuilds it from the live state.
function applyRoute() {
  if (!state) return;
  const route = parseRoute(location.hash);
  if (route.name === "board") {
    if (!settingsView) {
      if (!board) mountBoard();
      return;
    }
    settingsView.destroy();
    settingsView = null;
    mountBoard();
    return;
  }
  if (!settingsView) {
    unmountBoard();
    settingsView = renderSettings(root, state, { wifi });
  }
  settingsView.show(route);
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
  applyRoute();
  night.set(state.night);
  window.addEventListener("hashchange", applyRoute);

  const notice = { backup: "notice.settings.backup", defaults: "notice.settings.defaults" }[state.settings_source];
  if (notice) showToast(t(notice), 8000);

  openEvents(onEvent);
  refreshWifi(); // the Wi-Fi icon; not awaited, nmcli can take a while
  // Tell the updater this version rendered: after two frames the first board is on screen.
  requestAnimationFrame(() => requestAnimationFrame(() => reportUiHealthy(state.version)));
}

// The kiosk draws its own keyboard; phones on the hotspot use theirs.
if (isKioskHost(location.hostname, location.search)) initKeyboard();
boot();
