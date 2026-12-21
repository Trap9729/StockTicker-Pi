import { test } from "node:test";
import assert from "node:assert/strict";
import { ELEMENTS, changeParts, isStale, nameText, rangeText } from "../js/elements.js";

const ELEMENT_TYPES = [
  "name", "price", "change", "chart", "open", "prev_close", "day_range",
  "volume", "range_52w", "currency", "market_state", "updated", "extended",
];

test("isStale", () => {
  assert.ok(isStale({ fetched_at: 0 }, 60, 181));
  assert.ok(!isStale({ fetched_at: 0 }, 60, 179));
});

test("isStale is false without a quote or before the poller knows its interval", () => {
  assert.ok(!isStale(undefined, 60, 1e9));
  assert.ok(!isStale({ fetched_at: 0 }, 0, 1e9));
  assert.ok(!isStale({ fetched_at: 100 }, 60, 50)); // clock behind: never stale
});

test("every backend element type is registered with a Swedish label and a renderer", () => {
  assert.deepEqual(Object.keys(ELEMENTS).sort(), [...ELEMENT_TYPES].sort());
  for (const type of ELEMENT_TYPES) {
    assert.equal(typeof ELEMENTS[type].label, "string");
    assert.ok(ELEMENTS[type].label.length > 0);
    assert.equal(typeof ELEMENTS[type].render, "function");
  }
});

test("nameText follows the show option", () => {
  const stock = { symbol: "TEL2-B.ST", name: "Tele2 AB ser. B" };
  assert.equal(nameText(stock, undefined, { show: "ticker" }), "TEL2-B.ST");
  assert.equal(nameText(stock, undefined, { show: "name" }), "Tele2 AB ser. B");
  assert.equal(nameText(stock, undefined, { show: "both" }), "Tele2 AB ser. B  TEL2-B.ST");
  assert.equal(nameText(stock, { name: "Tele2 AB" }, {}), "Tele2 AB");
  assert.equal(nameText({ symbol: "X", name: "" }, undefined, { show: "name" }), "X");
});

test("changeParts: direction, text and missing values", () => {
  const q = { change_pct: 1.807, change_abs: 2.4 };
  assert.deepEqual(changeParts(q, { show: "pct" }), { dir: "up", text: "▲ +1,8 %" });
  assert.deepEqual(changeParts(q, { show: "abs" }), { dir: "up", text: "▲ +2,40" });
  assert.deepEqual(changeParts(q, { show: "both" }), { dir: "up", text: "▲ +2,40  +1,8 %" });
  assert.deepEqual(changeParts({ change_pct: -0.6, change_abs: -0.8 }, { show: "pct" }), {
    dir: "down",
    text: "▼ \u22120,6 %",
  });
  assert.deepEqual(changeParts({ change_pct: null, change_abs: null }, {}), { dir: "flat", text: "–" });
  assert.deepEqual(changeParts(undefined, {}), { dir: "flat", text: "–" });
});

test("rangeText shows a dash for each missing end", () => {
  assert.equal(rangeText(96800, 98100, 0), "96\u00a0800 – 98\u00a0100");
  assert.equal(rangeText(null, null, 2), "–");
  assert.equal(rangeText(10, null, 2), "10,00 – –");
});
