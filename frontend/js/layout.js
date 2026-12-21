// Pure layout maths for the board. No DOM.

export function pages(stocks, perPage) {
  const n = Math.max(1, Math.floor(perPage) || 1);
  const out = [];
  for (let i = 0; i < stocks.length; i += n) out.push(stocks.slice(i, i + n));
  return out;
}

// Grid mode: squarest tiles for n stocks (wider than tall, matching the 16:10 screen).
export function gridDims(n) {
  if (n <= 1) return { cols: 1, rows: 1 };
  if (n === 2) return { cols: 2, rows: 1 };
  if (n <= 4) return { cols: 2, rows: 2 };
  if (n <= 6) return { cols: 3, rows: 2 };
  if (n <= 9) return { cols: 3, rows: 3 };
  if (n <= 12) return { cols: 4, rows: 3 };
  return { cols: 4, rows: 4 };
}

// Rows share the height left under the status bar: about 148 px at 5 rows, 93 px at 8.
export function rowHeight(perPage, screenH = 800, statusH = 56) {
  const n = Math.max(1, Math.floor(perPage) || 1);
  return Math.floor((screenH - statusH) / n);
}
