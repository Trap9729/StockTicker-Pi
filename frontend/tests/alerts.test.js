import { test } from "node:test";
import assert from "node:assert/strict";
import { bannerText, mergeAlerts, summaryText } from "../js/alerts.js";

const NBSP = "\u00a0";

test("bannerText above/below with Swedish decimals", () => {
  assert.equal(bannerText({ name: "TEL2 B", direction: "above", level: 140 }), "TEL2 B över 140,00");
  assert.equal(bannerText({ name: "Evolution", direction: "below", level: 1234.5 }), `Evolution under 1${NBSP}234,50`);
});

test("bannerText falls back to the symbol when the name is empty", () => {
  assert.equal(bannerText({ name: "", symbol: "VOLV-B.ST", direction: "below", level: 250 }), "VOLV-B.ST under 250,00");
});

test("summaryText singular and plural", () => {
  assert.equal(summaryText(1), "1 larm under natten");
  assert.equal(summaryText(2), "2 larm under natten");
});

test("mergeAlerts dedupes by id and keeps the newest version", () => {
  const a = { id: "a", level: 1 };
  const b = { id: "b", level: 2 };
  const a2 = { id: "a", level: 3 };
  assert.deepEqual(mergeAlerts([a], [b, a2]), [b, a2]);
  assert.equal(mergeAlerts([a, b], [a]).length, 2);
  assert.deepEqual(mergeAlerts(undefined, [a]), [a]);
});
