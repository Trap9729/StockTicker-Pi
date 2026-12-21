// "System": built from independent sections so later tasks (timezone, night mode, refresh)
// can add theirs: each section is a function (ctx) -> { node, destroy?() }.

import { api } from "../../api.js";
import { el as h } from "../../dom.js";
import { t } from "../../i18n.js";
import { openCalibrate } from "../calibrate.js";
import { frame } from "./screen.js";
import { btn } from "./ui.js";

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

const SECTIONS = [aboutSection, calibrateSection];

export function renderSystem(ctx) {
  const f = frame(ctx, { title: t("settings.tile.system"), back: t("settings.back"), backHash: "#/settings", editable: false });
  const sections = SECTIONS.map((make) => make(ctx));
  f.body.append(...sections.map((s) => s.node));
  return { root: f.root, destroy: () => sections.forEach((s) => s.destroy?.()) };
}
