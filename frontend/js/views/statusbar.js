// Status bar: clock in the configured timezone, one market chip per exchange, time since the
// last successful fetch, Wi-Fi icon and gear. renderStatusbar(root, state, nav) -> { update(), destroy() }.

import { el as h, icon } from "../dom.js";
import { fmtAgo } from "../format.js";
import { t } from "../i18n.js";
import { wifiIcon } from "../wifi-icons.js";
import { wifiIconState } from "./settings/wifi.js";

// Yahoo exchange code -> short Swedish label for the chip.
const EXCHANGE_LABEL = {
  STO: "Sthlm", NMS: "NY", NGM: "NY", NCM: "NY", NYQ: "NY", ASE: "NY", PCX: "NY", BTS: "NY",
  CCC: "Krypto", HEL: "Hfors", CPH: "Köpenhamn", OSL: "Oslo", GER: "Xetra", FRA: "Frankfurt",
  LSE: "London", PAR: "Paris", AMS: "Amsterdam", TOR: "Toronto",
};
const exchangeLabel = (code) => EXCHANGE_LABEL[code] ?? code;

function clockText(tz, nowMs) {
  try {
    return new Intl.DateTimeFormat("sv-SE", { timeZone: tz, hour: "2-digit", minute: "2-digit" }).format(nowMs);
  } catch {
    return "--:--"; // unknown timezone in a hand-edited settings file: never break the bar
  }
}

export function renderStatusbar(root, state, { onWifi, onSettings }) {
  const bar = h("header", "statusbar");
  const clock = h("span", "clock");
  const chips = h("span", "chips");
  const unsynced = h("span", "unsynced", t("status.unsynced"));
  const ago = h("span", "ago");

  const wifi = h("button", "iconbtn");
  wifi.type = "button";
  wifi.setAttribute("aria-label", t("status.wifi"));
  wifi.addEventListener("click", () => onWifi?.());

  const gear = h("button", "iconbtn");
  gear.type = "button";
  gear.setAttribute("aria-label", t("status.settings"));
  gear.append(icon("i-gear"));
  gear.addEventListener("click", () => onSettings?.());

  bar.append(clock, chips, h("span", "spacer"), unsynced, ago, wifi, gear);
  root.append(bar);

  function drawChips() {
    const seen = new Map(); // exchange code -> market state
    for (const s of state.settings.stocks ?? []) {
      const q = state.quotes?.[s.symbol];
      if (q?.exchange && !seen.has(q.exchange)) seen.set(q.exchange, q.market_state);
    }
    chips.replaceChildren(
      ...[...seen].map(([code, ms]) => {
        const open = ms === "REGULAR" || ms === "ALWAYS";
        const chip = h("span", `chip ${open ? "open" : "closed"}`);
        chip.append(h("span", "ex", exchangeLabel(code)), " ", h("b", "", t(`market.${ms}`)));
        return chip;
      }),
    );
  }

  let wifiShown = ""; // rebuild the icon only when it changes: update() runs every second
  function drawWifi() {
    const look = wifiIconState(state.wifi);
    const key = `${look.kind}${look.bars}`;
    if (key === wifiShown) return;
    wifiShown = key;
    wifi.replaceChildren(wifiIcon(look));
    wifi.classList.toggle("warn", look.kind !== "bars");
  }

  function update() {
    drawWifi();
    const nowMs = Date.now();
    clock.textContent = clockText(state.settings.timezone, nowMs);
    unsynced.hidden = state.time_synced !== false;
    const text = fmtAgo(state.source?.last_ok, nowMs / 1000);
    ago.textContent = text ? t("status.refreshed", { ago: text }) : t("status.never");
    const bad = state.source?.ok === false;
    ago.classList.toggle("err", bad);
    ago.title = bad ? (state.source.error ?? t("status.sourceError")) : "";
    drawChips();
  }

  const tick = setInterval(update, 1000);
  update();
  return {
    update,
    destroy() {
      clearInterval(tick);
      bar.remove();
    },
  };
}
