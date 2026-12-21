// Fan-out for server events that only a single open screen cares about (update progress,
// calibration steps). main.js emits every event it does not handle itself; screens subscribe
// while they are open and must call the returned unsubscribe when they close.

const listeners = new Set();

export function subscribeEvents(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function emitEvent(ev) {
  for (const fn of [...listeners]) {
    try {
      fn(ev);
    } catch (err) {
      console.warn("event listener failed", err);
    }
  }
}
