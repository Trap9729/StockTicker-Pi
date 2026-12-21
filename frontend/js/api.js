// Thin client for the StockTicker backend. JSON in/out; non-2xx -> ApiError.

export class ApiError extends Error {
  constructor(status, body) {
    const detail = body && typeof body === "object" ? (body.detail ?? body.error) : body;
    super(`HTTP ${status}${detail ? `: ${typeof detail === "string" ? detail : JSON.stringify(detail)}` : ""}`);
    this.name = "ApiError";
    this.status = status;
    this.body = body;
  }
}

const enc = encodeURIComponent;

export async function api(method, path, body) {
  const init = { method, headers: {} };
  if (body !== undefined && body !== null) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  const res = await fetch(path, init);
  if (res.status === 204) return null;
  const text = await res.text();
  let parsed = text || null;
  if (text) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = text;
    }
  }
  if (!res.ok) throw new ApiError(res.status, parsed);
  return parsed;
}

export const getState = () => api("GET", "/api/state");
export const putSettings = (settings) => api("PUT", "/api/settings", settings);
export const searchStocks = (q) => api("GET", `/api/search?q=${enc(q)}`);
export const getSeries = (symbol, period) => api("GET", `/api/series/${enc(symbol)}?period=${enc(period)}`);
export const ackAlert = (id) => api("POST", `/api/alerts/${enc(id)}/ack`);

// An older backend (or the static mount alone) answers 404/405: expected and ignored.
// A lost POST must not make the updater roll back, so network errors and 5xx are retried
// after 1, 2, 4 and 8 s; any other answer (2xx, 404, 405, other 4xx) ends it.
export const HEALTH_RETRY_MS = [1000, 2000, 4000, 8000];

export async function reportUiHealthy(
  version,
  { post = () => api("POST", "/api/health/ui", { version }), sleep = (ms) => new Promise((r) => setTimeout(r, ms)) } = {},
) {
  for (let attempt = 0; ; attempt++) {
    try {
      await post();
      return;
    } catch (err) {
      const retryable = !(err instanceof ApiError) || err.status >= 500;
      if (!retryable) {
        if (err.status !== 404 && err.status !== 405) console.warn("ui health report failed", err);
        return;
      }
      if (attempt >= HEALTH_RETRY_MS.length) {
        console.warn("ui health report failed", err);
        return;
      }
      await sleep(HEALTH_RETRY_MS[attempt]);
    }
  }
}

// Server-Sent Events with reconnect (1 s doubling to 10 s; reset once data flows).
const BACKOFF_MIN = 1000;
const BACKOFF_MAX = 10000;

export function openEvents(
  onEvent,
  {
    url = "/api/events",
    EventSourceImpl = globalThis.EventSource,
    setTimeoutFn = (fn, ms) => setTimeout(fn, ms),
    clearTimeoutFn = (h) => clearTimeout(h),
  } = {},
) {
  let es = null;
  let timer = null;
  let delay = BACKOFF_MIN;
  let closed = false;

  function connect() {
    timer = null;
    if (closed) return;
    const src = new EventSourceImpl(url);
    es = src;
    src.onopen = () => {
      delay = BACKOFF_MIN;
    };
    src.onmessage = (msg) => {
      if (src !== es) return;
      delay = BACKOFF_MIN;
      let data;
      try {
        data = JSON.parse(msg.data);
      } catch {
        return;
      }
      onEvent(data);
    };
    src.onerror = () => {
      if (src !== es) return;
      src.close();
      es = null;
      if (closed) return;
      timer = setTimeoutFn(connect, delay);
      delay = Math.min(delay * 2, BACKOFF_MAX);
    };
  }

  connect();
  return {
    close() {
      closed = true;
      if (timer !== null) clearTimeoutFn(timer);
      timer = null;
      if (es) es.close();
      es = null;
    },
  };
}
