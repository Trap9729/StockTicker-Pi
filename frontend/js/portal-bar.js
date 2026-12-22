// The hotel login page opens in its own browser window, which sway places below the top 80 px.
// While it is open the kiosk fills that strip with a "Klar" button that closes the window again.

import { t } from "./i18n.js";

// Survives a page reload: the window stays open then, and "Klar" is the only way to close it.
export const PORTAL_KEY = "stockticker.portalOpen";

export function createPortalBar({ api, onClosed, doc = document, storage = globalThis.sessionStorage }) {
  let node = null;
  let generation = 0; // bumped by open and "Klar": older knowledge about the window is void

  function show() {
    if (node) return;
    node = doc.createElement("div");
    node.className = "portal-bar";
    const label = doc.createElement("span");
    label.textContent = t("wifi.portalHint");
    const done = doc.createElement("button");
    done.className = "sbtn primary";
    done.type = "button";
    done.textContent = t("wifi.portalDone");
    done.addEventListener("click", async () => {
      done.disabled = true;
      generation++;
      label.textContent = t("wifi.portalHint");
      label.className = "";
      try {
        await api("POST", "/api/wifi/portal/close"); // harmless when nothing is open
      } catch {
        done.disabled = false;
        // In the bar: anywhere else is under the login window.
        label.textContent = t("wifi.portalFailed");
        label.className = "error";
        return;
      }
      generation++;
      storage.removeItem(PORTAL_KEY);
      node.remove();
      node = null;
      onClosed();
    });
    node.append(label, done);
    doc.body.append(node);
  }

  if (storage.getItem(PORTAL_KEY)) show();

  function opened() {
    storage.setItem(PORTAL_KEY, "1");
    show();
  }

  return {
    async open() {
      await api("POST", "/api/wifi/portal/open");
      generation++;
      opened();
    },
    // The backend knows whether the window is open, also after the kiosk browser restarted.
    // Call before asking; give the answer to the returned function. It only ever shows the bar.
    watch() {
      const asked = generation;
      return (open) => {
        if (open && asked === generation) opened();
      };
    },
  };
}
