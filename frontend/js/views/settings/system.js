// "System": built from independent sections: each is a function (ctx, f) -> { node, redraw?(),
// destroy?() }. Timezone, night mode and refresh edit the screen's working copy (saved with
// "Spara"); "Om" and calibration act on their own.

import { api } from "../../api.js";
import { el as h } from "../../dom.js";
import { t } from "../../i18n.js";
import { openCalibrate } from "../calibrate.js";
import { frame } from "./screen.js";
import { btn, chip, segmented, stepper, switchEl } from "./ui.js";
import { clone } from "./util.js";

export const DEFAULT_ZONE = "Europe/Stockholm";
// Backend limits: open 30..3600 s, closed 60..86400 s.
export const OPEN_STEPS = [30, 45, 60, 90, 120, 180, 300, 600, 900, 1800, 3600];
export const CLOSED_STEPS = [60, 120, 300, 600, 900, 1800, 3600, 7200, 14400, 43200, 86400];
const MINUTE_STEP = 5;

// Pure: all zones with Stockholm first; the current one is listed even if the browser does not know it.
export function timezoneList(all, current) {
  const head = [...new Set([DEFAULT_ZONE, ...(all.includes(current) ? [] : [current])])];
  return [...head, ...all.filter((z) => !head.includes(z))];
}

export function filterZones(zones, query) {
  const norm = (s) => s.toLowerCase().replaceAll("_", " ");
  const q = norm(query.trim());
  return zones.filter((z) => norm(z).includes(q));
}

// "HH:MM" one step up or down in the hour ("h") or minute ("m") field; each wraps on its own.
export function stepTime(hhmm, part, dir) {
  let [hours, minutes] = hhmm.split(":").map(Number);
  if (part === "h") {
    hours = (hours + dir + 24) % 24;
  } else {
    const slot = dir > 0 ? Math.floor(minutes / MINUTE_STEP) + 1 : Math.ceil(minutes / MINUTE_STEP) - 1;
    minutes = (slot * MINUTE_STEP + 60) % 60;
  }
  return `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}`;
}

export function stepInterval(ladder, value, dir) {
  if (dir > 0) return ladder.find((s) => s > value) ?? ladder.at(-1);
  return [...ladder].reverse().find((s) => s < value) ?? ladder[0];
}

export function formatInterval(s) {
  if (s > 90 && s % 3600 === 0) return t("system.hours", { n: s / 3600 });
  if (s > 90 && s % 60 === 0) return t("system.minutes", { n: s / 60 });
  return t("display.seconds", { n: s });
}

export function updateTimezone(settings, timezone) {
  return { ...clone(settings), timezone };
}

export function updateNight(settings, patch) {
  const next = clone(settings);
  const { weekday, weekend, ...rest } = patch;
  Object.assign(next.night, rest);
  Object.assign(next.night.weekday, weekday);
  Object.assign(next.night.weekend, weekend);
  return next;
}

export function updateRefresh(settings, patch) {
  const next = clone(settings);
  Object.assign(next.refresh, patch);
  return next;
}

// A card that edits the working copy: draw(settings, change, redraw) returns its content.
function editorCard(ctx, f, draw) {
  const node = h("div", "card");
  const change = (next) => {
    ctx.editor.set(next);
    redraw();
    f.refresh();
  };
  const redraw = () => node.replaceChildren(...draw(ctx.editor.settings, change, redraw));
  redraw();
  return { node, redraw };
}

function timezoneSection(ctx, f) {
  let picking = false;
  const all = Intl.supportedValuesOf?.("timeZone") ?? [];
  return editorCard(ctx, f, (s, change, redraw) => {
    const line = h("div", "line");
    line.append(
      h("span", "grow", s.timezone),
      btn(t(picking ? "system.timezoneClose" : "system.timezoneChange"), "", () => {
        picking = !picking;
        redraw();
      }),
    );
    const nodes = [h("h2", "", t("system.timezone")), line];
    if (!picking) return nodes;

    const zones = timezoneList(all, s.timezone);
    const input = h("input", "search-input");
    input.type = "text";
    input.placeholder = t("system.timezoneSearch");
    input.setAttribute("aria-label", t("system.timezoneSearch"));
    input.autocomplete = "off";
    input.spellcheck = false;
    const list = h("div", "zone-list");
    const fill = () =>
      list.replaceChildren(
        ...filterZones(zones, input.value).map((z) =>
          chip(z, z === s.timezone, () => {
            picking = false;
            change(updateTimezone(ctx.editor.settings, z));
          }),
        ),
      );
    input.addEventListener("input", fill);
    fill();
    nodes.push(input, list);
    return nodes;
  });
}

function timeRow(label, value, onChange) {
  const row = h("div", "line time-row");
  const [hours, minutes] = value.split(":");
  const part = (text, key) =>
    stepper({ text, onMinus: () => onChange(stepTime(value, key, -1)), onPlus: () => onChange(stepTime(value, key, 1)) });
  row.append(h("span", "time-label", label), part(hours, "h"), h("span", "", ":"), part(minutes, "m"));
  return row;
}

function nightSection(ctx, f) {
  return editorCard(ctx, f, (s, change) => {
    const n = s.night;
    const head = h("div", "line");
    head.append(
      h("h2", "grow", t("system.night")),
      switchEl(n.enabled, () => change(updateNight(s, { enabled: !n.enabled })), t("system.night")),
    );
    if (!n.enabled) return [head];

    const actions = [{ value: "dim", label: t("system.nightDim") }, { value: "off", label: t("system.nightOff") }];
    const nodes = [head, segmented(actions, n.action, (action) => change(updateNight(s, { action })))];
    for (const key of ["weekday", "weekend"]) {
      const w = n[key];
      nodes.push(
        h("h3", "", t(`system.night.${key}`)),
        timeRow(t("system.nightFrom"), w.start, (start) => change(updateNight(s, { [key]: { start } }))),
        timeRow(t("system.nightTo"), w.end, (end) => change(updateNight(s, { [key]: { end } }))),
      );
    }
    nodes.push(h("p", "hint", t("system.nightHint")));
    return nodes;
  });
}

function refreshSection(ctx, f) {
  return editorCard(ctx, f, (s, change) => {
    const row = (key, ladder) => {
      const value = s.refresh[key];
      const line = h("div", "line");
      line.append(
        h("span", "grow", t(`system.refresh.${key}`)),
        stepper({
          text: formatInterval(value),
          onMinus: () => change(updateRefresh(s, { [key]: stepInterval(ladder, value, -1) })),
          onPlus: () => change(updateRefresh(s, { [key]: stepInterval(ladder, value, 1) })),
          minusDisabled: value <= ladder[0],
          plusDisabled: value >= ladder.at(-1),
        }),
      );
      return line;
    };
    return [h("h2", "", t("system.refresh")), row("open_s", OPEN_STEPS), row("closed_s", CLOSED_STEPS)];
  });
}

// Pure: rows [label, value] for the "Om" card from /api/system/about.
export function aboutRows(a) {
  const mb = (n) => (Number.isFinite(n) ? `${n} MB` : "–");
  const src = a.source ?? {};
  const rows = [
    [t("system.version"), a.version ?? "–"],
    [t("system.ip"), a.ip ?? t("system.noNetwork")],
    [t("system.disk"), t("system.diskValue", { free: mb(a.data_free_mb), total: mb(a.data_total_mb) })],
    [t("system.source"), src.ok === false ? (src.error ?? t("status.sourceError")) : t("system.sourceOk")],
  ];
  for (const [symbol, message] of Object.entries(src.symbol_errors ?? {})) rows.push([symbol, message]);
  return rows;
}

function aboutSection() {
  const node = h("div", "card");
  node.append(h("h2", "", t("system.about")));
  const list = h("dl", "about");
  node.append(list);
  api("GET", "/api/system/about").then(
    (a) => {
      for (const [label, value] of aboutRows(a)) list.append(h("dt", "", label), h("dd", "", String(value)));
    },
    () => list.replaceWith(h("p", "error", t("system.aboutFailed"))),
  );
  return { node };
}

function calibrateSection() {
  const node = h("div", "card");
  node.append(h("h2", "", t("system.calibrate")), h("p", "hint", t("system.calibrateHint")));
  let open = null;
  const b = btn(t("system.calibrate"), "", () => {
    if (open) return;
    open = openCalibrate({ onClose: () => (open = null) });
  });
  node.append(b);
  return { node, destroy: () => open?.close() };
}

const SECTIONS = [timezoneSection, nightSection, refreshSection, aboutSection, calibrateSection];

export function renderSystem(ctx) {
  const redraw = () => sections.forEach((s) => s.redraw?.());
  const f = frame(ctx, { title: t("settings.tile.system"), back: t("settings.back"), backHash: "#/settings", onSaved: redraw });
  const sections = SECTIONS.map((make) => make(ctx, f));
  f.body.append(...sections.map((s) => s.node));
  return { root: f.root, editor: ctx.editor, redraw, destroy: () => sections.forEach((s) => s.destroy?.()) };
}
