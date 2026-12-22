// The Wi-Fi status shared by the status bar and the settings screen, kept in state.wifi. It comes
// from two places: the "wifi" SSE event and the answers to our own requests.

export function createWifiStore({ state, get, onChange }) {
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
      const res = await get();
      if (seq === before) set(res.status);
      return res.saved;
    },
  };
}
