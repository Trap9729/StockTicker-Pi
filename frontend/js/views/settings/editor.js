// Working copy of the settings for one screen. Nothing is written until save(): every change
// the user makes lives in `settings` only, "Spara" sends the whole document with one PUT.
// No DOM here (the toast is injected), so it is testable in Node.

import { ApiError, putSettings } from "../../api.js";
import { t } from "../../i18n.js";
import { showToast } from "../../toast.js";
import { clone } from "./util.js";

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
    async save() {
      if (saving) return false;
      saving = true;
      try {
        const saved = await put(work);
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
