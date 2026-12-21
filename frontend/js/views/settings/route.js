// Hash routes. Pure: importable in Node.
//   #/                      board
//   #/settings              settings home
//   #/settings/<screen>     stocks | rows | display | wifi | system | update
//   #/settings/stock/<id>   one stock's elements and price limits

const SCREENS = new Set(["stocks", "rows", "display", "wifi", "system", "update"]);

export const BOARD_HASH = "#/";
export const SETTINGS_HASH = "#/settings";
export const stockHash = (id) => `#/settings/stock/${encodeURIComponent(id)}`;

export function parseRoute(hash) {
  const parts = String(hash ?? "").replace(/^#\/?/, "").split("/").filter((p, i, a) => p !== "" || i < a.length - 1);
  if (parts[0] !== "settings") return { name: "board" };
  const screen = parts[1];
  if (screen === "stock") {
    let id = "";
    try {
      id = decodeURIComponent(parts[2] ?? "");
    } catch {
      id = "";
    }
    return id ? { name: "settings", screen: "stock", id } : { name: "settings", screen: "stocks" };
  }
  if (SCREENS.has(screen)) return { name: "settings", screen };
  return { name: "settings", screen: "home" };
}
