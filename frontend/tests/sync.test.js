import { test } from "node:test";
import assert from "node:assert/strict";
import { helloAction } from "../js/sync.js";

test("helloAction", () => {
  const v = (seenHello, loadedVersion = "1.0.0") => ({ seenHello, loadedVersion });
  assert.equal(helloAction(v(false), { version: "1.0.0" }), "first");
  assert.equal(helloAction(v(true), { version: "1.0.0" }), "resync");
  assert.equal(helloAction(v(false), { version: "1.1.0" }), "reload");
  assert.equal(helloAction(v(true), { version: "1.1.0" }), "reload");
});
