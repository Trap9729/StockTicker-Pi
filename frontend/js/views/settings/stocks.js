// "Aktier": the stock list (add by search, reorder, remove) and the pure helpers for stocks and
// price limits. Helpers return new objects and report problems as values: { settings, error } /
// { stock, error } with a Swedish `error` text, never an exception.

import { searchStocks, ApiError } from "../../api.js";
import { el as h } from "../../dom.js";
import { t } from "../../i18n.js";
import { showToast } from "../../toast.js";
import { frame, openStock } from "./screen.js";
import { btn, iconButton, makeSortable } from "./ui.js";
import { clone, moveItem, newId } from "./util.js";

export const MAX_STOCKS = 16;

export function addStock(settings, hit, idFn = newId) {
  const symbol = String(hit?.symbol ?? "").trim();
  if (!symbol) return { settings, error: t("stocks.invalid") };
  if (settings.stocks.some((s) => s.symbol.toUpperCase() === symbol.toUpperCase())) {
    return { settings, error: t("stocks.duplicate") };
  }
  if (settings.stocks.length >= MAX_STOCKS) return { settings, error: t("stocks.full") };
  const next = clone(settings);
  next.stocks.push({ id: idFn(), symbol, name: String(hit.name || symbol), elements: null, limits: [] });
  return { settings: next, error: null };
}

export function moveStock(settings, from, to) {
  return { ...clone(settings), stocks: clone(moveItem(settings.stocks, from, to)) };
}

export function removeStock(settings, id) {
  const next = clone(settings);
  next.stocks = next.stocks.filter((s) => s.id !== id);
  return next;
}

export function replaceStock(settings, stock) {
  const next = clone(settings);
  next.stocks = next.stocks.map((s) => (s.id === stock.id ? clone(stock) : s));
  return next;
}

// "140,5" -> 140.5. Swedish input: decimal comma, space / NBSP / narrow NBSP as thousands
// separator ("1 234,5"). A dot is accepted as the decimal mark too, but not together with a comma.
// Only positive finite numbers are valid prices.
export function parseSwedishNumber(input) {
  const invalid = { value: null, error: t("limits.invalid") };
  if (typeof input === "number") return Number.isFinite(input) && input > 0 ? { value: input, error: null } : invalid;
  const text = String(input ?? "").replace(/[\s\u00a0\u202f]/g, "").replace(",", ".");
  if (!/^\d+(\.\d+)?$/.test(text)) return invalid;
  const value = Number(text);
  return Number.isFinite(value) && value > 0 ? { value, error: null } : invalid;
}

export function addLimit(stock, { direction, level, repeat }, idFn = newId) {
  const parsed = parseSwedishNumber(level);
  if (parsed.error) return { stock, error: parsed.error };
  if (direction !== "above" && direction !== "below") return { stock, error: t("limits.invalid") };
  const next = clone(stock);
  next.limits.push({ id: idFn(), direction, level: parsed.value, repeat: Boolean(repeat), margin_pct: 0.5, armed: true });
  return { stock: next, error: null };
}

export function removeLimit(stock, id) {
  const next = clone(stock);
  next.limits = next.limits.filter((l) => l.id !== id);
  return next;
}

// ---- view ---------------------------------------------------------------------------

const SEARCH_DEBOUNCE_MS = 400;

export function renderStocks(ctx) {
  const { editor } = ctx;
  const wrap = h("div", "settings-host");
  let searchTimer = null;
  let searchSeq = 0; // answers that arrive late for an older query are dropped

  function stopSearch() {
    clearTimeout(searchTimer);
    searchTimer = null;
    searchSeq++;
  }

  function showList() {
    stopSearch();
    const add = btn(`+ ${t("stocks.add")}`, "", () => {
      if (editor.settings.stocks.length >= MAX_STOCKS) return showToast(t("stocks.full"));
      showSearch();
    });
    const f = frame(ctx, {
      title: t("stocks.title"),
      back: t("settings.back"),
      backHash: "#/settings",
      actions: [add],
      onSaved: draw,
    });
    wrap.replaceChildren(f.root);

    function draw() {
      const s = editor.settings;
      const top = f.body.scrollTop;
      const change = (next) => {
        editor.set(next);
        draw();
        f.refresh();
      };
      const list = h("div", "slist");
      s.stocks.forEach((stock, i) => {
        const row = h("div", "srow stockrow");
        const handle = h("span", "handle", "≡");
        handle.setAttribute("role", "img");
        handle.setAttribute("aria-label", t("stocks.drag"));
        const main = h("button", "stock-main");
        main.type = "button";
        main.setAttribute("aria-label", t("stocks.edit", { name: stock.name }));
        main.append(h("span", "stock-name", stock.name), h("span", "stock-sym", stock.symbol));
        if (stock.limits?.length) {
          const n = stock.limits.length;
          main.append(h("span", "tagline", n === 1 ? t("stocks.limitCount1") : t("stocks.limitCount", { n })));
        }
        main.addEventListener("click", () => openStock(ctx, stock.id));
        const up = iconButton("▲", t("stocks.moveUp"), () => change(moveStock(s, i, i - 1)));
        const down = iconButton("▼", t("stocks.moveDown"), () => change(moveStock(s, i, i + 1)));
        const del = iconButton("✕", t("stocks.remove"), () => change(removeStock(s, stock.id)));
        del.classList.add("danger");
        up.disabled = i === 0;
        down.disabled = i === s.stocks.length - 1;
        row.append(handle, main, up, down, del);
        list.append(row);
      });
      makeSortable(list, { rowSelector: ".stockrow", onMove: (from, to) => change(moveStock(s, from, to)) });
      const kids = [h("p", "hint", t("stocks.count", { n: s.stocks.length }))];
      kids.push(s.stocks.length ? list : h("p", "empty-note", t("stocks.empty")));
      f.body.replaceChildren(...kids);
      f.body.scrollTop = top;
    }
    draw();
  }

  function showSearch() {
    const cancel = () => {
      document.activeElement?.blur?.();
      showList();
    };
    const f = frame(ctx, { title: t("search.title"), back: t("search.cancel"), onBack: cancel, editable: false });
    const input = h("input", "search-input");
    input.type = "text";
    input.placeholder = t("search.placeholder");
    input.autocomplete = "off";
    input.setAttribute("autocapitalize", "off");
    input.spellcheck = false;
    input.setAttribute("aria-label", t("search.placeholder"));
    const results = h("div", "slist results");
    const note = h("p", "hint", t("search.hint"));
    f.body.append(input, note, results);
    wrap.replaceChildren(f.root);
    input.focus(); // the on-screen keyboard follows focus

    const have = new Set(editor.settings.stocks.map((s) => s.symbol.toUpperCase()));

    function pick(hit) {
      const res = addStock(editor.settings, hit);
      if (res.error) return showToast(res.error);
      editor.set(res.settings);
      cancel(); // back to the list; the new stock is there, unsaved until Spara
    }

    function showHits(hits) {
      note.textContent = hits.length ? "" : t("search.none");
      results.replaceChildren(
        ...hits.map((hit) => {
          const dup = have.has(String(hit.symbol).toUpperCase());
          const row = h("button", `srow rowlink${dup ? " off" : ""}`);
          row.type = "button";
          const text = h("span", "grow");
          text.append(h("span", "stock-name", hit.name || hit.symbol), h("span", "stock-sym", hit.symbol));
          row.append(text, h("span", "tagline", dup ? t("search.added") : (hit.exchange ?? "")));
          row.addEventListener("click", () => pick(hit));
          return row;
        }),
      );
    }

    async function run(q) {
      const seq = ++searchSeq;
      note.textContent = t("search.searching");
      try {
        const hits = await searchStocks(q);
        if (seq !== searchSeq) return;
        showHits(hits);
      } catch (err) {
        if (seq !== searchSeq) return;
        results.replaceChildren();
        // 502 = the backend could not reach Yahoo; anything else is our own trouble.
        note.textContent = err instanceof ApiError && err.status === 502 ? t("status.sourceError") : t("search.failed");
      }
    }

    input.addEventListener("input", () => {
      clearTimeout(searchTimer);
      const q = input.value.trim();
      if (q.length < 2) {
        searchSeq++;
        results.replaceChildren();
        note.textContent = t("search.hint");
        return;
      }
      searchTimer = setTimeout(() => run(q), SEARCH_DEBOUNCE_MS);
    });
  }

  showList();
  return {
    root: wrap,
    editor,
    destroy() {
      stopSearch();
      document.activeElement?.blur?.(); // closes the on-screen keyboard when leaving by hashchange
    },
  };
}
