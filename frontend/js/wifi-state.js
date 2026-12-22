// The Wi-Fi status shared by the status bar and the settings screen, kept in state.wifi. It comes
// from two places: the "wifi" SSE event and the answers to our own requests.

// watchPortal() is called before a request and returns what takes the answer's `portal_open`.
export function createWifiStore({ state, get, onChange, watchPortal }) {
  let seq = 0;

  function set(status) {
    seq++;
    state().wifi = status;
    onChange(status);
  }

  return {
    set,
    // GET /api/wifi. Returns the saved networks. It runs nmcli and can take seconds, so a status
    // that arrived meanwhile is newer than the one in the answer and wins.
    async refresh() {
      const before = seq;
      const portal = watchPortal?.();
      const res = await get();
      portal?.(res.portal_open);
      if (seq === before) set(res.status);
      return res.saved;
    },
  };
}
