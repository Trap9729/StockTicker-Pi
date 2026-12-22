// "Wifi": current connection, hotel login, network search, connect (also hidden and enterprise),
// saved networks and the radio country. Everything acts at once: there is no "Spara" here.
// ctx = { state, go, wifi: { refresh(), set(status), openPortal() } }.

import { api } from "../../api.js";
import { el as h } from "../../dom.js";
import { subscribeEvents } from "../../event-hub.js";
import { t } from "../../i18n.js";
import { showToast } from "../../toast.js";
import { lockIcon, wifiIcon } from "../../wifi-icons.js";
import { frame } from "./screen.js";
import { btn, chip, dialog, iconButton, segmented, switchEl } from "./ui.js";
import { moveItem } from "./util.js";

export const COUNTRIES = ["SE", "NO", "DK", "FI", "DE", "GB", "US", "NL", "FR", "ES", "IT", "PL", "AT", "CH"];
const ERROR_CODES = new Set(["wrong_password", "not_found", "timeout", "no_permission", "failed", "busy", "invalid"]);

// ---- pure helpers -------------------------------------------------------------------------

export const wifiErrorText = (code) => t(`wifi.error.${ERROR_CODES.has(code) ? code : "failed"}`);

// The backend answers {"code": ...}; anything else (no network, a crash) has none.
export const errorCode = (err) => err?.body?.code ?? "failed";

export const signalBars = (signal) => Math.max(0, Math.min(4, Math.floor(signal / 20)));

export function connectivityText(connectivity) {
  switch (connectivity) {
    case "full":
      return t("wifi.connected");
    case "portal":
      return t("wifi.loginRequired");
    case "limited":
    case "none":
      return t("wifi.noInternet");
    default:
      return t("wifi.unknownStatus");
  }
}

// What the status bar shows: { kind: "bars" | "alert" | "off", bars: 0..4 }.
export function wifiIconState(status) {
  const signal = status?.signal;
  const bars = Number.isFinite(signal) ? signalBars(signal) : 4;
  switch (status?.connectivity) {
    case "portal":
    case "limited":
      return { kind: "alert", bars };
    case "none":
      return { kind: "off", bars: 0 };
    default:
      return { kind: "bars", bars };
  }
}

// NetworkManager prefers the highest priority. Moving one network renumbers the list so that its
// order is the priority order; returns [{ uuid, priority }] for the numbers that changed.
export function priorityChanges(saved, from, to) {
  if (to < 0 || to >= saved.length || from === to) return [];
  return moveItem(saved, from, to)
    .map((s, i) => ({ uuid: s.uuid, priority: saved.length - 1 - i, old: s.priority }))
    .filter((s) => s.priority !== s.old)
    .map(({ uuid, priority }) => ({ uuid, priority }));
}

// form = { ssid, hidden, security, password, enterprise, identity, eap }. `security` is nmcli's
// text: "" = open network, null = hidden network (unknown, the password is optional).
export function connectBody(form) {
  const body = { ssid: form.ssid };
  if (form.enterprise) body.enterprise = { identity: form.identity, password: form.password, eap: form.eap };
  else if (form.security !== "" && form.password) body.password = form.password;
  if (form.hidden) body.hidden = true;
  return body;
}

export function canConnect(form) {
  if (!form.ssid) return false;
  if (form.enterprise) return Boolean(form.identity && form.password);
  return form.security === "" || form.security === null || Boolean(form.password);
}

export const savedLabel = (entry) => entry.ssid ?? entry.name;

// The saved network that a search result can be connected with, or null. Matched on the SSID (the
// profile name only when that is unknown); of several, the one NetworkManager would prefer.
export function savedProfile(saved, ssid) {
  if (!ssid) return null;
  const matches = (saved ?? []).filter((s) => savedLabel(s) === ssid);
  return matches.reduce((best, s) => (best && best.priority >= s.priority ? best : s), null);
}

export const countryList = (current) => (COUNTRIES.includes(current) ? [...COUNTRIES] : [...COUNTRIES, current]);

// The strip under the header: what is going on, else what went wrong.
export function statusStrip(busy, error) {
  if (busy) return { kind: "busy", text: busy };
  return error ? { kind: "error", text: error } : null;
}

// ---- view ---------------------------------------------------------------------------------

export function renderWifi(ctx) {
  const wrap = h("div", "settings-host");
  let alive = true;
  let busy = null; // text of the running action; while set, nothing else can be started
  let error = "";
  let saved = null; // null until GET /api/wifi has answered
  let networks = null; // null until a search has been made
  let closeDialog = null;
  let view = null; // the open page: { draw() } for the list, { sync() } for the connect form

  const redraw = () => view?.draw?.();

  // Outside the scrolling body, so that it is seen wherever the user has scrolled to.
  function addStrip(f) {
    const node = h("p", "wifi-strip");
    node.setAttribute("role", "status");
    f.root.insertBefore(node, f.body);
    return () => {
      const strip = statusStrip(busy, error);
      node.hidden = !strip;
      node.className = `wifi-strip ${strip?.kind ?? ""}`;
      node.textContent = strip?.text ?? "";
    };
  }

  async function load() {
    try {
      saved = await ctx.wifi.refresh();
    } catch {
      error = t("wifi.loadFailed");
    }
    if (alive) redraw();
  }

  // One action at a time. Resolves to true when it succeeded; the failure text stays in `error`.
  async function act(label, fn) {
    if (busy) return false;
    busy = label;
    error = "";
    sync();
    let ok = true;
    try {
      await fn();
    } catch (err) {
      ok = false;
      error = wifiErrorText(errorCode(err));
      if (!alive) showToast(error); // the user left while it was still connecting
    }
    busy = null;
    if (alive) sync();
    return ok;
  }

  function sync() {
    if (view?.sync) view.sync();
    else redraw();
  }

  // ---- list page --------------------------------------------------------------------------

  function showList() {
    const f = frame(ctx, { title: t("settings.tile.wifi"), back: t("settings.back"), backHash: "#/settings", editable: false });

    const button = (label, className, onTap) => {
      const b = btn(label, className, onTap);
      b.disabled = Boolean(busy);
      return b;
    };
    const paintStrip = addStrip(f);
    const card = (title, ...nodes) => {
      const c = h("section", "card");
      c.append(h("h2", "", title), ...nodes);
      return c;
    };

    function currentCard() {
      const s = ctx.state.wifi;
      if (!s) return card(t("wifi.current"), h("p", "hint", t("wifi.loading")));
      const line = h("div", "line");
      line.append(wifiIcon(wifiIconState(s), "icon wifi-big"), h("span", "grow stock-name", s.ssid ?? t("wifi.notOnWifi")));
      line.append(h("span", s.connectivity === "full" ? "tagline ok" : "tagline warn", connectivityText(s.connectivity)));
      const details = [];
      if (s.signal !== null && s.signal !== undefined) details.push(t("wifi.signal", { n: s.signal }));
      if (s.ip) details.push(t("wifi.ip", { ip: s.ip }));
      return card(t("wifi.current"), line, h("p", "hint", details.join(" · ")));
    }

    function portalBanner() {
      const box = h("section", "card line portal-banner");
      box.append(
        h("span", "grow", t("wifi.portalNeeded")),
        button(t("wifi.portalLogin"), "primary", async () => {
          document.activeElement?.blur?.();
          await act(t("wifi.portalOpening"), ctx.wifi.openPortal);
        }),
      );
      return box;
    }

    function networkRow(n) {
      const row = h("button", "srow rowlink");
      row.type = "button";
      row.disabled = Boolean(busy);
      row.append(wifiIcon({ kind: "bars", bars: signalBars(n.signal) }, "icon wifi-row"), h("span", "grow stock-name", n.ssid));
      if (n.ssid === ctx.state.wifi?.ssid) row.append(h("span", "tagline ok", t("wifi.connected")));
      if (n.security) row.append(lockIcon(t("wifi.locked")));
      const askPassword = () =>
        showForm({ ssid: n.ssid, security: n.security, enterprise: n.security.includes("802.1X") });
      const known = savedProfile(saved, n.ssid);
      row.addEventListener("click", () => (known ? activate(known) : askPassword()));
      if (!known || !n.security) return row;
      const line = h("div", "line");
      row.classList.add("grow");
      line.append(row, button(t("wifi.changePassword"), "", askPassword));
      return line;
    }

    function searchCard() {
      const tools = h("div", "button-row");
      tools.append(
        button(t("wifi.scan"), "primary", () =>
          act(t("wifi.scanning"), async () => {
            networks = await api("POST", "/api/wifi/scan");
          }),
        ),
        button(t("wifi.addHidden"), "", () => showForm({ ssid: "", security: null, hidden: true })),
      );
      const nodes = [tools];
      if (networks) {
        const list = h("div", "slist results");
        list.append(...networks.map(networkRow));
        nodes.push(networks.length ? list : h("p", "hint", t("wifi.noneFound")));
      }
      return card(t("wifi.networks"), ...nodes);
    }

    function move(from, to) {
      const changes = priorityChanges(saved, from, to);
      return act(t("wifi.saving"), async () => {
        try {
          for (const c of changes) await api("PUT", `/api/wifi/${c.uuid}/priority`, { priority: c.priority });
        } finally {
          saved = await ctx.wifi.refresh(); // shows what was stored, also after a failure halfway
        }
      });
    }

    function forget(entry) {
      closeDialog = dialog(t("wifi.forgetConfirm", { name: savedLabel(entry) }), [
        { label: t("search.cancel") },
        {
          label: t("wifi.forget"),
          primary: true,
          onTap: () =>
            act(t("wifi.saving"), async () => {
              await api("DELETE", `/api/wifi/${entry.uuid}`);
              saved = await ctx.wifi.refresh();
            }),
        },
      ]);
    }

    function activate(entry) {
      return act(t("wifi.connecting"), async () => {
        ctx.wifi.set(await api("POST", `/api/wifi/${entry.uuid}/activate`));
        showToast(t("wifi.connectedTo", { name: savedLabel(entry) }));
        saved = await ctx.wifi.refresh();
      });
    }

    function savedCard() {
      if (!saved) return card(t("wifi.saved"), h("p", "hint", t("wifi.loading")));
      const list = h("div", "slist");
      saved.forEach((entry, i) => {
        const row = h("div", "srow stockrow");
        const names = h("span", "grow");
        names.append(h("span", "stock-name", savedLabel(entry)));
        // A profile called something else (made by the installer, or a copy "X 1").
        if (entry.name !== savedLabel(entry)) names.append(h("span", "stock-sym", entry.name));
        row.append(names);
        if (entry.active) row.append(h("span", "tagline ok", t("wifi.connected")));
        else row.append(button(t("wifi.connect"), "", () => activate(entry)));
        const up = iconButton("▲", t("wifi.priorityUp"), () => move(i, i - 1));
        const down = iconButton("▼", t("wifi.priorityDown"), () => move(i, i + 1));
        up.disabled = Boolean(busy) || i === 0;
        down.disabled = Boolean(busy) || i === saved.length - 1;
        row.append(up, down, button(t("wifi.forget"), "danger", () => forget(entry)));
        list.append(row);
      });
      const nodes = saved.length ? [h("p", "hint", t("wifi.savedHint")), list] : [h("p", "hint", t("wifi.noneSaved"))];
      return card(t("wifi.saved"), ...nodes);
    }

    function countryCard() {
      const current = ctx.state.settings.wifi_country ?? "SE";
      const chips = h("div", "chips-wrap");
      for (const cc of countryList(current)) {
        const c = chip(t(`wifi.country.${COUNTRIES.includes(cc) ? cc : "other"}`, { cc }), cc === current, () => {
          if (cc === current) return;
          act(t("wifi.saving"), async () => {
            await api("PUT", "/api/wifi/country", { cc });
            ctx.state.settings.wifi_country = cc; // the "settings" event says the same
          });
        });
        c.disabled = Boolean(busy);
        chips.append(c);
      }
      return card(t("wifi.countryTitle"), h("p", "hint", t("wifi.countryHint")), chips);
    }

    function draw() {
      const top = f.body.scrollTop;
      const nodes = [];
      paintStrip();
      if (ctx.state.wifi?.connectivity === "portal") nodes.push(portalBanner());
      nodes.push(currentCard(), searchCard(), savedCard(), countryCard());
      f.body.replaceChildren(...nodes);
      f.body.scrollTop = top;
    }

    view = { draw };
    wrap.replaceChildren(f.root);
    draw();
  }

  // ---- connect form -----------------------------------------------------------------------

  // Built once and then only shown/hidden: a redraw would drop the focus and the keyboard.
  function showForm(preset) {
    const form = { ssid: "", hidden: false, security: null, password: "", enterprise: false, identity: "", eap: "peap", ...preset };
    let reveal = false;
    error = "";

    const connect = btn(t("wifi.connect"), "primary", submit);
    const f = frame(ctx, {
      title: form.hidden ? t("wifi.addHidden") : form.ssid,
      back: t("search.cancel"),
      onBack: leave,
      actions: [connect],
      editable: false,
    });
    const paintStrip = addStrip(f);

    // type "search" for names: the keyboard must not capitalise the first letter.
    function field(type, label, key) {
      const input = h("input", "search-input");
      input.type = type;
      input.placeholder = label;
      input.setAttribute("aria-label", label);
      input.autocomplete = "off";
      input.setAttribute("autocapitalize", "off");
      input.spellcheck = false;
      input.value = form[key];
      input.addEventListener("input", () => {
        form[key] = input.value;
        view.sync();
      });
      return input;
    }
    function toggle(label, on, onToggle) {
      const line = h("div", "line");
      const sw = switchEl(on, () => {
        const next = !sw.classList.contains("on");
        sw.classList.toggle("on", next);
        sw.setAttribute("aria-checked", String(next));
        onToggle(next);
      }, label);
      line.append(h("span", "grow", label), sw);
      return line;
    }

    const ssid = field("search", t("wifi.ssid"), "ssid");
    const identity = field("search", t("wifi.identity"), "identity");
    identity.maxLength = 256;
    ssid.maxLength = 32;
    const password = field("password", t("wifi.password"), "password");
    password.maxLength = 256;
    const show = toggle(t("wifi.showPassword"), reveal, (on) => {
      reveal = on;
      password.type = on ? "search" : "password";
    });
    const eap = h("div", "line");
    const drawEap = () =>
      eap.replaceChildren(
        segmented([{ value: "peap", label: "PEAP" }, { value: "ttls", label: "TTLS" }], form.eap, (v) => {
          form.eap = v;
          drawEap();
          view.sync();
        }),
      );
    drawEap();
    const enterprise = toggle(t("wifi.enterprise"), form.enterprise, (on) => {
      form.enterprise = on;
      view.sync();
    });

    const box = h("div", "card limitform");
    box.append(ssid, identity, password, show, enterprise, eap);
    if (!form.hidden) ssid.remove();
    f.body.append(box);

    function wipe() {
      form.password = "";
      password.value = "";
    }

    function leave() {
      wipe();
      document.activeElement?.blur?.();
      error = "";
      showList();
    }

    async function submit() {
      if (!canConnect(form)) return;
      document.activeElement?.blur?.();
      const ok = await act(t("wifi.connecting"), async () => {
        ctx.wifi.set(await api("POST", "/api/wifi/connect", connectBody(form)));
      });
      if (!ok) return; // the fields stay, so that a typo can be corrected
      wipe();
      showToast(t("wifi.connectedTo", { name: form.ssid }));
      if (!alive) return;
      if (view === mine) showList();
      load();
    }

    const mine = {
      wipe,
      sync() {
        const open = form.security === "" && !form.enterprise;
        identity.hidden = eap.hidden = !form.enterprise;
        password.hidden = show.hidden = open;
        paintStrip();
        connect.disabled = Boolean(busy) || !canConnect(form);
        for (const node of box.querySelectorAll("input, button")) node.disabled = Boolean(busy);
      },
    };
    view = mine;
    wrap.replaceChildren(f.root);
    mine.sync();
  }

  const unsubscribe = subscribeEvents((ev) => {
    if (ev?.type === "wifi") redraw(); // the connect form does not show the status
  });
  showList();
  load();

  return {
    root: wrap,
    redraw,
    destroy() {
      alive = false;
      unsubscribe();
      view?.wipe?.();
      closeDialog?.();
      document.activeElement?.blur?.(); // closes the on-screen keyboard
    },
  };
}
