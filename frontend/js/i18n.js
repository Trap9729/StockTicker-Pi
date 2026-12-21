// Swedish UI strings. Flat keys, `{name}` placeholders. Later tasks add more keys.
export const sv = {
  "keyboard.shift": "Skift",
  "keyboard.back": "Radera",
  "keyboard.space": "Mellanslag",
  "keyboard.enter": "Klar",
};

export function t(key, vars) {
  if (!Object.hasOwn(sv, key)) throw new Error(`unknown i18n key: ${key}`);
  const s = sv[key];
  if (!vars) return s;
  return s.replace(/\{(\w+)\}/g, (m, name) => (Object.hasOwn(vars, name) ? String(vars[name]) : m));
}
