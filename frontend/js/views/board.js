// Rows board: one stock per row, paged automatically and by swipe.
// renderBoard(root, state) -> { update(), destroy() }. `state` is the live object main.js
// keeps current (quotes, series, settings, source); update() re-reads it.
//
// Updates are in place (Pi 4, 2 GB): row nodes live in `rows`, keyed by stock.id, and each
// update only refreshes their text. A mounted uPlot chart is kept per row and period and gets
// update() when its series or limits changed (see elements.js, ctx.charts). Rows and charts
// are torn down only when their stock leaves the visible page or the settings remove them.

import { getSeries } from "../api.js";
import { el as h } from "../dom.js";
import { ELEMENTS, isStale } from "../elements.js";
import { attachSwipe } from "../gestures.js";
import { t } from "../i18n.js";
import { pages, rowHeight } from "../layout.js";
import { renderGrid } from "./grid.js";

const STALE_UPDATED = { type: "updated", enabled: true, options: {} };
const DEBOUNCE_MS = 120;
const REEVALUATE_MS = 20000; // staleness and "X min sedan" must not wait for an event

export function renderBoard(root, state, { screenH = 800, statusH = 56 } = {}) {
  const board = h("div", "board");
  root.append(board);

  let page = 0;
  let timer = null;
  let timerMs = 0;
  let pageCount = 1;
  let debounce = null;
  let dots = null;
  const requested = new Set(); // "SYMBOL|period" series we already asked for
  const rows = new Map(); // stock.id -> { node, charts: Map }
  let emptyNode = null;
  let grid = null; // price-only grid instance while settings.display.mode === "grid"
  let alerting = new Set(); // stock ids with an active alert: their row blinks

  function destroyRow(entry) {
    for (const c of entry.charts.values()) c.handle.destroy();
    entry.charts.clear();
    entry.node.remove();
  }

  function scheduleUpdate() {
    if (debounce !== null) return;
    debounce = setTimeout(() => {
      debounce = null;
      draw();
    }, DEBOUNCE_MS);
  }

  function fillRow(entry, stock, settings, ctxBase, rh) {
    const { node, charts } = entry;
    const quote = state.quotes?.[stock.symbol];
    const stale = isStale(quote, ctxBase.intervalS, ctxBase.now);
    node.className = `row${stale ? " stale" : ""}${alerting.has(stock.id) ? " alerting" : ""}`;
    node.style.setProperty("--rh", `${rh}px`);

    let elements = (stock.elements ?? settings.template).filter((e) => e.enabled);
    // A stale row always says how old it is, even if the user turned that element off.
    if (stale && !elements.some((e) => e.type === "updated")) elements = [...elements, STALE_UPDATED];

    const priceEl = elements.find((e) => e.type === "price");
    const ctx = {
      ...ctxBase,
      stock,
      charts,
      limits: (stock.limits ?? []).map((l) => ({ level: l.level, direction: l.direction })),
      decimals: priceEl?.options?.decimals ?? 2,
      stale,
    };
    for (const c of charts.values()) c.used = false;
    const kids = [];
    for (const el of elements) {
      const def = ELEMENTS[el.type];
      if (!def) continue; // a type from a newer backend: skip it, keep the row
      try {
        kids.push(def.render(quote, el, ctx));
      } catch (err) {
        console.error("element render failed", el.type, err);
      }
    }
    // Charts of elements that are now off or changed period.
    for (const [key, c] of charts) {
      if (!c.used) {
        c.handle.destroy();
        charts.delete(key);
      }
    }

    const tags = h("div", "tags");
    if (quote?.delay_min) tags.append(h("span", "tag", t("board.delayed", { min: quote.delay_min })));
    const err = state.source?.symbol_errors?.[stock.symbol];
    if (err) tags.append(h("span", "tag err", err));
    if (tags.childNodes.length) kids.push(tags);
    node.replaceChildren(...kids);
  }

  function setTimer(ms) {
    if (ms === timerMs && (timer !== null) === ms > 0) return;
    clearInterval(timer);
    timer = null;
    timerMs = ms;
    if (ms > 0) timer = setInterval(() => go(page + 1), ms);
  }

  function go(next) {
    page = ((next % pageCount) + pageCount) % pageCount;
    draw();
    // A manual swipe restarts the countdown so the page does not jump away right after.
    if (timer !== null) {
      clearInterval(timer);
      timer = setInterval(() => go(page + 1), timerMs);
    }
  }

  function draw() {
    const settings = state.settings;
    const stocks = settings.stocks ?? [];
    alerting = new Set((state.alerts ?? []).map((a) => a.stock_id));
    const wantGrid = settings.display.mode === "grid" && stocks.length > 0;
    if (!wantGrid && grid) {
      grid.destroy();
      grid = null;
    }
    if (wantGrid) {
      // Leaving rows mode: drop the row nodes and charts, the grid takes the board.
      if (!grid) {
        for (const entry of rows.values()) destroyRow(entry);
        rows.clear();
        dots?.remove();
        dots = null;
        emptyNode?.remove();
        emptyNode = null;
        grid = renderGrid(board, state, { screenH, statusH });
      }
      pageCount = 1;
      page = 0;
      setTimer(0);
      grid.update();
      return;
    }
    if (stocks.length === 0) {
      for (const entry of rows.values()) destroyRow(entry);
      rows.clear();
      dots?.remove();
      dots = null;
      if (!emptyNode) emptyNode = h("div", "empty", t("board.empty"));
      board.replaceChildren(emptyNode);
      pageCount = 1;
      setTimer(0);
      return;
    }
    emptyNode?.remove();
    emptyNode = null;

    const perPage = settings.display.rows_per_page;
    const all = pages(stocks, perPage);
    pageCount = all.length;
    if (page >= pageCount) page = 0;
    const rh = rowHeight(perPage, screenH, statusH);
    const seriesBy = new Map();
    for (const s of state.series ?? []) seriesBy.set(`${s.symbol}|${s.period}`, s);
    const base = {
      now: Date.now() / 1000,
      intervalS: state.source?.interval_s ?? 0,
      requestSeries(symbol, period) {
        const key = `${symbol}|${period}`;
        if (requested.has(key)) return;
        requested.add(key);
        getSeries(symbol, period)
          .then((s) => {
            state.series = [...(state.series ?? []).filter((x) => !(x.symbol === s.symbol && x.period === s.period)), s];
            scheduleUpdate(); // same debounced path as SSE events
          })
          .catch(() => requested.delete(key)); // try again on the next redraw
      },
    };

    const visible = all[page];
    const keep = new Set(visible.map((s) => s.id));
    for (const [id, entry] of rows) {
      if (!keep.has(id)) {
        destroyRow(entry);
        rows.delete(id);
      }
    }
    const nodes = visible.map((stock) => {
      let entry = rows.get(stock.id);
      if (!entry) {
        entry = { node: h("div", "row"), charts: new Map() };
        rows.set(stock.id, entry);
      }
      const symbolSeries = (period) => seriesBy.get(`${stock.symbol}|${period}`);
      fillRow(entry, stock, settings, { ...base, series: symbolSeries }, rh);
      return entry.node;
    });

    if (pageCount > 1) {
      dots ??= h("div", "dots");
      dots.setAttribute("aria-label", t("board.page", { n: page + 1, total: pageCount }));
      dots.replaceChildren(...Array.from({ length: pageCount }, (_, i) => h("span", i === page ? "dot on" : "dot")));
      nodes.push(dots);
    } else {
      dots?.remove();
      dots = null;
    }
    // Same row nodes in (possibly) new order: moving them keeps their canvases alive.
    board.replaceChildren(...nodes);
    setTimer(pageCount > 1 ? settings.display.page_seconds * 1000 : 0);
  }

  const detach = attachSwipe(board, {
    onLeft: () => go(page + 1),
    onRight: () => go(page - 1),
  });
  const reevaluate = setInterval(draw, REEVALUATE_MS);

  draw();
  return {
    update: draw,
    destroy() {
      detach();
      clearInterval(timer);
      clearInterval(reevaluate);
      clearTimeout(debounce);
      grid?.destroy();
      for (const entry of rows.values()) destroyRow(entry);
      rows.clear();
      board.remove();
    },
  };
}
