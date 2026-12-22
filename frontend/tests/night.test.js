import { test } from "node:test";
import assert from "node:assert/strict";
import { RELEASE_MS, createNightOverlay } from "../js/night-overlay.js";
import {
  CLOSED_STEPS, OPEN_STEPS, filterZones, formatInterval, stepInterval, stepTime, timezoneList,
  updateNight, updateRefresh, updateTimezone,
} from "../js/views/settings/system.js";

// ---- settings helpers ---------------------------------------------------------------

const settings = () => ({
  timezone: "Europe/Stockholm",
  refresh: { open_s: 60, closed_s: 900 },
  night: {
    enabled: false,
    action: "off",
    weekday: { start: "23:00", end: "07:00" },
    weekend: { start: "23:00", end: "09:00" },
  },
});

test("timezoneList puts Europe/Stockholm first and keeps the current zone", () => {
  const list = timezoneList(["Africa/Abidjan", "Europe/Stockholm", "Europe/London"], "Etc/UTC");
  assert.deepEqual(list, ["Europe/Stockholm", "Etc/UTC", "Africa/Abidjan", "Europe/London"]);
  assert.deepEqual(timezoneList([], "Europe/Stockholm"), ["Europe/Stockholm"]);
});

test("filterZones matches any part, ignoring case, with spaces for underscores", () => {
  const zones = ["Europe/Stockholm", "America/New_York"];
  assert.deepEqual(filterZones(zones, "new york"), ["America/New_York"]);
  assert.deepEqual(filterZones(zones, "STOCK"), ["Europe/Stockholm"]);
  assert.deepEqual(filterZones(zones, "  "), zones);
});

test("stepTime wraps hours and walks minutes on the 5-minute grid without carrying", () => {
  assert.equal(stepTime("23:00", "h", 1), "00:00");
  assert.equal(stepTime("00:30", "h", -1), "23:30");
  assert.equal(stepTime("07:55", "m", 1), "07:00");
  assert.equal(stepTime("07:00", "m", -1), "07:55");
  assert.equal(stepTime("07:02", "m", 1), "07:05"); // a hand-edited value snaps to the grid
  assert.equal(stepTime("07:02", "m", -1), "07:00");
});

test("stepInterval walks the ladder and stays within it", () => {
  assert.equal(stepInterval(OPEN_STEPS, 60, 1), 90);
  assert.equal(stepInterval(OPEN_STEPS, 30, -1), 30);
  assert.equal(stepInterval(CLOSED_STEPS, 86400, 1), 86400);
  assert.equal(stepInterval(CLOSED_STEPS, 1000, -1), 900);
  assert.ok(OPEN_STEPS[0] === 30 && OPEN_STEPS.at(-1) === 3600); // the backend's limits
  assert.ok(CLOSED_STEPS[0] === 60 && CLOSED_STEPS.at(-1) === 86400);
});

test("formatInterval picks a readable unit", () => {
  assert.equal(formatInterval(45), "45 s");
  assert.equal(formatInterval(90), "90 s");
  assert.equal(formatInterval(900), "15 min");
  assert.equal(formatInterval(7200), "2 h");
});

test("updateNight patches without touching the input or the other window", () => {
  const before = settings();
  const frozen = JSON.stringify(before);
  const a = updateNight(before, { enabled: true, action: "dim" });
  assert.equal(a.night.enabled, true);
  assert.equal(a.night.action, "dim");
  const b = updateNight(before, { weekend: { end: "10:15" } });
  assert.deepEqual(b.night.weekend, { start: "23:00", end: "10:15" });
  assert.deepEqual(b.night.weekday, before.night.weekday);
  assert.equal(JSON.stringify(before), frozen);
});

test("updateRefresh and updateTimezone return new settings", () => {
  const before = settings();
  assert.deepEqual(updateRefresh(before, { open_s: 120 }).refresh, { open_s: 120, closed_s: 900 });
  assert.equal(updateTimezone(before, "Europe/London").timezone, "Europe/London");
  assert.deepEqual(before, settings());
});

// ---- overlay ------------------------------------------------------------------------

function fakeDom() {
  const body = [];
  const doc = {
    body: { append: (n) => body.push(n) },
    createElement: () => {
      const listeners = {};
      const node = {
        className: "",
        addEventListener: (type, fn) => (listeners[type] = fn),
        remove: () => body.splice(body.indexOf(node), 1),
        fire(type) {
          const ev = { prevented: false, stopped: false };
          ev.preventDefault = () => (ev.prevented = true);
          ev.stopPropagation = () => (ev.stopped = true);
          listeners[type]?.(ev);
          return ev;
        },
      };
      return node;
    },
  };
  const timers = new Map();
  let id = 0;
  return {
    body,
    doc,
    timers,
    setTimeoutFn: (fn, ms) => (timers.set(++id, { fn, ms }), id),
    clearTimeoutFn: (h) => timers.delete(h),
    runTimers() {
      for (const [k, { fn }] of [...timers]) {
        timers.delete(k);
        fn();
      }
    },
  };
}

const make = () => {
  const dom = fakeDom();
  let wakes = 0;
  const overlay = createNightOverlay({ ...dom, wake: () => wakes++ });
  return { dom, overlay, wakes: () => wakes };
};

test("day shows nothing", () => {
  const { dom, overlay } = make();
  overlay.set("day");
  assert.equal(dom.body.length, 0);
});

test("dim and off cover the page with one node", () => {
  const { dom, overlay } = make();
  overlay.set("dim");
  assert.equal(dom.body.length, 1);
  assert.equal(dom.body[0].className, "night-overlay night-dim");
  overlay.set("off");
  assert.equal(dom.body.length, 1);
  assert.equal(dom.body[0].className, "night-overlay night-off");
});

test("a tap wakes once and is swallowed", () => {
  const { dom, overlay, wakes } = make();
  overlay.set("dim");
  for (const type of ["pointerdown", "pointerup", "touchend", "click"]) {
    const ev = dom.body[0].fire(type);
    assert.ok(ev.prevented && ev.stopped, type);
  }
  assert.equal(wakes(), 1);
  assert.equal(dom.body.length, 1); // stays until the state says day
});

test("after day the overlay still catches taps for a moment, then goes", () => {
  const { dom, overlay, wakes } = make();
  overlay.set("off");
  overlay.set("day");
  overlay.set("day"); // a repeat must not restart the delay
  assert.equal(dom.body[0].className, "night-overlay night-leaving");
  assert.deepEqual([...dom.timers.values()].map((t) => t.ms), [RELEASE_MS]);
  dom.body[0].fire("pointerdown");
  assert.equal(wakes(), 1);
  dom.runTimers();
  assert.equal(dom.body.length, 0);
});

test("night again before the delay ran out keeps the overlay", () => {
  const { dom, overlay } = make();
  overlay.set("dim");
  overlay.set("day");
  overlay.set("dim");
  assert.equal(dom.timers.size, 0);
  assert.equal(dom.body[0].className, "night-overlay night-dim");
});
