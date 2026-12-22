# Spike results

Hardware and network experiments that later tasks build on. Steps 3–6 (portal window, NM profiles, display power, symlink switch) run on the Pi with a separate SD card and are still pending.

## Yahoo

Captured from the owner's PC on 2026-12-21 at 19:32 CET (US regular session open, Stockholm closed). To be re-checked from the Pi.

- `GET https://query1.finance.yahoo.com/v8/finance/chart/{symbol}` with a desktop browser User-Agent: HTTP 200, **no cookie or crumb needed**.
- Invalid symbol (`NOSUCH.ST`): HTTP **404** with body `{"chart":{"result":null,"error":{"code":"Not Found",...}}}`.
- `GET https://query2.finance.yahoo.com/v1/finance/search?q=telia&quotesCount=8&newsCount=0`: HTTP 200; `quotes[]` with `symbol`, `quoteType`, `shortname`/`longname`, `exchange`.
- `meta` fields present for TEL2-B.ST, BTC-USD and AAPL: `regularMarketPrice`, `chartPreviousClose`, `previousClose`, `currentTradingPeriod` (`pre`/`regular`/`post` with `start`/`end` epoch seconds), `tradingPeriods`, `instrumentType` (`EQUITY`, `CRYPTOCURRENCY`), `fiftyTwoWeekHigh`/`Low`, `regularMarketDayHigh`/`Low`, `regularMarketVolume`, `longName`, `shortName`, `exchangeName`, `fullExchangeName`, `exchangeTimezoneName`, `currency`, `regularMarketTime`, `hasPrePostMarketData`, plus `fulldayPrice`/`fulldayChange`/`fulldayChangePercent`, `regularMarketChangePercent`.
- **No delay field** (`exchangeDataDelayedBy` absent) → `delay_min` stays `None` unless such a key appears.
- BTC-USD `previousClose` is a calendar-day close, not 24 h ago → the 24 h rule in `compute_change` stands.
- `chart_aapl_post.json` was captured during the US regular session (it contains pre-market candles). The post-session test derives its state synthetically (ledger ruling R8).

Fixtures: `backend/tests/fixtures/chart_tel2.json`, `chart_btc_2d.json`, `chart_aapl_post.json`, `chart_invalid.json`, `search_telia.json`.

## Portal window

Pending (Pi).

Antaget (PC) — verifiera på Pi: portalfönstret startas som Chromium --app med --class=stockticker-portal (app_id antas bli "stockticker-portal") och wvkbd-mobintl som tangentbord; sway-regler i deploy-steget matchar detta app_id.

Antaget (PC) — verifiera på Pi: kiosk-Chromium är INTE i helskärm (sway ritar inte flytande fönster ovanför ett helskärmsfönster). Den startas som `--app=http://127.0.0.1:8080/ --class=stockticker-kiosk` och är det enda tilade fönstret på arbetsyta 1 utan ram, list och mellanrum, så den fyller 1280×800 utan namnlist. sway-regeln för kiosken matchar bara app_id "stockticker-kiosk" och träffar aldrig portalfönstret, som flyter ovanpå (1280×720 på 0,80) under kioskens "Klar"-list.

## NM profiles on /data

Pending (Pi).

Antaget (PC) — verifiera på Pi: NetworkManager-profiler sparas i /data/network/system-connections via bind-mount före NetworkManager.service; appen använder bara nmcli och bryr sig inte om var profilerna ligger.

## Display power

Pending (Pi).

Antaget (PC) — verifiera på Pi: pekskärmen väcker skärmen via evdev (TouchWaker) även när HDMI-utgången är avstängd; Chromium behöver inte ta emot tryck när skärmen är av.

Antaget (PC) — verifiera på Pi: sway använder $SWAYSOCK (/run/user/<uid>/sway-ipc.sock, satt i ~/.bash_profile innan sway startar) som sökväg till sin IPC-socket, så att appen når den med samma värde i /etc/stockticker.env.

## Symlink switch under power loss

Pending (Pi).
