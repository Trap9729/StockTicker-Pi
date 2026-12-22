import { test } from "node:test";
import assert from "node:assert/strict";
import { LAYERS } from "../js/keyboard-logic.js";
import { PORTAL_KEY, createPortalBar } from "../js/portal-bar.js";
import { createWifiStore } from "../js/wifi-state.js";
import {
  canConnect, connectBody, connectivityText, countryList, errorCode, priorityChanges, savedLabel, savedProfile, signalBars, statusStrip,
  wifiErrorText, wifiIconState,
} from "../js/views/settings/wifi.js";

test("wifiErrorText: every backend code has its Swedish text", () => {
  assert.equal(wifiErrorText("wrong_password"), "Fel lösenord");
  assert.equal(wifiErrorText("not_found"), "Nätverket hittades inte");
  assert.equal(wifiErrorText("timeout"), "Det tog för lång tid – försök igen");
  assert.equal(wifiErrorText("no_permission"), "Saknar behörighet (kontakta installationen)");
  assert.equal(wifiErrorText("failed"), "Det gick inte att ansluta");
  assert.equal(wifiErrorText("busy"), "En annan wifi-åtgärd pågår – vänta");
  assert.equal(wifiErrorText("invalid"), "Ogiltiga uppgifter");
});

test("wifiErrorText: unknown or missing codes read as failed", () => {
  for (const code of ["bad_host", "toString", "", undefined, null]) {
    assert.equal(wifiErrorText(code), "Det gick inte att ansluta");
  }
});

test("errorCode takes the code from an API error body, else failed", () => {
  assert.equal(errorCode({ body: { code: "busy" } }), "busy");
  assert.equal(errorCode(new TypeError("fetch failed")), "failed");
  assert.equal(errorCode({ body: "Internal Server Error" }), "failed");
});

test("signalBars edges", () => {
  const cases = [[0, 0], [19, 0], [20, 1], [39, 1], [40, 2], [59, 2], [60, 3], [79, 3], [80, 4], [100, 4]];
  for (const [signal, bars] of cases) assert.equal(signalBars(signal), bars, `signal ${signal}`);
});

test("connectivityText puts connectivity in words", () => {
  assert.equal(connectivityText("full"), "Ansluten");
  assert.equal(connectivityText("portal"), "Inloggning krävs");
  assert.equal(connectivityText("limited"), "Ingen internetanslutning");
  assert.equal(connectivityText("none"), "Ingen internetanslutning");
  assert.equal(connectivityText("unknown"), "Okänd status");
});

test("wifiIconState: bars when full, ! when portal or limited, crossed when none", () => {
  assert.deepEqual(wifiIconState({ connectivity: "full", signal: 45 }), { kind: "bars", bars: 2 });
  assert.deepEqual(wifiIconState({ connectivity: "portal", signal: 90 }), { kind: "alert", bars: 4 });
  assert.deepEqual(wifiIconState({ connectivity: "limited", signal: 20 }), { kind: "alert", bars: 1 });
  assert.deepEqual(wifiIconState({ connectivity: "none", signal: null }), { kind: "off", bars: 0 });
  // Wired network, or not asked yet: a plain full icon rather than a false alarm.
  assert.deepEqual(wifiIconState({ connectivity: "full", signal: null }), { kind: "bars", bars: 4 });
  assert.deepEqual(wifiIconState(undefined), { kind: "bars", bars: 4 });
});

const saved = (...names) => names.map((name) => ({ uuid: name, name, priority: 0, active: false }));

test("priorityChanges: moving up renumbers so that the list order is the priority order", () => {
  assert.deepEqual(priorityChanges(saved("a", "b", "c"), 2, 1), [
    { uuid: "a", priority: 2 },
    { uuid: "c", priority: 1 },
  ]);
});

test("priorityChanges: only networks whose number changes are sent", () => {
  const list = [
    { uuid: "a", priority: 2 },
    { uuid: "b", priority: 1 },
    { uuid: "c", priority: 0 },
  ];
  assert.deepEqual(priorityChanges(list, 0, 1), [
    { uuid: "b", priority: 2 },
    { uuid: "a", priority: 1 },
  ]);
});

test("priorityChanges: a move off the list changes nothing", () => {
  assert.deepEqual(priorityChanges(saved("a", "b"), 0, -1), []);
  assert.deepEqual(priorityChanges(saved("a", "b"), 1, 2), []);
});

const form = (patch) => ({
  ssid: "Hemma", hidden: false, security: "WPA2", password: "hemligt1", enterprise: false, identity: "", eap: "peap", ...patch,
});

test("connectBody: a personal network sends ssid and password, untrimmed", () => {
  assert.deepEqual(connectBody(form({ ssid: " Kafé: Gäst ", password: " p\\å ss " })), {
    ssid: " Kafé: Gäst ",
    password: " p\\å ss ",
  });
});

test("connectBody: an open network sends no password, whatever was typed before", () => {
  assert.deepEqual(connectBody(form({ security: "", password: "" })), { ssid: "Hemma" });
});

test("connectBody: hidden and enterprise", () => {
  assert.deepEqual(connectBody(form({ hidden: true, security: null, password: "" })), { ssid: "Hemma", hidden: true });
  assert.deepEqual(connectBody(form({ enterprise: true, identity: "anna@uni.se", eap: "ttls" })), {
    ssid: "Hemma",
    enterprise: { identity: "anna@uni.se", password: "hemligt1", eap: "ttls" },
  });
});

test("canConnect asks for what the network needs", () => {
  assert.equal(canConnect(form({})), true);
  assert.equal(canConnect(form({ password: "" })), false);
  assert.equal(canConnect(form({ security: "", password: "" })), true);
  assert.equal(canConnect(form({ hidden: true, security: null, password: "" })), true); // may be open
  assert.equal(canConnect(form({ hidden: true, security: null, ssid: "" })), false);
  assert.equal(canConnect(form({ enterprise: true })), false);
  assert.equal(canConnect(form({ enterprise: true, identity: "anna" })), true);
  assert.equal(canConnect(form({ enterprise: true, identity: "anna", password: "" })), false);
});

test("countryList starts with the short list and keeps an unlisted current country", () => {
  assert.deepEqual(countryList("SE").slice(0, 7), ["SE", "NO", "DK", "FI", "DE", "GB", "US"]);
  assert.equal(countryList("JP").at(-1), "JP");
  assert.equal(countryList("NO").filter((c) => c === "NO").length, 1);
});

test("the on-screen keyboard can type every printable ASCII character a password may hold", () => {
  const keys = new Set(Object.values(LAYERS).flat(2));
  for (let code = 33; code < 127; code++) {
    const ch = String.fromCharCode(code).toLowerCase(); // shift gives the capitals
    assert.ok(keys.has(ch), `missing ${ch}`);
  }
});

const status = (ssid, connectivity = "full") => ({ ssid, signal: 50, ip: "10.0.0.2", connectivity });

test("wifi store: refresh applies the status and returns the saved list", async () => {
  const state = {};
  const seen = [];
  const store = createWifiStore({
    state: () => state,
    get: async () => ({ status: status("Hemma"), saved: saved("Hemma") }),
    onChange: (s) => seen.push(s.ssid),
  });
  assert.deepEqual(await store.refresh(), saved("Hemma"));
  assert.equal(state.wifi.ssid, "Hemma");
  assert.deepEqual(seen, ["Hemma"]);
});

test("wifi store: an answer older than an event that arrived meanwhile does not overwrite it", async () => {
  const state = {};
  let answer;
  const store = createWifiStore({ state: () => state, get: () => new Promise((r) => (answer = r)), onChange: () => {} });
  const pending = store.refresh();
  store.set(status("Nytt"));
  answer({ status: status("Gammalt"), saved: [] });
  assert.deepEqual(await pending, []);
  assert.equal(state.wifi.ssid, "Nytt");
});

function fakeDoc() {
  const node = (tag) => ({
    tag, children: [], listeners: {}, disabled: false, textContent: "", className: "", removed: false,
    append(...kids) { this.children.push(...kids); },
    remove() { this.removed = true; },
    addEventListener(type, fn) { this.listeners[type] = fn; },
    setAttribute() {},
  });
  const body = node("body");
  return { body, createElement: node };
}

const fakeStorage = () => {
  const m = new Map();
  return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, v), removeItem: (k) => m.delete(k) };
};

const bars = (doc) => doc.body.children.filter((n) => !n.removed);
const doneButton = (doc) => bars(doc)[0].children.find((n) => n.tag === "button");

test("portal bar: shown after open, gone after Klar", async () => {
  const calls = [];
  const doc = fakeDoc();
  const storage = fakeStorage();
  let closed = 0;
  const bar = createPortalBar({
    api: async (m, p) => void calls.push(`${m} ${p}`), onClosed: () => closed++, onError: () => {}, doc, storage,
  });
  assert.equal(bars(doc).length, 0);
  await bar.open();
  assert.equal(bars(doc).length, 1);
  assert.equal(doneButton(doc).textContent, "Klar");
  await doneButton(doc).listeners.click();
  assert.equal(bars(doc).length, 0);
  assert.equal(closed, 1);
  assert.equal(storage.getItem(PORTAL_KEY), null);
  assert.deepEqual(calls, ["POST /api/wifi/portal/open", "POST /api/wifi/portal/close"]);
});

test("portal bar: a failed open shows no bar and rejects", async () => {
  const doc = fakeDoc();
  const bar = createPortalBar({
    api: async () => { throw new Error("500"); }, onClosed: () => {}, onError: () => {}, doc, storage: fakeStorage(),
  });
  await assert.rejects(bar.open());
  assert.equal(bars(doc).length, 0);
});

test("portal bar: a failed close keeps the bar so that Klar can be tapped again", async () => {
  const doc = fakeDoc();
  let fail = false;
  const bar = createPortalBar({
    api: async () => { if (fail) throw new Error("x"); }, onClosed: () => {}, doc, storage: fakeStorage(),
  });
  await bar.open();
  fail = true;
  await doneButton(doc).listeners.click();
  assert.equal(bars(doc).length, 1);
  assert.equal(doneButton(doc).disabled, false);
  // In the bar itself: a toast would be hidden under the login window.
  const label = bars(doc)[0].children.find((n) => n.tag === "span");
  assert.equal(label.textContent, "Kunde inte stänga inloggningssidan");
  fail = false;
  await doneButton(doc).listeners.click();
  assert.equal(bars(doc).length, 0);
});

test("portal bar: comes back after a page reload while the window is open", () => {
  const doc = fakeDoc();
  const storage = fakeStorage();
  storage.setItem(PORTAL_KEY, "1");
  createPortalBar({ api: async () => {}, onClosed: () => {}, onError: () => {}, doc, storage });
  assert.equal(bars(doc).length, 1);
});

const profile = (name, priority = 0, extra = {}) => ({ uuid: `${name}-${priority}`, name, priority, active: false, ...extra });

test("savedProfile: the saved network with the same name", () => {
  const list = [profile("Hemma"), profile("Kafé: Gäst")];
  assert.equal(savedProfile(list, "Kafé: Gäst"), list[1]);
});

test("savedProfile: no match, names compare exactly", () => {
  const list = [profile("Hemma")];
  assert.equal(savedProfile(list, "hemma"), null);
  assert.equal(savedProfile(list, "Hemma "), null);
  assert.equal(savedProfile([], "Hemma"), null);
  assert.equal(savedProfile(null, "Hemma"), null); // not loaded yet
});

test("savedProfile: of several with the name, the highest priority", () => {
  const list = [profile("Jobb", -1), profile("Jobb", 5), profile("Jobb", 2), profile("Hemma", 9)];
  assert.equal(savedProfile(list, "Jobb"), list[1]);
});

test("savedProfile: a hidden or empty SSID matches nothing", () => {
  const list = [profile("")];
  assert.equal(savedProfile(list, ""), null);
  assert.equal(savedProfile(list, undefined), null);
});

test("savedProfile: matched by SSID, the profile name only when the SSID is unknown", () => {
  const pi = profile("preconfigured", 0, { ssid: "Hemma" });
  const copy = profile("Jobb 1", 0, { ssid: "Jobb" });
  const unknown = profile("Gammalt", 0, { ssid: null });
  const list = [pi, copy, unknown];
  assert.equal(savedProfile(list, "Hemma"), pi);
  assert.equal(savedProfile(list, "Jobb"), copy);
  assert.equal(savedProfile(list, "Gammalt"), unknown);
  assert.equal(savedProfile(list, "preconfigured"), null);
});

test("savedLabel shows the SSID, else the profile name", () => {
  assert.equal(savedLabel({ name: "preconfigured", ssid: "Hemma" }), "Hemma");
  assert.equal(savedLabel({ name: "Gammalt", ssid: null }), "Gammalt");
});

test("statusStrip: progress while busy, else the error, else nothing", () => {
  assert.deepEqual(statusStrip("Ansluter…", ""), { kind: "busy", text: "Ansluter…" });
  assert.deepEqual(statusStrip("Ansluter…", "Fel lösenord"), { kind: "busy", text: "Ansluter…" });
  assert.deepEqual(statusStrip(null, "Fel lösenord"), { kind: "error", text: "Fel lösenord" });
  assert.equal(statusStrip(null, ""), null);
});

const quietBar = (doc, storage = fakeStorage()) =>
  createPortalBar({ api: async () => {}, onClosed: () => {}, doc, storage });

test("portal bar: shown when the backend says the window is open, without the storage flag", () => {
  const doc = fakeDoc();
  const bar = quietBar(doc);
  bar.watch()(false);
  assert.equal(bars(doc).length, 0);
  bar.watch()(true);
  bar.watch()(true);
  assert.equal(bars(doc).length, 1);
});

test("portal bar: an answer from before Klar does not bring the bar back", async () => {
  const doc = fakeDoc();
  const bar = quietBar(doc);
  await bar.open();
  const late = bar.watch();
  await doneButton(doc).listeners.click();
  late(true);
  assert.equal(bars(doc).length, 0);
});

test("wifi store: passes portal_open on, and watches from before the request", async () => {
  const log = [];
  const store = createWifiStore({
    state: () => ({}),
    get: async () => { log.push("get"); return { status: status("Hemma"), saved: [], portal_open: true }; },
    onChange: () => {},
    watchPortal: () => { log.push("watch"); return (open) => log.push(`open=${open}`); },
  });
  await store.refresh();
  assert.deepEqual(log, ["watch", "get", "open=true"]);
});
