// Settings host: home tiles and the screen switch. Each screen edits its own working copy of
// the settings (see editor.js) and is left through go(), which asks "Spara ändringar?" first
// when there is something unsaved.
//
//   const settings = renderSettings(root, state, { onDone });
//   settings.show(route)    // route from route.js
//   settings.destroy()

import { el as h } from "../../dom.js";
import { t } from "../../i18n.js";
import { renderDisplay } from "./display.js";
import { createEditor } from "./editor.js";
import { renderRows } from "./rows.js";
import { BOARD_HASH, SETTINGS_HASH } from "./route.js";
import { frame } from "./screen.js";
import { renderStockEditor } from "./stock-editor.js";
import { renderStocks } from "./stocks.js";
import { renderSystem } from "./system.js";
import { btn, dialog } from "./ui.js";
import { renderUpdate } from "./update.js";

const TILES = [
  { key: "stocks", hash: "#/settings/stocks" },
  { key: "rows", hash: "#/settings/rows" },
  { key: "display", hash: "#/settings/display" },
  { key: "wifi", hash: "#/settings/wifi" },
  { key: "system", hash: "#/settings/system" },
  { key: "update", hash: "#/settings/update" },
];

export function renderSettings(root, state) {
  const host = h("div", "settings-host");
  root.replaceChildren(host);
  let current = null; // { root, editor?, destroy() }
  let closeDialog = null;
  let lastRoute = null;
  let lastList = "#/settings/stocks"; // where the stock editor's back button goes

  function go(hash) {
    const editor = current?.editor;
    if (editor?.isDirty() && !closeDialog) {
      closeDialog = dialog(t("settings.unsaved"), [
        {
          label: t("settings.save"),
          primary: true,
          onTap: async () => {
            closeDialog = null;
            if (await editor.save()) location.hash = hash;
          },
        },
        {
          label: t("settings.discard"),
          onTap: () => {
            closeDialog = null;
            location.hash = hash;
          },
        },
      ]);
      return;
    }
    if (!closeDialog) location.hash = hash;
  }

  function placeholder(ctx, titleKey) {
    const f = frame(ctx, { title: t(titleKey), back: t("settings.back"), backHash: SETTINGS_HASH, editable: false });
    f.body.append(h("p", "empty-note", t("settings.later")));
    return { root: f.root, destroy() {} };
  }

  function home(ctx) {
    const f = frame(ctx, {
      title: t("settings.title"),
      back: t("settings.done"),
      backHash: BOARD_HASH,
      editable: false,
    });
    const grid = h("div", "tiles");
    for (const tile of TILES) grid.append(btn(t(`settings.tile.${tile.key}`), "tile", () => go(tile.hash)));
    f.body.append(grid, btn(t("settings.done"), "primary done", () => go(BOARD_HASH)));
    return { root: f.root, destroy() {} };
  }

  function show(route) {
    lastRoute = route;
    current?.destroy();
    closeDialog?.();
    closeDialog = null;
    const screen = route.screen ?? "home";
    if (screen === "stocks" || screen === "rows") lastList = `#/settings/${screen}`;
    // Screens that edit settings get a fresh working copy of whatever is live right now.
    const ctx = { state, go, editor: ["stocks", "rows", "display", "stock", "system"].includes(screen) ? createEditor(state) : null };
    switch (screen) {
      case "stocks":
        current = renderStocks(ctx);
        break;
      case "rows":
        current = renderRows(ctx);
        break;
      case "display":
        current = renderDisplay(ctx);
        break;
      case "stock":
        current = renderStockEditor(ctx, route.id, lastList);
        break;
      case "system":
        current = renderSystem(ctx);
        break;
      case "update":
        current = renderUpdate(ctx);
        break;
      case "wifi":
        current = placeholder(ctx, `settings.tile.${screen}`);
        break;
      default:
        current = home(ctx);
    }
    host.replaceChildren(current.root);
  }

  return {
    show,
    // state.settings changed (SSE): sync the open screen's working copy, redraw if it adopted new settings.
    rebase() {
      if (!current?.editor?.rebase() || !lastRoute) return;
      // A screen that can redraw in place does (a rebuild would close an open calibration).
      if (current.redraw) current.redraw();
      else show(lastRoute);
    },
    destroy() {
      current?.destroy();
      closeDialog?.();
      host.remove();
    },
  };
}
