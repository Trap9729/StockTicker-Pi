// Rows board: one stock per row, paged automatically and by swipe.
// renderBoard(root, state) -> { update(), destroy() }. `state` is the live object main.js
// keeps current (quotes, series, settings, source); update() re-reads it.

import { getSeries } from "../api.js";
import { el as h } from "../dom.js";
import { ELEMENTS, isStale } from "../elements.js";
import { attachSwipe } from "../gestures.js";
import { t } from "../i18n.js";
import { pages, rowHeight } from "../layout.js";

const STALE_UPDATED = { type: "updated", enabled: true, options: {} };

export function renderBoard(root, state, { screenH = 800, statusH = 56 } = {}) {
  const board = h("div", "board");
  root.append(board);

  let page = 0;
  let timer = null;
  let timerMs = 0;
  let pageCount = 1;
  const requested = new Set(); // "SYMBOL|period" series we already asked for

  const seriesMap = () => {
    const m = new Map();
    for (const s of state.series ?? []) m.set(`${s.symbol}|${s.period}`, s);
    return m;
  };

  function destroyCharts() {
    for (const n of board.querySelectorAll(".el-chart")) n._chart?.destroy();
  }

  function buildRow(stock, settings, ctxBase, rh) {
    const quote = state.quotes?.[stock.symbol];
    const intervalS = state.source?.interval_s ?? 0;
    const stale = isStale(quote, intervalS, ctxBase.now);
    const row = h("div", `row${stale ? " stale" : ""}`);
    row.style.setProperty("--rh", `${rh}px`);

    let elements = (stock.elements ?? settings.template).filter((e) => e.enabled);
    // A stale row always says how old it is, even if the user turned that element off.
    if (stale && !elements.some((e) => e.type === "updated")) elements = [...elements, STALE_UPDATED];

    const priceEl = elements.find((e) => e.type === "price");
    const ctx = {
      ...ctxBase,
      stock,
      limits: (stock.limits ?? []).map((l) => ({ level: l.level, direction: l.direction })),
      decimals: priceEl?.options?.decimals ?? 2,
      stale,
    };
    for (const el of elements) {
      const def = ELEMENTS[el.type];
      if (!def) continue; // a type from a newer backend: skip it, keep the row
      try {
        row.append(def.render(quote, el, ctx));
      } catch (err) {
        console.error("element render failed", el.type, err);
      }
    }

    const tags = h("div", "tags");
    if (quote?.delay_min) tags.append(h("span", "tag", t("board.delayed", { min: quote.delay_min })));
    const err = state.source?.symbol_errors?.[stock.symbol];
    if (err) tags.append(h("span", "tag err", err));
    if (tags.childNodes.length) row.append(tags);
    return row;
  }

  function setTimer(ms) {
    if (ms === timerMs && (timer !== null) === ms > 0) return;
    clearInterval(timer);
    timer = null;
    timerMs = ms;
    if (ms > 0) timer = setInterval(() => go(page + 1), ms);
  }

  function go(next) {
    if (pageCount < 1) return;
    page = ((next % pageCount) + pageCount) % pageCount;
    draw();
    // A manual swipe restarts the countdown so the page does not jump away right after.
    if (timer !== null) {
      clearInterval(timer);
      timer = setInterval(() => go(page + 1), timerMs);
    }
  }

  function draw() {
    destroyCharts();
    const settings = state.settings;
    const stocks = settings.stocks ?? [];
    if (stocks.length === 0) {
      board.replaceChildren(h("div", "empty", t("board.empty")));
      pageCount = 1;
      setTimer(0);
      return;
    }
    const perPage = settings.display.rows_per_page;
    const all = pages(stocks, perPage);
    pageCount = all.length;
    if (page >= pageCount) page = 0;
    const rh = rowHeight(perPage, screenH, statusH);
    const series = seriesMap();
    const ctxBase = {
      now: Date.now() / 1000,
      intervalS: state.source?.interval_s ?? 0,
      series: (period) => undefined,
      requestSeries(symbol, period) {
        const key = `${symbol}|${period}`;
        if (requested.has(key)) return;
        requested.add(key);
        getSeries(symbol, period)
          .then((s) => {
            state.series = [...(state.series ?? []).filter((x) => !(x.symbol === s.symbol && x.period === s.period)), s];
            draw();
          })
          .catch(() => requested.delete(key)); // try again on the next redraw
      },
    };
    const rows = all[page].map((stock) => {
      const symbolSeries = (period) => series.get(`${stock.symbol}|${period}`);
      return buildRow(stock, settings, { ...ctxBase, series: symbolSeries }, rh);
    });
    const kids = [...rows];
    if (pageCount > 1) {
      const dots = h("div", "dots");
      dots.setAttribute("aria-label", t("board.page", { n: page + 1, total: pageCount }));
      for (let i = 0; i < pageCount; i++) dots.append(h("span", i === page ? "dot on" : "dot"));
      kids.push(dots);
    }
    board.replaceChildren(...kids);
    setTimer(pageCount > 1 ? settings.display.page_seconds * 1000 : 0);
  }

  const detach = attachSwipe(board, {
    onLeft: () => go(page + 1),
    onRight: () => go(page - 1),
  });

  draw();
  return {
    update: draw,
    destroy() {
      detach();
      clearInterval(timer);
      destroyCharts();
      board.remove();
    },
  };
}
