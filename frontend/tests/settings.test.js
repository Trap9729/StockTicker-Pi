import { test } from "node:test";
import assert from "node:assert/strict";
import { ApiError } from "../js/api.js";
import { ELEMENTS } from "../js/elements.js";
import { createEditor, mergeArmed } from "../js/views/settings/editor.js";
import { parseRoute, stockHash } from "../js/views/settings/route.js";
import { dropIndex } from "../js/views/settings/ui.js";
import {
  MAX_STOCKS, addLimit, addStock, moveStock, parseSwedishNumber, removeLimit, removeStock, replaceStock,
} from "../js/views/settings/stocks.js";
import {
  copyToAll, effectiveElements, moveElement, resetElements, saveAsTemplate, setOption, setStockElements,
  toggleElement,
} from "../js/views/settings/rows.js";
import { STEP_SECONDS, stepRows, stepSeconds, updateDisplay } from "../js/views/settings/display.js";

const el = (type, enabled = true, options = {}) => ({ type, enabled, options });
const template = () => [el("name", true, { show: "name" }), el("price", true, { decimals: 2 }), el("chart", false, { period: "1d", show_limits: true })];
const mk = (symbol, id = `id-${symbol}`) => ({ id, symbol, name: symbol, elements: null, limits: [] });
const settingsWith = (...symbols) => ({
  schema_version: 1,
  stocks: symbols.map((s) => mk(s)),
  template: template(),
  display: { mode: "rows", rows_per_page: 5, page_seconds: 10 },
});
const seqIds = () => {
  let n = 0;
  return () => `new-${++n}`;
};

// ---- stocks -------------------------------------------------------------------------

test("addStock appends a stock with elements null and a fresh id, without touching the input", () => {
  const before = settingsWith("TEL2-B.ST");
  const frozen = JSON.stringify(before);
  const { settings, error } = addStock(before, { symbol: "BTC-USD", name: "Bitcoin USD", exchange: "CCC" }, seqIds());
  assert.equal(error, null);
  assert.equal(JSON.stringify(before), frozen);
  assert.equal(settings.stocks.length, 2);
  assert.deepEqual(settings.stocks[1], { id: "new-1", symbol: "BTC-USD", name: "Bitcoin USD", elements: null, limits: [] });
});

test("addStock without an id function uses a real unique id", () => {
  const a = addStock(settingsWith(), { symbol: "A", name: "A" }).settings.stocks[0].id;
  const b = addStock(settingsWith(), { symbol: "B", name: "B" }).settings.stocks[0].id;
  assert.ok(a && b && a !== b);
});

test("addStock refuses the 17th stock with Max 16 aktier", () => {
  const full = settingsWith(...Array.from({ length: MAX_STOCKS }, (_, i) => `S${i}`));
  const { settings, error } = addStock(full, { symbol: "EXTRA", name: "Extra" });
  assert.equal(error, "Max 16 aktier");
  assert.equal(settings.stocks.length, 16);
});

test("addStock refuses a duplicate symbol (case-insensitive)", () => {
  const { settings, error } = addStock(settingsWith("TEL2-B.ST"), { symbol: "tel2-b.st", name: "x" });
  assert.equal(error, "Aktien finns redan");
  assert.equal(settings.stocks.length, 1);
});

test("addStock falls back to the symbol when the hit has no name and refuses an empty symbol", () => {
  const ok = addStock(settingsWith(), { symbol: "XYZ", name: "" }, seqIds());
  assert.equal(ok.settings.stocks[0].name, "XYZ");
  assert.ok(addStock(settingsWith(), { symbol: "  ", name: "x" }).error);
});

test("moveStock reorders and returns a new object", () => {
  const before = settingsWith("A", "B", "C");
  const after = moveStock(before, 0, 2);
  assert.deepEqual(after.stocks.map((s) => s.symbol), ["B", "C", "A"]);
  assert.deepEqual(before.stocks.map((s) => s.symbol), ["A", "B", "C"]);
  assert.notEqual(after, before);
  assert.deepEqual(moveStock(before, 2, 1).stocks.map((s) => s.symbol), ["A", "C", "B"]);
});

test("moveStock ignores out-of-range indexes", () => {
  const before = settingsWith("A", "B");
  assert.deepEqual(moveStock(before, 0, 5).stocks.map((s) => s.symbol), ["A", "B"]);
  assert.deepEqual(moveStock(before, -1, 0).stocks.map((s) => s.symbol), ["A", "B"]);
});

test("removeStock drops the stock by id and leaves the input alone", () => {
  const before = settingsWith("A", "B");
  const after = removeStock(before, "id-A");
  assert.deepEqual(after.stocks.map((s) => s.symbol), ["B"]);
  assert.equal(before.stocks.length, 2);
  assert.equal(removeStock(before, "nope").stocks.length, 2);
});

test("replaceStock swaps one stock by id", () => {
  const before = settingsWith("A", "B");
  const after = replaceStock(before, { ...mk("B"), name: "Bee" });
  assert.equal(after.stocks[1].name, "Bee");
  assert.equal(before.stocks[1].name, "B");
});

// ---- Swedish numbers ----------------------------------------------------------------

test("parseSwedishNumber reads a decimal comma", () => {
  assert.deepEqual(parseSwedishNumber("140,5"), { value: 140.5, error: null });
  assert.equal(parseSwedishNumber("140.5").value, 140.5);
  assert.equal(parseSwedishNumber("  97412 ").value, 97412);
});

test("parseSwedishNumber accepts a space or a no-break space as thousands separator", () => {
  assert.equal(parseSwedishNumber("1 234,5").value, 1234.5);
  assert.equal(parseSwedishNumber("1\u00a0234,5").value, 1234.5);
  assert.equal(parseSwedishNumber("1\u202f234,5").value, 1234.5);
});

test("parseSwedishNumber rejects invalid input with Ogiltigt pris", () => {
  for (const bad of ["", "abc", "1,2,3", "12e3", "-5", "0", "0,0", "1.234,5", ",", "Infinity", "140,5 kr"]) {
    const r = parseSwedishNumber(bad);
    assert.equal(r.error, "Ogiltigt pris", `input ${JSON.stringify(bad)}`);
    assert.equal(r.value, null);
  }
});

// ---- limits -------------------------------------------------------------------------

test("addLimit parses a Swedish level, adds defaults and never mutates the stock", () => {
  const stock = mk("TEL2-B.ST");
  const { stock: next, error } = addLimit(stock, { direction: "above", level: "140,5", repeat: true }, seqIds());
  assert.equal(error, null);
  assert.equal(stock.limits.length, 0);
  assert.deepEqual(next.limits, [{ id: "new-1", direction: "above", level: 140.5, repeat: true, margin_pct: 0.5, armed: true }]);
});

test("addLimit takes a numeric level and keeps the order", () => {
  const a = addLimit(mk("X"), { direction: "above", level: 10, repeat: false }, seqIds()).stock;
  const b = addLimit(a, { direction: "below", level: 5, repeat: false }, () => "second").stock;
  assert.deepEqual(b.limits.map((l) => [l.direction, l.level]), [["above", 10], ["below", 5]]);
});

test("addLimit rejects level <= 0, unparsable input and a bad direction, returning the stock unchanged", () => {
  const stock = mk("X");
  for (const level of ["0", "-1", "abc", "", 0, -3, NaN]) {
    const r = addLimit(stock, { direction: "above", level, repeat: false });
    assert.equal(r.error, "Ogiltigt pris", `level ${String(level)}`);
    assert.deepEqual(r.stock, stock);
  }
  assert.ok(addLimit(stock, { direction: "sideways", level: "5", repeat: false }).error);
});

test("removeLimit removes by id without mutating", () => {
  const stock = { ...mk("X"), limits: [{ id: "a", direction: "above", level: 1 }, { id: "b", direction: "below", level: 2 }] };
  const next = removeLimit(stock, "a");
  assert.deepEqual(next.limits.map((l) => l.id), ["b"]);
  assert.equal(stock.limits.length, 2);
});

// ---- elements -----------------------------------------------------------------------

test("toggleElement flips enabled for one type without mutating", () => {
  const before = template();
  const after = toggleElement(before, "chart");
  assert.equal(after.find((e) => e.type === "chart").enabled, true);
  assert.equal(before.find((e) => e.type === "chart").enabled, false);
  assert.equal(after.find((e) => e.type === "price").enabled, true);
});

test("moveElement reorders and ignores bad indexes", () => {
  const before = template();
  assert.deepEqual(moveElement(before, 0, 2).map((e) => e.type), ["price", "chart", "name"]);
  assert.deepEqual(before.map((e) => e.type), ["name", "price", "chart"]);
  assert.deepEqual(moveElement(before, 1, 9).map((e) => e.type), ["name", "price", "chart"]);
});

test("setOption changes one option and keeps the others; the input is untouched", () => {
  const before = template();
  const after = setOption(before, "chart", "period", "5d");
  assert.deepEqual(after.find((e) => e.type === "chart").options, { period: "5d", show_limits: true });
  assert.equal(before.find((e) => e.type === "chart").options.period, "1d");
  assert.deepEqual(setOption(before, "price", "decimals", 3).find((e) => e.type === "price").options, { decimals: 3 });
});

test("effectiveElements is a copy of the template when the stock has none", () => {
  const s = settingsWith("A");
  const eff = effectiveElements(s, s.stocks[0]);
  assert.deepEqual(eff, s.template);
  eff[0].enabled = false;
  assert.equal(s.template[0].enabled, true);
});

test("setStockElements writes a stock's own elements; resetElements returns it to the template", () => {
  const s = settingsWith("A", "B");
  const own = toggleElement(effectiveElements(s, s.stocks[0]), "chart");
  const set = setStockElements(s, "id-A", own);
  assert.equal(set.stocks[0].elements.find((e) => e.type === "chart").enabled, true);
  assert.equal(set.stocks[1].elements, null);
  assert.equal(s.stocks[0].elements, null);
  assert.equal(resetElements(set, "id-A").stocks[0].elements, null);
});

test("copyToAll gives every stock its own deep copy of the source's effective elements", () => {
  const s = settingsWith("A", "B", "C");
  const withOwn = setStockElements(s, "id-A", toggleElement(effectiveElements(s, s.stocks[0]), "chart"));
  const all = copyToAll(withOwn, "id-A");
  for (const st of all.stocks) assert.deepEqual(st.elements, withOwn.stocks[0].elements);
  // Independent copies: mutating one does not leak into another, nor into the source or input.
  all.stocks[1].elements[0].options.show = "ticker";
  all.stocks[1].elements[2].enabled = false;
  assert.equal(all.stocks[2].elements[0].options.show, "name");
  assert.equal(all.stocks[0].elements[2].enabled, true);
  assert.equal(withOwn.stocks[1].elements, null);
  assert.notEqual(all.stocks[0].elements, all.stocks[1].elements);
});

test("copyToAll from a stock on the template copies the template; unknown id changes nothing", () => {
  const s = settingsWith("A", "B");
  const all = copyToAll(s, "id-B");
  assert.deepEqual(all.stocks[0].elements, s.template);
  assert.notEqual(all.stocks[0].elements, s.template);
  assert.deepEqual(copyToAll(s, "nope").stocks.map((x) => x.elements), [null, null]);
});

test("saveAsTemplate makes the stock's effective elements the template as a deep copy", () => {
  const s = settingsWith("A");
  const own = setOption(effectiveElements(s, s.stocks[0]), "price", "decimals", 4);
  const withOwn = setStockElements(s, "id-A", own);
  const saved = saveAsTemplate(withOwn, "id-A");
  assert.equal(saved.template.find((e) => e.type === "price").options.decimals, 4);
  assert.equal(withOwn.template.find((e) => e.type === "price").options.decimals, 2);
  saved.template[0].enabled = false;
  assert.equal(saved.stocks[0].elements[0].enabled, true);
  assert.deepEqual(saveAsTemplate(s, "nope").template, s.template);
});

test("every element option spec has a default that is one of its choices or inside its range", () => {
  for (const [type, def] of Object.entries(ELEMENTS)) {
    for (const spec of def.options ?? []) {
      assert.ok("default" in spec, `${type}.${spec.key} has no default`);
      if (spec.kind === "select") assert.ok(spec.choices.some((c) => c.value === spec.default), `${type}.${spec.key}`);
      if (spec.kind === "number") assert.ok(spec.default >= spec.min && spec.default <= spec.max, `${type}.${spec.key}`);
      if (spec.kind === "bool") assert.equal(typeof spec.default, "boolean");
    }
  }
});

// ---- display ------------------------------------------------------------------------

test("stepRows stays within 1..8", () => {
  assert.equal(stepRows(5, 1), 6);
  assert.equal(stepRows(8, 1), 8);
  assert.equal(stepRows(1, -1), 1);
});

test("stepSeconds walks the ladder and stays within 3..120, also from off-ladder values", () => {
  assert.equal(stepSeconds(10, 1), 15);
  assert.equal(stepSeconds(10, -1), 8);
  assert.equal(stepSeconds(12, 1), 15);
  assert.equal(stepSeconds(12, -1), 10);
  assert.equal(stepSeconds(3, -1), 3);
  assert.equal(stepSeconds(120, 1), 120);
  assert.equal(Math.min(...STEP_SECONDS), 3);
  assert.equal(Math.max(...STEP_SECONDS), 120);
});

test("updateDisplay validates and clamps, without mutating", () => {
  const s = settingsWith();
  const a = updateDisplay(s, { mode: "grid", rows_per_page: 99, page_seconds: 1 });
  assert.deepEqual(a.display, { mode: "grid", rows_per_page: 8, page_seconds: 3 });
  assert.equal(s.display.mode, "rows");
  assert.equal(updateDisplay(s, { mode: "weird" }).display.mode, "rows");
});

// ---- routing ------------------------------------------------------------------------

test("parseRoute maps hashes to screens", () => {
  assert.deepEqual(parseRoute(""), { name: "board" });
  assert.deepEqual(parseRoute("#/"), { name: "board" });
  assert.deepEqual(parseRoute("#/whatever"), { name: "board" });
  assert.deepEqual(parseRoute("#/settings"), { name: "settings", screen: "home" });
  for (const s of ["stocks", "rows", "display", "wifi", "system", "update"]) {
    assert.deepEqual(parseRoute(`#/settings/${s}`), { name: "settings", screen: s });
  }
  assert.deepEqual(parseRoute("#/settings/stock/abc-1"), { name: "settings", screen: "stock", id: "abc-1" });
  assert.deepEqual(parseRoute(stockHash("a/b c")), { name: "settings", screen: "stock", id: "a/b c" });
  assert.deepEqual(parseRoute("#/settings/nonsense"), { name: "settings", screen: "home" });
  assert.deepEqual(parseRoute("#/settings/stock/"), { name: "settings", screen: "stocks" });
});

// ---- drag ---------------------------------------------------------------------------

test("dropIndex picks the slot whose midpoint is nearest", () => {
  const mids = [40, 110, 180, 250];
  assert.equal(dropIndex(mids, 20), 0);
  assert.equal(dropIndex(mids, 150), 2);
  assert.equal(dropIndex(mids, 900), 3);
  assert.equal(dropIndex(mids, 110), 1);
});

// ---- editor (working copy + save) ---------------------------------------------------

function fakeEditor(putImpl) {
  const state = { settings: settingsWith("A") };
  const toasts = [];
  const puts = [];
  const editor = createEditor(state, {
    put: async (s) => {
      puts.push(s);
      return putImpl(s);
    },
    toast: (m) => toasts.push(m),
  });
  return { state, toasts, puts, editor };
}

test("editor works on a deep copy and reports dirty only after a change", () => {
  const { state, editor } = fakeEditor((s) => s);
  assert.equal(editor.isDirty(), false);
  assert.notEqual(editor.settings, state.settings);
  editor.set(moveStock(addStock(editor.settings, { symbol: "B", name: "B" }).settings, 0, 1));
  assert.equal(editor.isDirty(), true);
  assert.equal(state.settings.stocks.length, 1); // nothing leaks before Spara
});

test("editor.save PUTs the whole settings, toasts Sparat and updates state.settings", async () => {
  const { state, toasts, puts, editor } = fakeEditor((s) => ({ ...s, saved: true }));
  editor.set(addStock(editor.settings, { symbol: "B", name: "B" }).settings);
  assert.equal(await editor.save(), true);
  assert.equal(puts.length, 1);
  assert.equal(puts[0].stocks.length, 2);
  assert.deepEqual(toasts, ["Sparat"]);
  assert.equal(state.settings.stocks.length, 2);
  assert.equal(editor.isDirty(), false);
});

test("editor.save maps 422 to a Swedish error and stays dirty", async () => {
  const { state, toasts, editor } = fakeEditor(() => {
    throw new ApiError(422, { detail: [{ msg: "bad" }] });
  });
  editor.set(addStock(editor.settings, { symbol: "B", name: "B" }).settings);
  assert.equal(await editor.save(), false);
  assert.deepEqual(toasts, ["Ogiltiga inställningar"]);
  assert.equal(editor.isDirty(), true);
  assert.equal(state.settings.stocks.length, 1);
});

test("editor.save reports other failures as Kunde inte spara", async () => {
  const { toasts, editor } = fakeEditor(() => {
    throw new TypeError("network");
  });
  editor.set(addStock(editor.settings, { symbol: "B", name: "B" }).settings);
  assert.equal(await editor.save(), false);
  assert.deepEqual(toasts, ["Kunde inte spara"]);
});

test("editor.save ignores a second tap while one is in flight", async () => {
  let release;
  const { puts, editor } = fakeEditor(() => new Promise((r) => (release = r)));
  editor.set(addStock(editor.settings, { symbol: "B", name: "B" }).settings);
  const first = editor.save();
  assert.equal(await editor.save(), false);
  release(editor.settings);
  assert.equal(await first, true);
  assert.equal(puts.length, 1);
});

// ---- backend-owned limit state (armed) ----------------------------------------------

const withLimit = (armed) => {
  const s = settingsWith("A");
  s.stocks[0].limits = [{ id: "L1", direction: "above", level: 10, repeat: false, margin_pct: 0.5, armed }];
  return s;
};
const armedOf = (s) => s.stocks[0].limits.map((l) => l.armed);

test("mergeArmed takes armed from live for known limit ids, keeps new limits armed, never mutates", () => {
  const work = withLimit(true);
  work.stocks[0].limits.push({ id: "NEW", direction: "below", level: 1, repeat: false, margin_pct: 0.5, armed: true });
  const live = withLimit(false);
  const out = mergeArmed(work, live);
  assert.deepEqual(armedOf(out), [false, true]);
  assert.deepEqual(armedOf(work), [true, true]);
});

test("save keeps armed=false set by the backend after the screen opened", async () => {
  const { state, puts, editor } = fakeEditor((s) => s);
  state.settings = withLimit(true);
  const e = createEditor(state, { put: async (s) => (puts.push(s), s), toast: () => {} });
  state.settings = withLimit(false); // a limit fired while the screen was open
  e.set(addStock(e.settings, { symbol: "B", name: "B" }).settings);
  await e.save();
  assert.deepEqual(armedOf(puts[0]), [false]);
  assert.equal(editor.isDirty(), false);
});

test("rebase on a clean working copy adopts the new live settings", () => {
  const state = { settings: withLimit(true) };
  const e = createEditor(state, { put: async (s) => s, toast: () => {} });
  state.settings = { ...withLimit(false), display: { mode: "grid", rows_per_page: 3, page_seconds: 20 } };
  assert.equal(e.rebase(), true);
  assert.deepEqual(armedOf(e.settings), [false]);
  assert.equal(e.settings.display.mode, "grid");
  assert.equal(e.isDirty(), false);
  assert.equal(e.rebase(), false); // nothing new
});

test("rebase on a dirty working copy keeps the edits but takes the new armed", () => {
  const state = { settings: withLimit(true) };
  const e = createEditor(state, { put: async (s) => s, toast: () => {} });
  e.set(addStock(e.settings, { symbol: "B", name: "B" }).settings);
  state.settings = withLimit(false);
  e.rebase();
  assert.equal(e.settings.stocks.length, 2);
  assert.deepEqual(armedOf(e.settings), [false]);
  assert.equal(e.isDirty(), true);
  // and a clean-but-armed-changed copy stays clean after reverting the edit
  e.set(removeStock(e.settings, e.settings.stocks[1].id));
  assert.equal(e.isDirty(), false);
});
