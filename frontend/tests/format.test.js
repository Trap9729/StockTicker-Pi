import { test } from "node:test";
import assert from "node:assert/strict";
import { fmtAbs, fmtAgo, fmtPct, fmtPrice, fmtVolume } from "../js/format.js";

test("fmtPrice sv-SE", () => {
  assert.equal(fmtPrice(132.4), "132,40");
  assert.equal(fmtPrice(97412, 0), "97\u00a0412");
  assert.equal(fmtPrice(null), "–");
  assert.equal(fmtPrice(undefined), "–");
  assert.equal(fmtPrice(NaN), "–");
});

test("fmtPct sign", () => {
  assert.equal(fmtPct(1.807), "+1,8 %");
  assert.equal(fmtPct(-0.6), "\u22120,6 %");
  assert.equal(fmtPct(0), "0,0 %");
  assert.equal(fmtPct(-0.01), "0,0 %");
  assert.equal(fmtPct(null), "–");
});

test("fmtAbs", () => {
  assert.equal(fmtAbs(2.4, 2), "+2,40");
  assert.equal(fmtAbs(-0.8, 2), "\u22120,80");
  assert.equal(fmtAbs(undefined, 2), "–");
});

test("fmtVolume", () => {
  assert.equal(fmtVolume(1_234_567), "1,2 M");
  assert.equal(fmtVolume(850_000), "850 k");
  assert.equal(fmtVolume(1_500), "1,5 k");
  assert.equal(fmtVolume(950), "950");
  assert.equal(fmtVolume(null), "–");
});

test("fmtAgo", () => {
  assert.equal(fmtAgo(1000, 1000 + 10), "nyss");
  assert.equal(fmtAgo(1000, 1000 + 120), "2 min sedan");
  assert.equal(fmtAgo(0, 3 * 3600 + 5), "3 h sedan");
  assert.equal(fmtAgo(0, 2 * 86400), "2 d sedan");
});

test("fmtAgo guards bad clocks", () => {
  assert.equal(fmtAgo(5000, 1000), "");
  assert.equal(fmtAgo(0, 30 * 86400), "");
  assert.equal(fmtAgo(null, 1000), "");
});
