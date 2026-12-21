// Number and time formatting for the Swedish UI. Pure; no DOM.
// Grouping uses whatever Intl gives for sv-SE (U+00A0 no-break space in Node 20 and Chromium),
// so a price never wraps in the middle of "97 412". Missing values always render as DASH.

export const DASH = "–";
export const MINUS = "\u2212";

const fmtCache = new Map();
function nf(min, max) {
  const key = `${min}/${max}`;
  let f = fmtCache.get(key);
  if (!f) {
    f = new Intl.NumberFormat("sv-SE", { minimumFractionDigits: min, maximumFractionDigits: max });
    fmtCache.set(key, f);
  }
  return f;
}

const isNum = (v) => typeof v === "number" && Number.isFinite(v);

export function fmtPrice(v, decimals = 2) {
  if (!isNum(v)) return DASH;
  return nf(decimals, decimals).format(v);
}

function signed(v, decimals) {
  const s = nf(decimals, decimals).format(Math.abs(v));
  // A value that rounds to zero has no direction; do not print "+0,0" or "−0,0".
  if (Number(Math.abs(v).toFixed(decimals)) === 0) return s;
  return (v < 0 ? MINUS : "+") + s;
}

export function fmtPct(v) {
  if (!isNum(v)) return DASH;
  return `${signed(v, 1)} %`;
}

export function fmtAbs(v, decimals = 2) {
  if (!isNum(v)) return DASH;
  return signed(v, decimals);
}

export function fmtVolume(v) {
  if (!isNum(v)) return DASH;
  const units = [
    [1e9, "Md"],
    [1e6, "M"],
    [1e3, "k"],
  ];
  for (const [size, suffix] of units) {
    if (v >= size) {
      const scaled = v / size;
      return `${nf(0, scaled >= 100 ? 0 : 1).format(scaled)} ${suffix}`;
    }
  }
  return nf(0, 0).format(v);
}

const MAX_AGO_S = 7 * 86400;

// `fetchedAt` and `now` are epoch seconds. The Pi has no RTC, so a clock that is behind (or
// ahead) must never produce "-3 min sedan" or "19000 d sedan": show nothing instead.
export function fmtAgo(fetchedAt, now) {
  if (!isNum(fetchedAt) || !isNum(now)) return "";
  const diff = now - fetchedAt;
  if (diff < 0 || diff > MAX_AGO_S) return "";
  if (diff < 60) return "nyss";
  if (diff < 3600) return `${Math.floor(diff / 60)} min sedan`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} h sedan`;
  return `${Math.floor(diff / 86400)} d sedan`;
}
