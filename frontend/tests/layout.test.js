import { test } from "node:test";
import assert from "node:assert/strict";
import { gridDims, pages, rowHeight } from "../js/layout.js";

test("gridDims", () => {
  assert.deepEqual(gridDims(1), { cols: 1, rows: 1 });
  assert.deepEqual(gridDims(2), { cols: 2, rows: 1 });
  assert.deepEqual(gridDims(4), { cols: 2, rows: 2 });
  assert.deepEqual(gridDims(5), { cols: 3, rows: 2 });
  assert.deepEqual(gridDims(9), { cols: 3, rows: 3 });
  assert.deepEqual(gridDims(12), { cols: 4, rows: 3 });
  assert.deepEqual(gridDims(16), { cols: 4, rows: 4 });
});

test("pages", () => {
  assert.equal(pages(Array(12).fill(0), 5).length, 3);
  assert.deepEqual(pages([1, 2, 3], 2), [[1, 2], [3]]);
  assert.deepEqual(pages([], 5), []);
});

test("rowHeight", () => {
  assert.equal(rowHeight(5), 148);
  assert.equal(rowHeight(8), 93);
  assert.equal(rowHeight(1), 744);
});
