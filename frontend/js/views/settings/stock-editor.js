// One stock: its elements (own layout or the template) and its price limits.
// A stock on the template starts from a copy of the template the first time something changes.

import { el as h } from "../../dom.js";
import { t } from "../../i18n.js";
import { showToast } from "../../toast.js";
import { copyToAll, effectiveElements, elementList, resetElements, saveAsTemplate, setStockElements } from "./rows.js";
import { frame } from "./screen.js";
import { addLimit, removeLimit, replaceStock } from "./stocks.js";
import { btn, iconButton, segmented, switchEl } from "./ui.js";

const fmtLevel = (n) => String(n).replace(".", ",");

export function renderStockEditor(ctx, id, backHash = "#/settings/stocks") {
  const { editor } = ctx;
  let stock = editor.settings.stocks.find((s) => s.id === id);
  if (!stock) {
    // The stock was removed (or never saved) while this URL was open: back to the list.
    const f = frame(ctx, { title: t("stocks.title"), back: t("settings.back"), backHash, editable: false });
    f.body.append(h("p", "empty-note", t("rows.stockMissing")));
    return { root: f.root, editor, destroy() {} };
  }

  const f = frame(ctx, { title: stock.name, back: t("settings.back"), backHash, onSaved: draw });
  // Form state for the new limit lives outside draw() so a redraw does not lose it.
  const form = { direction: "above", repeat: false, level: "", error: "" };

  const current = () => editor.settings.stocks.find((s) => s.id === id);
  function change(next) {
    editor.set(next);
    draw();
    f.refresh();
  }

  function draw() {
    stock = current();
    if (!stock) return;
    const s = editor.settings;
    const top = f.body.scrollTop;

    const elems = h("section", "card");
    elems.append(
      h("h2", "", t("rows.elements")),
      h("p", "hint", stock.elements ? t("rows.custom") : t("rows.usesTemplate")),
      elementList(effectiveElements(s, stock), (next) => change(setStockElements(s, id, next))),
    );
    const tools = h("div", "button-row");
    tools.append(
      btn(t("rows.copyAll"), "", () => {
        // Make the stock's own layout explicit first so "copy" copies what is on screen.
        change(copyToAll(s, id));
        showToast(t("rows.copiedAll"));
      }),
      btn(t("rows.saveTemplate"), "", () => {
        change(saveAsTemplate(s, id));
        showToast(t("rows.templateSaved"));
      }),
    );
    if (stock.elements) tools.append(btn(t("rows.reset"), "", () => change(resetElements(s, id))));
    elems.append(tools);

    f.body.replaceChildren(elems, limitsCard());
    f.body.scrollTop = top;
  }

  function limitsCard() {
    const card = h("section", "card");
    card.append(h("h2", "", t("limits.title")));
    const list = h("div", "slist");
    if (!stock.limits.length) list.append(h("p", "hint", t("limits.none")));
    for (const l of stock.limits) {
      const row = h("div", "srow limitrow");
      row.append(
        h("span", "grow", `${t(l.direction === "above" ? "limits.above" : "limits.below")} ${fmtLevel(l.level)}`),
        h("span", "tagline", l.repeat ? t("limits.repeating") : t("limits.single")),
      );
      const del = iconButton("✕", t("limits.remove"), () => change(replaceStock(editor.settings, removeLimit(stock, l.id))));
      del.classList.add("danger");
      row.append(del);
      list.append(row);
    }
    card.append(list);

    // Add form. The level input keeps its text across redraws through `form`.
    const dir = segmented(
      [{ value: "above", label: t("limits.above") }, { value: "below", label: t("limits.below") }],
      form.direction,
      (v) => {
        form.direction = v;
        draw();
      },
    );
    const input = h("input", "level-input");
    input.type = "text";
    input.setAttribute("inputmode", "decimal");
    input.autocomplete = "off";
    input.placeholder = t("limits.level");
    input.setAttribute("aria-label", t("limits.level"));
    input.value = form.level;
    input.addEventListener("input", () => {
      form.level = input.value;
      if (form.error) {
        form.error = "";
        err.textContent = "";
      }
    });
    const err = h("p", "error", form.error);
    const rep = h("div", "line");
    rep.append(h("span", "grow", t("limits.repeat")), switchEl(form.repeat, () => {
      form.repeat = !form.repeat;
      draw();
    }, t("limits.repeat")));
    const add = btn(t("limits.add"), "primary", () => {
      const res = addLimit(stock, { direction: form.direction, level: form.level, repeat: form.repeat });
      if (res.error) {
        form.error = res.error;
        err.textContent = res.error;
        return;
      }
      form.level = "";
      form.error = "";
      document.activeElement?.blur?.();
      change(replaceStock(editor.settings, res.stock));
    });
    const formBox = h("div", "limitform");
    formBox.append(dir, input, err, rep, add);
    card.append(formBox);
    return card;
  }

  draw();
  return { root: f.root, editor, destroy() {} };
}
