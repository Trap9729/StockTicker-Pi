import { test } from "node:test";
import assert from "node:assert/strict";
import { swipeDirection } from "../js/gestures.js";

test("swipeDirection", () => {
  assert.equal(swipeDirection(-200, 10, 200), "left");
  assert.equal(swipeDirection(200, -20, 200), "right");
  assert.equal(swipeDirection(-30, 0, 100), null); // too short: a tap
  assert.equal(swipeDirection(-200, 200, 200), null); // mostly vertical
  assert.equal(swipeDirection(-200, 0, 2000), null); // too slow
});
