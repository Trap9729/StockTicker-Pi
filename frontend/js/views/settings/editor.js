// Working copy of the settings for one screen. Nothing is written until save(): every change
// the user makes lives in `settings` only, "Spara" sends the whole document with one PUT.
// No DOM here (the toast is injected), so it is testable in Node.
//
// Backend-owned state: `limit.armed` is flipped by the backend (false after a one-shot fired,
// true again after a repeat limit re-arms) and persisted. The working copy is only a snapshot,
// so mergeArmed() copies `armed` from the live settings (state.settings, kept current by SSE)
// into whatever we send or hold. Limits are only added or removed on this UI, never edited in
// place, so an existing id always keeps the live `armed`; a new limit keeps armed=true.

import { ApiError, putSettings } from "../../api.js";
import { t } from "../../i18n.js";
import { showToast } from "../../toast.js";
import { clone } from "./util.js";

export function mergeArmed(work, live) {
  const next = clone(work);
  const armed = new Map();
  for (const s of live?.stocks ?? []) for (const l of s.limits ?? []) armed.set(`${s.id}/${l.id}`, l.armed);
  for (const s of next.stocks) {
    for (const l of s.limits ?? []) {
      const key = `${s.id}/${l.id}`;
      if (armed.has(key)) l.armed = armed.get(key);
    }
  }
  return next;
}

export function createEditor(state, { put = putSettings, toast = showToast } = {}) {
  let work = clone(state.settings);
  let baseline = JSON.stringify(work);
  let saving = false;

  return {
    get settings() {
      return work;
    },
    set(next) {
      work = next;
    },
    isDirty: () => JSON.stringify(work) !== baseline,
    // The live settings changed under us (SSE). Clean copy: adopt them (returns true when the
    // screen needs redrawing). Dirty copy: keep the user's edits, refresh only `armed`, in the
    // baseline too so the copy does not look edited because of it.
    rebase() {
      const live = state.settings;
      if (!this.isDirty()) {
        const fresh = JSON.stringify(live);
        if (fresh === baseline) return false;
        work = clone(live);
        baseline = fresh;
        return true;
      }
      work = mergeArmed(work, live);
      baseline = JSON.stringify(mergeArmed(JSON.parse(baseline), live));
      return false;
    },
    async save() {
      if (saving) return false;
      saving = true;
      try {
        const saved = await put(mergeArmed(work, state.settings));
        work = clone(saved);
        baseline = JSON.stringify(work);
        state.settings = saved; // the board redraws from this; the SSE "settings" event repeats it
        toast(t("settings.saved"));
        return true;
      } catch (err) {
        toast(err instanceof ApiError && err.status === 422 ? t("settings.invalid") : t("settings.saveFailed"));
        return false;
      } finally {
        saving = false;
      }
    },
  };
}
