// Frame shared by every settings screen: header with back, title, extra actions and Spara,
// and a scrolling body. `ctx` = { state, editor, go(hash), openStock(id) } from index.js.

import { el as h } from "../../dom.js";
import { t } from "../../i18n.js";
import { stockHash } from "./route.js";
import { btn } from "./ui.js";

export const openStock = (ctx, id) => ctx.go(stockHash(id));

// frame(ctx, { title, back, backHash | onBack, actions?: Node[], onSaved?, editable = true })
// -> { root, body, header, refresh() }. refresh() re-evaluates the Spara button after a change.
export function frame(ctx, { title, back, backHash, onBack, actions = [], onSaved, editable = true }) {
  const root = h("section", "settings");
  const header = h("header", "shead");
  const backBtn = btn(`‹ ${back}`, "back", onBack ?? (() => ctx.go(backHash)));
  const bar = h("div", "sactions");
  bar.append(...actions);
  let save = null;
  if (editable && ctx.editor) {
    save = btn(t("settings.save"), "primary", async () => {
      if (await ctx.editor.save()) onSaved?.();
      refresh();
    });
    bar.append(save);
  }
  header.append(backBtn, h("h1", "stitle", title), bar);
  const body = h("div", "sbody");
  root.append(header, body);

  function refresh() {
    if (save) save.disabled = !ctx.editor.isDirty();
  }
  refresh();
  return { root, body, header, refresh };
}
