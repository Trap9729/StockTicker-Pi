// Shared by the pure settings helpers. No DOM: importable in Node.

export const clone = (x) => JSON.parse(JSON.stringify(x));

// crypto.randomUUID only exists in secure contexts; a phone reaching the kiosk over http://10.x
// is not one, so fall back to getRandomValues and finally Math.random.
export function newId() {
  const c = globalThis.crypto;
  if (typeof c?.randomUUID === "function") return c.randomUUID();
  const b = new Uint8Array(16);
  if (typeof c?.getRandomValues === "function") c.getRandomValues(b);
  else for (let i = 0; i < 16; i++) b[i] = Math.floor(Math.random() * 256);
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const hex = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

// New array with the item at `from` moved to `to`; bad indexes leave the order alone.
export function moveItem(list, from, to) {
  const out = [...list];
  const ok = (i) => Number.isInteger(i) && i >= 0 && i < list.length;
  if (!ok(from) || !ok(to) || from === to) return out;
  const [item] = out.splice(from, 1);
  out.splice(to, 0, item);
  return out;
}
