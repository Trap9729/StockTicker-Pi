// Horizontal swipe recogniser. The pure part (swipeDirection) is unit-tested; attachSwipe wires
// it to pointer events. (PyroTV's gestures.js is a double-tap recogniser; the board needs a
// swipe, so this is new but follows the same split: pure logic + thin DOM glue.)

export const MIN_DISTANCE = 80; // px; a finger wobble on a tap is far below this
export const MAX_DURATION_MS = 800; // slower drags are not swipes
const HORIZONTAL_RATIO = 1.5; // must be clearly more horizontal than vertical

// -> "left" (finger moved left: next page), "right" (previous page) or null.
export function swipeDirection(dx, dy, dtMs) {
  if (dtMs > MAX_DURATION_MS) return null;
  if (Math.abs(dx) < MIN_DISTANCE) return null;
  if (Math.abs(dx) < Math.abs(dy) * HORIZONTAL_RATIO) return null;
  return dx < 0 ? "left" : "right";
}

export function attachSwipe(node, { onLeft, onRight }) {
  let start = null;
  const down = (e) => {
    start = { x: e.clientX, y: e.clientY, t: e.timeStamp, id: e.pointerId };
  };
  const up = (e) => {
    if (!start || e.pointerId !== start.id) return;
    const dir = swipeDirection(e.clientX - start.x, e.clientY - start.y, e.timeStamp - start.t);
    start = null;
    if (dir === "left") onLeft?.();
    else if (dir === "right") onRight?.();
  };
  const cancel = () => {
    start = null;
  };
  node.addEventListener("pointerdown", down);
  node.addEventListener("pointerup", up);
  node.addEventListener("pointercancel", cancel);
  return () => {
    node.removeEventListener("pointerdown", down);
    node.removeEventListener("pointerup", up);
    node.removeEventListener("pointercancel", cancel);
  };
}
