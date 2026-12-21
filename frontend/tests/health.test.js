import { test } from "node:test";
import assert from "node:assert/strict";
import { ApiError, reportUiHealthy } from "../js/api.js";

const run = async (outcomes) => {
  const sleeps = [];
  let calls = 0;
  const post = async () => {
    const o = outcomes[calls++];
    if (o instanceof Error) throw o;
    return null;
  };
  await reportUiHealthy("1.0.0", { post, sleep: async (ms) => sleeps.push(ms) });
  return { calls, sleeps };
};

test("health report: success on first try", async () => {
  assert.deepEqual(await run([null]), { calls: 1, sleeps: [] });
});

test("health report: retries network errors and 5xx with 1,2,4,8 s backoff", async () => {
  const r = await run([new TypeError("net"), new ApiError(503, null), new ApiError(500, null), null]);
  assert.deepEqual(r, { calls: 4, sleeps: [1000, 2000, 4000] });
});

test("health report: gives up after the last delay", async () => {
  const fail = new TypeError("net");
  assert.deepEqual(await run([fail, fail, fail, fail, fail, fail]), { calls: 5, sleeps: [1000, 2000, 4000, 8000] });
});

test("health report: 404/405 and other 4xx stop at once", async () => {
  assert.equal((await run([new ApiError(404, null)])).calls, 1);
  assert.equal((await run([new ApiError(405, null)])).calls, 1);
  assert.equal((await run([new ApiError(422, null)])).calls, 1);
});
