// Row elements. Each entry: { label, render(quote, el, ctx) -> HTMLElement, options?: OptionSpec[] }.
// New element types are added by registering one more entry here (the backend knows the type
// names; nothing else needs to change).
//
// Importable in Node without a DOM: DOM nodes are only created inside render().
//
//   quote  Quote JSON or undefined (no data yet)
//   el     the element's settings { type, enabled, options }
//   ctx    { stock, series(period) -> Series|undefined, requestSeries(symbol, period),
//            limits, now, intervalS, decimals }
//
// A missing value renders as "–" (Yahoo often omits open before the session, 52-week values
// for crypto, ...). One missing field never breaks the row.

import { mountChart } from "./chart.js";
import { el as h } from "./dom.js";
import { DASH, fmtAbs, fmtAgo, fmtPct, fmtPrice, fmtVolume } from "./format.js";
import { t } from "./i18n.js";

const PERIOD_CHOICES = ["1d", "5d", "1mo", "1y"].map((v) => ({ value: v, label: `opt.period.${v}` }));

export function isStale(quote, intervalS, now) {
  // interval_s is 0 until the poller has finished its first round; nothing is stale yet.
  if (!quote || !intervalS || typeof quote.fetched_at !== "number") return false;
  return now - quote.fetched_at > 3 * intervalS;
}

export function nameText(stock, quote, options = {}) {
  const name = quote?.name || stock?.name || stock?.symbol || DASH;
  const ticker = stock?.symbol || DASH;
  switch (options.show) {
    case "ticker":
      return ticker;
    case "both":
      return `${name}  ${ticker}`;
    default:
      return name;
  }
}

export function changeParts(quote, options = {}) {
  const pct = quote?.change_pct;
  const abs = quote?.change_abs;
  const ref = typeof pct === "number" ? pct : abs;
  if (typeof ref !== "number" || !Number.isFinite(ref)) return { dir: "flat", text: DASH };
  const dir = ref > 0 ? "up" : ref < 0 ? "down" : "flat";
  const arrow = dir === "up" ? "▲ " : dir === "down" ? "▼ " : "";
  const dec = options.decimals ?? 2;
  let body;
  switch (options.show) {
    case "abs":
      body = fmtAbs(abs, dec);
      break;
    case "pct":
      body = fmtPct(pct);
      break;
    default:
      body = `${fmtAbs(abs, dec)}  ${fmtPct(pct)}`;
  }
  return { dir, text: arrow + body };
}

export function rangeText(lo, hi, decimals = 2) {
  if (typeof lo !== "number" && typeof hi !== "number") return DASH;
  return `${fmtPrice(lo, decimals)} – ${fmtPrice(hi, decimals)}`;
}

function simple(type, text, className = "") {
  return h("div", `el el-${type} ${className}`.trim(), text);
}

function stat(type, shortKey, value) {
  const box = h("div", `el el-${type} el-stat`);
  box.append(h("span", "lbl", t(shortKey)), h("span", "val", value));
  return box;
}

const decOf = (ctx) => ctx?.decimals ?? 2;

export const ELEMENTS = {
  name: {
    label: t("el.name"),
    options: [
      { key: "show", kind: "select", label: "opt.show", default: "name", choices: ["name", "ticker", "both"].map((v) => ({ value: v, label: `opt.show.${v}` })) },
    ],
    render(quote, el, ctx) {
      const opts = el.options ?? {};
      const box = h("div", "el el-name");
      const name = quote?.name || ctx.stock?.name || ctx.stock?.symbol || DASH;
      const ticker = ctx.stock?.symbol || DASH;
      if (opts.show === "both") box.append(h("span", "main", name), h("span", "sub", ticker));
      else box.append(h("span", "main", opts.show === "ticker" ? ticker : name));
      return box;
    },
  },

  price: {
    label: t("el.price"),
    options: [{ key: "decimals", kind: "number", label: "opt.decimals", default: 2, min: 0, max: 4 }],
    render(quote, el) {
      return simple("price", fmtPrice(quote?.price, el.options?.decimals ?? 2));
    },
  },

  change: {
    label: t("el.change"),
    options: [
      { key: "show", kind: "select", label: "opt.show", default: "both", choices: ["pct", "abs", "both"].map((v) => ({ value: v, label: `opt.show.${v}` })) },
    ],
    render(quote, el, ctx) {
      const { dir, text } = changeParts(quote, { ...el.options, decimals: decOf(ctx) });
      return simple("change", text, dir);
    },
  },

  chart: {
    label: t("el.chart"),
    options: [
      { key: "period", kind: "select", label: "opt.period", default: "1d", choices: PERIOD_CHOICES },
      { key: "show_limits", kind: "bool", label: "opt.show_limits", default: true },
    ],
    render(quote, el, ctx) {
      const box = h("div", "el el-chart");
      const period = el.options?.period ?? "1d";
      const series = ctx.series?.(period);
      if (!series || series.points.length < 2) {
        // Not in the state yet: ask once; the board re-renders when the series event arrives.
        if (!series) ctx.requestSeries?.(ctx.stock.symbol, period);
        box.append(h("span", "none", DASH));
        return box;
      }
      const up = typeof quote?.change_pct === "number" ? quote.change_pct >= 0 : true;
      const limits = el.options?.show_limits === false ? [] : ctx.limits ?? [];
      // The board keeps one mounted chart per row and period (ctx.charts) and hands it back
      // here, so a poll round only calls update() instead of rebuilding uPlot on a Pi.
      const key = `chart|${period}`;
      const limitsKey = JSON.stringify(limits);
      const prev = ctx.charts?.get(key);
      if (prev) {
        prev.used = true;
        if (prev.series !== series || prev.limitsKey !== limitsKey || prev.up !== up) {
          prev.handle.update(series, limits, up);
          Object.assign(prev, { series, limitsKey, up });
        }
        return prev.box;
      }
      const handle = mountChart(box, series, { limits, up });
      ctx.charts?.set(key, { box, handle, series, limitsKey, up, used: true });
      return box;
    },
  },

  open: {
    label: t("el.open"),
    render: (quote, el, ctx) => stat("open", "el.short.open", fmtPrice(quote?.open, decOf(ctx))),
  },

  prev_close: {
    label: t("el.prev_close"),
    render: (quote, el, ctx) => stat("prev_close", "el.short.prev_close", fmtPrice(quote?.prev_close, decOf(ctx))),
  },

  day_range: {
    label: t("el.day_range"),
    render: (quote, el, ctx) =>
      stat("day_range", "el.short.day_range", rangeText(quote?.day_low, quote?.day_high, decOf(ctx))),
  },

  volume: {
    label: t("el.volume"),
    render: (quote) => stat("volume", "el.short.volume", fmtVolume(quote?.volume)),
  },

  range_52w: {
    label: t("el.range_52w"),
    render: (quote, el, ctx) =>
      stat("range_52w", "el.short.range_52w", rangeText(quote?.low_52w, quote?.high_52w, decOf(ctx))),
  },

  currency: {
    label: t("el.currency"),
    render: (quote) => simple("currency", quote?.currency || DASH),
  },

  market_state: {
    label: t("el.market_state"),
    render(quote) {
      const state = quote?.market_state;
      const open = state === "REGULAR" || state === "ALWAYS";
      return simple("market_state", state ? t(`market.${state}`) : DASH, open ? "open" : "closed");
    },
  },

  updated: {
    label: t("el.updated"),
    render: (quote, el, ctx) =>
      stat("updated", "el.short.updated", fmtAgo(quote?.fetched_at, ctx.now) || DASH),
  },

  extended: {
    label: t("el.extended"),
    render(quote, el, ctx) {
      const state = quote?.market_state;
      const has = (state === "PRE" || state === "POST") && typeof quote?.ext_price === "number";
      const key = state === "PRE" ? "el.short.pre" : state === "POST" ? "el.short.post" : "el.short.extended";
      const value = has ? `${fmtPrice(quote.ext_price, decOf(ctx))}  ${fmtPct(quote.ext_change_pct)}` : DASH;
      return stat("extended", key, value);
    },
  },
};
