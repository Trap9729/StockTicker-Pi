// "Rader och element": the element editor (shared with the per-stock editor) and the pure
// helpers behind it. Every helper returns new objects and never mutates its input.

import { el as h } from "../../dom.js";
import { ELEMENTS } from "../../elements.js";
import { t } from "../../i18n.js";
import { frame, openStock } from "./screen.js";
import { chip, iconButton, makeSortable, switchEl } from "./ui.js";
import { clone, moveItem } from "./util.js";

const mapElement = (elements, type, fn) => elements.map((e) => (e.type === type ? fn(clone(e)) : clone(e)));

export function toggleElement(elements, type) {
  return mapElement(elements, type, (e) => ({ ...e, enabled: !e.enabled }));
}

export function moveElement(elements, from, to) {
  return clone(moveItem(elements, from, to));
}

export function setOption(elements, type, key, value) {
  return mapElement(elements, type, (e) => ({ ...e, options: { ...e.options, [key]: value } }));
}

const findStock = (settings, id) => settings.stocks.find((s) => s.id === id);

// What the board shows for a stock: its own elements, or the template.
export function effectiveElements(settings, stock) {
  return clone(stock.elements ?? settings.template);
}

export function setStockElements(settings, stockId, elements) {
  const next = clone(settings);
  const stock = findStock(next, stockId);
  if (stock) stock.elements = clone(elements);
  return next;
}

export function resetElements(settings, stockId) {
  const next = clone(settings);
  const stock = findStock(next, stockId);
  if (stock) stock.elements = null;
  return next;
}

export function copyToAll(settings, stockId) {
  const source = findStock(settings, stockId);
  if (!source) return clone(settings);
  const elements = effectiveElements(settings, source);
  const next = clone(settings);
  for (const stock of next.stocks) stock.elements = clone(elements); // a copy each, never shared
  return next;
}

export function saveAsTemplate(settings, stockId) {
  const source = findStock(settings, stockId);
  const next = clone(settings);
  if (source) next.template = effectiveElements(settings, source);
  return next;
}

// ---- view ---------------------------------------------------------------------------

function optionControl(spec, element, onSet) {
  const current = element.options?.[spec.key] ?? spec.default;
  const box = h("div", "opt");
  if (spec.kind === "bool") {
    box.append(chip(t(spec.label), current !== false, () => onSet(spec.key, current === false)));
    return box;
  }
  box.append(h("span", "opt-label", t(spec.label)));
  if (spec.kind === "select") {
    for (const c of spec.choices) box.append(chip(t(c.label), current === c.value, () => onSet(spec.key, c.value)));
  } else if (spec.kind === "number") {
    const dec = iconButton("−", t("display.minus"), () => onSet(spec.key, Math.max(spec.min, current - 1)));
    const inc = iconButton("+", t("display.plus"), () => onSet(spec.key, Math.min(spec.max, current + 1)));
    dec.disabled = current <= spec.min;
    inc.disabled = current >= spec.max;
    box.append(dec, h("span", "opt-num", String(current)), inc);
  }
  return box;
}

// elementList(elements, onChange) -> node. onChange(newElements) receives the whole new list;
// the caller stores it and calls this again (the list is cheap, at most 13 rows).
export function elementList(elements, onChange) {
  const list = h("div", "slist elist");
  elements.forEach((element, i) => {
    const def = ELEMENTS[element.type];
    if (!def) return; // a type from a newer backend: leave it alone
    const row = h("div", `srow erow${element.enabled ? "" : " off"}`);
    const main = h("div", "erow-main");
    const handle = h("span", "handle", "≡");
    handle.setAttribute("role", "img");
    handle.setAttribute("aria-label", t("rows.drag"));
    const sw = switchEl(element.enabled, () => onChange(toggleElement(elements, element.type)), def.label);
    const up = iconButton("▲", t("rows.moveUp"), () => onChange(moveElement(elements, i, i - 1)));
    const down = iconButton("▼", t("rows.moveDown"), () => onChange(moveElement(elements, i, i + 1)));
    up.disabled = i === 0;
    down.disabled = i === elements.length - 1;
    main.append(handle, sw, h("span", "grow label", def.label), up, down);
    row.append(main);
    if (element.enabled && def.options?.length) {
      const opts = h("div", "erow-opts");
      for (const spec of def.options) {
        opts.append(optionControl(spec, element, (key, value) => onChange(setOption(elements, element.type, key, value))));
      }
      row.append(opts);
    }
    list.append(row);
  });
  makeSortable(list, { rowSelector: ".erow", onMove: (from, to) => onChange(moveElement(elements, from, to)) });
  return list;
}

// ---- "Rader och element" screen: the template, plus a way into each stock ------------

export function renderRows(ctx) {
  const { editor } = ctx;
  const f = frame(ctx, { title: t("rows.title"), back: t("settings.back"), backHash: "#/settings", onSaved: () => draw() });

  function draw() {
    const s = editor.settings;
    const top = f.body.scrollTop;
    const templateBox = h("section", "card");
    templateBox.append(h("h2", "", t("rows.template")), h("p", "hint", t("rows.templateHint")));
    templateBox.append(
      elementList(s.template, (next) => {
        editor.set({ ...s, template: next });
        draw();
        f.refresh();
      }),
    );

    const stocksBox = h("section", "card");
    stocksBox.append(h("h2", "", t("rows.stocks")));
    const list = h("div", "slist");
    for (const stock of s.stocks) {
      const row = h("button", "srow rowlink");
      row.type = "button";
      row.append(
        h("span", "grow", `${stock.name} (${stock.symbol})`),
        h("span", "tagline", stock.elements ? t("rows.custom") : t("rows.usesTemplate")),
        h("span", "chev", "›"),
      );
      row.addEventListener("click", () => openStock(ctx, stock.id));
      list.append(row);
    }
    stocksBox.append(list);
    f.body.replaceChildren(templateBox, stocksBox);
    f.body.scrollTop = top;
  }

  draw();
  return { root: f.root, editor, destroy() {} };
}
