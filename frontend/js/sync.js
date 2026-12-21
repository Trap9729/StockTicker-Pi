// What to do with an SSE `hello` (pure, unit-tested).
//   "reload"  the backend runs another version than the page: load the new frontend
//   "first"   the first hello of this page: the state we just fetched is current
//   "resync"  a later hello means the stream reconnected: events published while it was down
//             (alerts, settings, source status) are lost, so fetch /api/state again
export function helloAction({ seenHello, loadedVersion }, ev) {
  if (ev.version !== loadedVersion) return "reload";
  return seenHello ? "resync" : "first";
}
