// Night mode in the page: a full-screen layer while the backend says "dim" or "off". A tap on it
// wakes the display and never reaches what is underneath.

// The layer stays (invisible) this long after "day": with the screen off, the backend wakes on
// the touch itself, so "day" can arrive while that same tap is still on its way to the page.
export const RELEASE_MS = 600;

export function createNightOverlay({
  wake,
  doc = document,
  setTimeoutFn = (fn, ms) => setTimeout(fn, ms),
  clearTimeoutFn = (h) => clearTimeout(h),
}) {
  let node = null;
  let timer = null;

  function swallow(e) {
    e.preventDefault();
    e.stopPropagation();
  }

  function create() {
    const n = doc.createElement("div");
    n.addEventListener("pointerdown", (e) => {
      swallow(e);
      wake();
    });
    for (const type of ["pointerup", "mousedown", "touchend", "click"]) n.addEventListener(type, swallow);
    doc.body.append(n);
    return n;
  }

  function release() {
    node?.remove();
    node = null;
    timer = null;
  }

  return {
    // "day" | "dim" | "off"
    set(state) {
      if (state === "dim" || state === "off") {
        if (timer !== null) clearTimeoutFn(timer);
        timer = null;
        node ??= create();
        node.className = `night-overlay night-${state}`;
      } else if (node && timer === null) {
        node.className = "night-overlay night-leaving";
        timer = setTimeoutFn(release, RELEASE_MS);
      }
    },
  };
}
