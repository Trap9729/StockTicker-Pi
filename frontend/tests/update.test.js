import { test } from "node:test";
import assert from "node:assert/strict";
import { calibrateStep } from "../js/views/calibrate.js";
import { aboutRows } from "../js/views/settings/system.js";
import { isBusy, updateText } from "../js/views/settings/update.js";

test("updateText: every state, Swedish texts with X/message substituted", () => {
  assert.equal(updateText({ state: "idle" }), "");
  assert.equal(updateText({ state: "requested", version: "1.3.0" }), "Startar uppdateringen…");
  assert.equal(updateText({ state: "downloading" }), "Laddar ner…");
  assert.equal(updateText({ state: "verifying" }), "Kontrollerar signatur…");
  assert.equal(updateText({ state: "installing" }), "Installerar…");
  assert.equal(updateText({ state: "switching" }), "Startar om…");
  assert.equal(updateText({ state: "waiting_health" }), "Startar ny version…");
  assert.equal(updateText({ state: "done", version: "1.3.0" }), "Klar – version 1.3.0");
  assert.equal(
    updateText({ state: "rolled_back", version: "1.2.0" }),
    "Den nya versionen startade inte. Gick tillbaka till 1.2.0.",
  );
  assert.equal(updateText({ state: "failed", message: "Fel signatur" }), "Uppdateringen misslyckades: Fel signatur");
});

test("updateText: fallback version, unknown state", () => {
  assert.equal(updateText({ state: "done" }, "1.4.0"), "Klar – version 1.4.0");
  assert.equal(updateText({ state: "something-new" }), "");
  assert.equal(updateText(null), "");
});

test("isBusy only for non-terminal states", () => {
  for (const s of ["requested", "downloading", "verifying", "installing", "switching", "waiting_health"]) assert.equal(isBusy({ state: s }), true);
  for (const s of ["idle", "done", "failed", "rolled_back"]) assert.equal(isBusy({ state: s }), false);
});

test("calibrateStep follows corner, done and error; ignores other events", () => {
  let v = { corner: null, done: false, error: null };
  v = calibrateStep(v, { type: "calibrate", corner: 2 });
  assert.equal(v.corner, 2);
  assert.equal(calibrateStep(v, { type: "quotes" }), v);
  assert.equal(calibrateStep(v, { type: "calibrate", corner: 9 }), v);
  assert.equal(calibrateStep(v, { type: "calibrate", done: true }).done, true);
  assert.equal(calibrateStep(v, { type: "calibrate", error: "Kalibreringen avbröts" }).error, "Kalibreringen avbröts");
});

test("aboutRows lists symbol errors", () => {
  const rows = aboutRows({
    version: "0.1.0",
    ip: null,
    data_free_mb: 100,
    data_total_mb: 500,
    source: { ok: false, error: "Ingen kontakt med Yahoo", symbol_errors: { "X.ST": "saknas" } },
  });
  assert.deepEqual(rows[1], ["IP-adress", "Inget nät"]);
  assert.deepEqual(rows[2], ["Lagring (/data)", "100 MB lediga av 500 MB"]);
  assert.deepEqual(rows[3], ["Kurskälla", "Ingen kontakt med Yahoo"]);
  assert.deepEqual(rows[4], ["X.ST", "saknas"]);
});
