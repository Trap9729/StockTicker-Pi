// "Visning": rows or grid, rows per page, page interval.

import { el as h } from "../../dom.js";
import { t } from "../../i18n.js";
import { frame } from "./screen.js";
import { segmented, stepper } from "./ui.js";
import { clone } from "./util.js";

export const MIN_ROWS = 1;
export const MAX_ROWS = 8;
export const MIN_SECONDS = 3;
export const MAX_SECONDS = 120;
// Stepping 3..120 one second at a time would take ~100 taps, so the stepper walks this ladder.
export const STEP_SECONDS = [3, 4, 5, 6, 8, 10, 15, 20, 30, 45, 60, 90, 120];

const clamp = (n, lo, hi) => Math.min(hi, Math.max(lo, n));

export const stepRows = (value, dir) => clamp(value + dir, MIN_ROWS, MAX_ROWS);

// Next ladder value above (dir > 0) or below (dir < 0) `value`; off-ladder values (hand-edited
// file) snap to their neighbour on the way.
export function stepSeconds(value, dir) {
  if (dir > 0) return STEP_SECONDS.find((s) => s > value) ?? MAX_SECONDS;
  return [...STEP_SECONDS].reverse().find((s) => s < value) ?? MIN_SECONDS;
}

export function updateDisplay(settings, patch) {
  const next = clone(settings);
  const d = next.display;
  if (patch.mode === "rows" || patch.mode === "grid") d.mode = patch.mode;
  if (Number.isFinite(patch.rows_per_page)) d.rows_per_page = clamp(Math.round(patch.rows_per_page), MIN_ROWS, MAX_ROWS);
  if (Number.isFinite(patch.page_seconds)) d.page_seconds = clamp(Math.round(patch.page_seconds), MIN_SECONDS, MAX_SECONDS);
  return next;
}

export function renderDisplay(ctx) {
  const { editor } = ctx;
  const f = frame(ctx, { title: t("display.title"), back: t("settings.back"), backHash: "#/settings", onSaved: draw });

  function change(patch) {
    editor.set(updateDisplay(editor.settings, patch));
    draw();
    f.refresh();
  }

  function draw() {
    const d = editor.settings.display;
    const mode = h("section", "card");
    mode.append(
      h("h2", "", t("display.mode")),
      segmented([{ value: "rows", label: t("display.rows") }, { value: "grid", label: t("display.grid") }], d.mode, (v) => change({ mode: v })),
    );
    const perPage = h("section", "card line");
    perPage.append(
      h("h2", "grow", t("display.perPage")),
      stepper({
        text: String(d.rows_per_page),
        onMinus: () => change({ rows_per_page: stepRows(d.rows_per_page, -1) }),
        onPlus: () => change({ rows_per_page: stepRows(d.rows_per_page, 1) }),
        minusDisabled: d.rows_per_page <= MIN_ROWS,
        plusDisabled: d.rows_per_page >= MAX_ROWS,
      }),
    );
    const secs = h("section", "card line");
    secs.append(
      h("h2", "grow", t("display.pageSeconds")),
      stepper({
        text: t("display.seconds", { n: d.page_seconds }),
        onMinus: () => change({ page_seconds: stepSeconds(d.page_seconds, -1) }),
        onPlus: () => change({ page_seconds: stepSeconds(d.page_seconds, 1) }),
        minusDisabled: d.page_seconds <= MIN_SECONDS,
        plusDisabled: d.page_seconds >= MAX_SECONDS,
      }),
    );
    f.body.replaceChildren(mode, perPage, secs);
  }

  draw();
  return { root: f.root, editor, destroy() {} };
}
