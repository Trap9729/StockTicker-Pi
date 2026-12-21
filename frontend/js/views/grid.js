// Grid mode: up to 16 price-only tiles on one page (no rotation).
// renderGrid(root, state, opts) -> { update(), destroy() }. Tile nodes are kept per stock.id and
// only their text and classes are patched on update; tiles are rebuilt only when the stock list
// changes (board.js destroys the grid when the mode changes).

import { el as h } from "../dom.js";
import { fmtPct, fmtPrice } from "../format.js";
import { isStale } from "../elements.js";
import { gridDims } from "../layout.js";

export const MAX_TILES = 16;

export function renderGrid(root, state, { screenH = 800, statusH = 56 } = {}) {
  const grid = h("div", "grid");
  root.append(grid);
  const tiles = new Map(); // stock.id -> { node, name, price, pct }
  let key = "";

  function build() {
    const name = h("div", "t-name");
    const price = h("div", "t-price");
    const pct = h("div", "t-pct");
    const node = h("div", "tile");
    node.append(name, price, pct);
    return { node, name, price, pct };
  }

  function update() {
    const stocks = (state.settings.stocks ?? []).slice(0, MAX_TILES);
    const { cols, rows } = gridDims(stocks.length);
    grid.style.setProperty("--cols", cols);
    grid.style.setProperty("--rows", rows);
    grid.style.setProperty("--th", `${Math.floor((screenH - statusH) / rows)}px`);

    const nextKey = stocks.map((s) => s.id).join("|");
    if (nextKey !== key) {
      key = nextKey;
      const keep = new Set(stocks.map((s) => s.id));
      for (const [id, tile] of tiles) {
        if (!keep.has(id)) {
          tile.node.remove();
          tiles.delete(id);
        }
      }
      for (const s of stocks) if (!tiles.has(s.id)) tiles.set(s.id, build());
      grid.replaceChildren(...stocks.map((s) => tiles.get(s.id).node));
    }

    const now = Date.now() / 1000;
    const intervalS = state.source?.interval_s ?? 0;
    const alerting = new Set((state.alerts ?? []).map((a) => a.stock_id));
    for (const stock of stocks) {
      const tile = tiles.get(stock.id);
      const quote = state.quotes?.[stock.symbol];
      const pctVal = quote?.change_pct;
      const dir = typeof pctVal !== "number" ? "none" : pctVal > 0 ? "up" : pctVal < 0 ? "down" : "flat";
      let cls = `tile ${dir}`;
      if (isStale(quote, intervalS, now)) cls += " stale";
      if (alerting.has(stock.id)) cls += " alerting";
      if (tile.node.className !== cls) tile.node.className = cls;
      setText(tile.name, quote?.name || stock.name || stock.symbol);
      setText(tile.price, fmtPrice(quote?.price));
      setText(tile.pct, fmtPct(pctVal));
    }
  }

  function setText(node, text) {
    if (node.textContent !== text) node.textContent = text;
  }

  update();
  return {
    update,
    destroy() {
      grid.remove();
      tiles.clear();
    },
  };
}
