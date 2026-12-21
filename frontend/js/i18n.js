// Swedish UI strings. Flat keys, `{name}` placeholders. Later tasks add more keys.
export const sv = {
  "keyboard.shift": "Skift",
  "keyboard.back": "Radera",
  "keyboard.space": "Mellanslag",
  "keyboard.enter": "Klar",

  "board.empty": "Inga aktier ännu – tryck på ⚙ för att lägga till",
  "board.delayed": "fördröjd {min} min",
  "board.loading": "Hämtar kurser…",
  "board.page": "Sida {n} av {total}",

  "alert.above": "över",
  "alert.below": "under",
  "alert.summary": "{n} larm under natten", // "larm" has no plural form

  "status.unsynced": "Tiden ej synkad",
  "status.refreshed": "⟳ {ago}",
  "status.never": "⟳ –",
  "status.wifi": "Wifi",
  "status.settings": "Inställningar",
  "status.sourceError": "Ingen kontakt med Yahoo",

  "market.REGULAR": "ÖPPEN",
  "market.CLOSED": "STÄNGD",
  "market.PRE": "FÖRHANDEL",
  "market.POST": "EFTERHANDEL",
  "market.ALWAYS": "DYGNET RUNT",

  "notice.settings.backup": "Inställningarna kunde inte läsas – säkerhetskopian används",
  "notice.settings.defaults": "Inställningarna kunde inte läsas – standardinställningar används",

  "el.name": "Namn / ticker",
  "el.price": "Pris",
  "el.change": "Förändring",
  "el.chart": "Graf",
  "el.open": "Öppningspris",
  "el.prev_close": "Föregående stängning",
  "el.day_range": "Dagens högsta/lägsta",
  "el.volume": "Volym",
  "el.range_52w": "52 veckor högsta/lägsta",
  "el.currency": "Valuta",
  "el.market_state": "Börsstatus",
  "el.updated": "Senast uppdaterad",
  "el.extended": "Före/efter börs",

  "el.short.open": "Öppn",
  "el.short.prev_close": "Fg stängn",
  "el.short.day_range": "Dag",
  "el.short.volume": "Volym",
  "el.short.range_52w": "52 v",
  "el.short.updated": "Uppdaterad",
  "el.short.pre": "Förhandel",
  "el.short.post": "Efterhandel",
  "el.short.extended": "Före/efter",
  "el.stale": "senast uppdaterad {ago}",
  "el.stale.unknown": "ingen kurs ännu",

  "opt.show": "Visa",
  "opt.show.name": "Namn",
  "opt.show.ticker": "Ticker",
  "opt.show.both": "Båda",
  "opt.show.pct": "Procent",
  "opt.show.abs": "Belopp",
  "opt.decimals": "Decimaler",
  "opt.period": "Period",
  "opt.period.1d": "Dag",
  "opt.period.5d": "5 dagar",
  "opt.period.1mo": "1 månad",
  "opt.period.1y": "1 år",
  "opt.show_limits": "Visa kursgränser",
};

export function t(key, vars) {
  if (!Object.hasOwn(sv, key)) throw new Error(`unknown i18n key: ${key}`);
  const s = sv[key];
  if (!vars) return s;
  return s.replace(/\{(\w+)\}/g, (m, name) => (Object.hasOwn(vars, name) ? String(vars[name]) : m));
}
