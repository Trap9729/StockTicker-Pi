# StockTicker (new) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A power-loss-safe Raspberry Pi 4B stock ticker kiosk with configurable rows of "elements", a price-only grid, price limits, in-app Wi-Fi (incl. hotel login pages) and a safe one-button self-update from signed GitHub releases.

**Architecture:** PyroTV's proven appliance base (Bookworm Lite, read-only overlay root, ext4 `/data`, sway + Chromium kiosk) runs a FastAPI backend on `127.0.0.1:8080` and a no-build ES-module frontend. The app itself lives on `/data/app/releases/<version>` behind an atomic `current` symlink; a small root-owned updater on the read-only root installs signed releases and rolls back if the new version does not report healthy within 60 s.

**Tech Stack:** Python 3.11 (Bookworm system Python), FastAPI, uvicorn, pydantic v2, httpx; vanilla JS ES modules, uPlot (vendored), `node --test`; NetworkManager (`nmcli`), sway/`swaymsg`, systemd, polkit; Ed25519 via `cryptography` (apt `python3-cryptography` on the Pi); Playwright for one e2e smoke test.

**Spec:** `docs/superpowers/specs/2026-12-21-stockticker-design.md` (Swedish). Read it before any task.

**Reused project:** PyroTV at `C:\Users\ivan\Documents\PyroTV` (owner-tested on hardware). Files marked "copy from PyroTV" are copied, renamed (`pyrotv` → `stockticker`) and trimmed; keep their comments that explain *why*.

## Global Constraints

- Target: Raspberry Pi 4B 2 GB, Raspberry Pi OS Lite 64-bit **Bookworm** only (`VERSION_CODENAME=bookworm`), screen 1280×800 on `HDMI-A-1` + USB touch.
- Python `>=3.11`; runtime deps pinned exactly in `backend/pyproject.toml` and hash-locked in `requirements.lock`.
- Frontend: no build step, no npm runtime deps; uPlot is vendored under `frontend/vendor/uplot/`.
- All UI text Swedish, all strings in `frontend/js/i18n.js`.
- Backend listens on `127.0.0.1:8080` only. No phone/web settings page, no PIN. Settings only from the touchscreen.
- Every persistent write goes to `/data` through `atomic_write_bytes` / `atomic_write_json` (tmp → fsync → rename → fsync dir).
- Limits: max **16** stocks; rows per page **1–8, default 5**; refresh **60 s** when any market is open, **900 s** when all closed; price-limit re-arm margin **0.5 %**; health deadline **60 s** after an update (90 s at boot); keep the **2** newest releases.
- Releases: tags `vX.Y.Z`, assets `stockticker-X.Y.Z.tar.gz` + `stockticker-X.Y.Z.tar.gz.sig` (Ed25519 over the tarball bytes), public repo; prereleases ignored.
- SSH key-only (password auth off). The builder never types passwords; Pi access is by SSH key.
- Swedish number format (`sv-SE`: `132,40`, thin-space thousands) everywhere a number is shown.
- Repo slug (owner/name) comes from `STOCKTICKER_REPO` in `/etc/stockticker.env`; never hard-code it in code.

## Review Focus

1. **Yahoo returns partial or odd data** (no `open` yet before the session, crypto without 52-week values, a delisted/invalid symbol, `null` points in the series): the row shows `–` for that element and keeps working; one bad symbol never stops the others. → tests in Task 4 and Task 5.
2. **Settings file truncated, empty or garbage after a power cut** (and the `.bak` too): app starts on the backup, else on defaults, and shows a notice; it never crash-loops. → tests in Task 2.
3. **Clock not synced at boot without network** (Pi has no RTC; time may be days behind): status bar says "Tiden ej synkad", night mode does nothing, "X min sedan" never shows negative or absurd values, market state comes from Yahoo not the local clock. → tests in Task 10 and `format.test.js` in Task 7.
4. **Wi-Fi names and passwords with spaces, `:`, `\`, å/ä/ö, emoji, or a hidden SSID; wrong password**: nmcli args are passed as a list (never a shell string), terse output with escaped `:` parses correctly, and a wrong password shows "Fel lösenord", not a generic error. → tests in Task 11.
5. **Update interrupted** (download fails half-way, bad signature, power cut after the switch but before health): the old version keeps running or is restored at boot; a half-unpacked `.partial` release is cleaned up. → tests in Task 14.

---

## File Structure

```
<repo>/
  VERSION                         # "0.1.0" — single source of the app version
  release.json                    # {"deploy_level": 1} — minimum OS/deploy level the release needs
  requirements.lock               # hash-locked runtime deps for aarch64/cp311 (generated)
  backend/
    pyproject.toml
    stockticker/
      __init__.py
      main.py                     # zero-arg factory for uvicorn --factory
      app.py                      # create_app(): routes, lifespan, background tasks
      config.py                   # Config from env
      atomic.py                   # atomic file writes
      events.py                   # EventBus (copy from PyroTV)
      settings.py                 # pydantic settings model + defaults + migrate()
      settings_store.py           # load/save with .bak fallback
      quotes/
        __init__.py
        model.py                  # Quote, Series, SeriesPoint, SearchHit, errors, QuoteSource protocol
        change.py                 # change calc incl. 24 h crypto rule
        market.py                 # market state from Yahoo trading periods
        yahoo.py                  # YahooSource + pure parse_chart / parse_search
        fake.py                   # FakeSource for dev/tests
      cache.py                    # QuoteCache persisted to /data
      poller.py                   # fetch loop, backoff, series refresh, SSE publish
      tools/
        __init__.py               # analysis-tool registry
        price_limit.py            # check_limit()
      alerts.py                   # AlertEngine (night queue, ack)
      clock.py                    # local time, NTP-synced check
      night.py                    # in_night(), NightController
      display.py                  # SwayDisplay / FakeDisplay power control
      wifi.py                     # nmcli wrapper, parse_terse, error mapping
      portal.py                   # captive-portal window (chromium --app + wvkbd)
      updates.py                  # GitHub check, request install, status, health mark
      system.py                   # about info, touch calibration runner
    tests/ ...                    # one test_*.py per module, fixtures/ with captured Yahoo JSON
  updater/
    pyproject.toml                # stdlib + cryptography only; installed to the RO root
    stockticker_updater/
      __init__.py
      versions.py  sign.py  layout.py  release.py  status.py  main.py
    tests/ ...
  frontend/
    index.html  package.json
    css/ app.css  board.css  settings.css  keyboard.css
    vendor/uplot/ uPlot.esm.js  uPlot.min.css  LICENSE
    js/
      main.js  api.js  dom.js  toast.js  i18n.js  gestures.js
      keyboard.js  keyboard-logic.js          # copy from PyroTV
      format.js  layout.js  elements.js  chart.js  alerts.js
      views/ board.js  statusbar.js  grid.js  calibrate.js
      views/settings/ index.js  stocks.js  rows.js  display.js  wifi.js  system.js  update.js
    tests/ *.test.js
  deploy/
    install.sh  overlay.sh  kiosk.sh  offline.html  sway.conf  touch-calibrate.py
    stockticker.service  stockticker-updater.service  stockticker-updater-verify.service
    50-stockticker.rules  stockticker.sudoers  nm-connectivity.conf  sshd-keyonly.conf
    stockticker.env.example  release-key.pub  README.md
  tools/release/ keygen.py  make_release.py
  e2e/ package.json  playwright.config.ts  run_server.py  smoke.spec.ts
  docs/superpowers/specs/…  docs/superpowers/plans/…  docs/spike-results.md
```

---

### Task 0: Hardware spike on the real Pi

Throwaway experiments that later tasks build on. Results and captured data go in `docs/spike-results.md` and `backend/tests/fixtures/`. No product code.

**Files:**
- Create: `docs/spike-results.md`, `backend/tests/fixtures/chart_tel2.json`, `chart_btc_2d.json`, `chart_aapl_post.json`, `chart_invalid.json`, `search_telia.json`

**Interfaces:**
- Produces: decisions recorded in `docs/spike-results.md` under these exact headings, which Tasks 4, 10, 11, 12, 14, 15 read: `## Yahoo`, `## Portal window`, `## NM profiles on /data`, `## Display power`, `## Symlink switch under power loss`.

- [ ] **Step 1: Get access.** Ask the owner for the Pi's address and user, and to use a **separate SD card** (not the PyroTV card) flashed with Bookworm Legacy Lite 64-bit per PyroTV `deploy/README.md` steps 1–3, with the owner's SSH public key added. Verify: `ssh <user>@<host> 'grep VERSION_CODENAME /etc/os-release'` prints `VERSION_CODENAME=bookworm`.
- [ ] **Step 2: Yahoo from the Pi.** On the Pi, `curl -sA 'Mozilla/5.0' 'https://query1.finance.yahoo.com/v8/finance/chart/TEL2-B.ST?range=1d&interval=5m&includePrePost=true'` and the same for `BTC-USD` (`range=2d&interval=15m`), `AAPL` (during US after-hours if possible), `NOSUCH.ST`, and `https://query2.finance.yahoo.com/v1/finance/search?q=telia&quotesCount=8&newsCount=0`. Save each to the fixture files above. Record under `## Yahoo`: HTTP status, whether a cookie/crumb was needed, which `meta` fields exist (`regularMarketPrice`, `chartPreviousClose`, `previousClose`, `currentTradingPeriod`, `instrumentType`, `fiftyTwoWeekHigh/Low`, `regularMarketDayHigh/Low`, `regularMarketVolume`, `longName`, `shortName`, `exchangeTimezoneName`, `currency`, any delay field). **If the chart endpoint needs a crumb or is blocked**, record that; Task 4 then switches to `yfinance` behind the same `QuoteSource` interface.
- [ ] **Step 3: Kiosk + portal window.** `sudo apt-get install -y sway chromium wvkbd` (use `chromium-browser` if that is the package name). Start sway on tty1 with a minimal config, Chromium `--kiosk` on a test page. From SSH (with `SWAYSOCK` set) launch a second `chromium --app=http://neverssl.com --user-data-dir=/tmp/portal` and find its `app_id` with `swaymsg -t get_tree`. Try sway rules `for_window [app_id="<id>"] floating enable, resize set 1280 720, move position 0 80` and confirm the kiosk's top 80 px stay visible and tappable. Start `wvkbd-mobintl` and confirm it draws above the portal window and types into it. Record app_id, the working rules, and whether wvkbd works under `## Portal window`. The kiosk's own web keyboard cannot type into another window, so if wvkbd does not work, try `squeekboard` with the portal window floating; if neither works, record it and tell the owner that login pages needing typing (room number) will not work in v1.
- [ ] **Step 4: NM profiles on /data.** Create a test ext4 dir `/data/network/system-connections` (root 0700), add fstab line `/data/network/system-connections /etc/NetworkManager/system-connections none bind,x-systemd.before=NetworkManager.service 0 0`, enable the overlay (`sudo raspi-config nonint do_overlayfs 0`), reboot, `nmcli device wifi connect <owner's network>` (owner types the password on the Pi or via `nmcli --ask` in their own SSH session), reboot twice, confirm it reconnects. Also run `nmcli networking connectivity check` with `/etc/NetworkManager/conf.d/connectivity.conf` (`[connectivity]\nuri=http://nmcheck.gnome.org/check_network_status.txt\ninterval=300`). Record under `## NM profiles on /data`.
- [ ] **Step 5: Display power.** `swaymsg output HDMI-A-1 power off`, then tap the screen: does Chromium receive a `pointerdown` (log via a test page that `fetch`es a URL on tap)? Then `power on`. Record under `## Display power`; if touches are not delivered while off, record "use evdev wake" (Task 10 then reads `/dev/input/event*` for BTN_TOUCH).
- [ ] **Step 6: Symlink switch under power loss.** With the overlay on, write a script that loops: create `/data/app/releases/a` and `b`, `ln -sfn` via tmp + `mv -T` to flip `/data/app/current`, `sync`. Owner pulls power ~5 times mid-loop. After each boot `readlink /data/app/current` must point at `a` or `b`, never missing/dangling. Record under `## Symlink switch under power loss`.
- [ ] **Step 7: Write `docs/spike-results.md`** with the five headings and a "Consequences for the plan" list. Commit (after Task 1 creates the repo, or keep locally and commit in Task 1).

### Task 1: Repository skeleton, config, atomic writes, app factory

**Files:**
- Create: `VERSION` (`0.1.0`), `release.json`, `.gitignore`, `README.md`, `backend/pyproject.toml`, `backend/stockticker/{__init__,main,app,config,atomic,events}.py`, `frontend/index.html`, `frontend/package.json`, `frontend/js/{dom,toast,keyboard,keyboard-logic}.js` + `frontend/css/keyboard.css` (copy from PyroTV), `backend/tests/{conftest,test_atomic,test_config,test_app_basic}.py`
- Copy specs/plans/spike results into `docs/`.

**Interfaces:**
- Produces:
  - `Config(data_dir: Path, static_dir: Path, run_dir: Path, repo: str, version: str, fake_source: bool, fake_hw: bool, sway_output: str = "HDMI-A-1", calibrate_script: Path)` with properties `settings_path = data_dir/"settings.json"`, `cache_path = data_dir/"cache"/"quotes.json"`, `update_dir = data_dir/"update"`; `ensure_dirs() -> None`.
  - `load_config(env: Mapping[str, str] = os.environ) -> Config`; env names `STOCKTICKER_DATA_DIR` (default `/data`), `STOCKTICKER_STATIC` (default `<repo>/frontend`), `STOCKTICKER_RUN_DIR` (default `/run/stockticker`), `STOCKTICKER_REPO` (default `""`), `STOCKTICKER_FAKE_SOURCE`, `STOCKTICKER_FAKE_HW` (`"1"` = true), `STOCKTICKER_SWAY_OUTPUT`, `STOCKTICKER_CALIBRATE` (default `/opt/stockticker/deploy/touch-calibrate.py`). `version` is read from `<repo>/VERSION`, stripped.
  - `atomic_write_bytes(path: Path, data: bytes) -> None`, `atomic_write_json(path: Path, obj: Any) -> None` (UTF-8, `ensure_ascii=False`, indent 2).
  - `EventBus` (copy PyroTV `events.py` unchanged).
  - `create_app(config: Config, *, deps: Deps | None = None) -> FastAPI` — `Deps` is a dataclass later tasks extend with injectable fakes (source, wifi runner, display, clock). This task: serves `static_dir` at `/`, `GET /api/health` → `{"ok": true, "version": config.version}`.
  - `main.app() -> FastAPI` (uvicorn `--factory`).

- [ ] **Step 1: Create the GitHub repo.** Ask the owner for the repo name (the old private `Trap9729/StockTicker` exists, so the new public one needs another name; propose `StockTicker-Pi`). `gh repo create <owner>/<name> --public`, clone to `C:\Users\ivan\Documents\<name>`, add the files below.
- [ ] **Step 2: Write failing tests**

```python
# test_atomic.py
def test_atomic_write_replaces_whole_file(tmp_path):
    p = tmp_path / "s.json"
    atomic_write_json(p, {"a": 1}); atomic_write_json(p, {"a": 2})
    assert json.loads(p.read_text("utf-8")) == {"a": 2}
    assert [x.name for x in tmp_path.iterdir()] == ["s.json"]   # no tmp leftovers

def test_atomic_write_keeps_old_file_if_write_fails(tmp_path, monkeypatch):
    p = tmp_path / "s.json"; atomic_write_json(p, {"a": 1})
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("boom")))
    with pytest.raises(OSError): atomic_write_json(p, {"a": 2})
    assert json.loads(p.read_text("utf-8")) == {"a": 1}

# test_config.py
def test_defaults(): c = load_config({}); assert c.data_dir == Path("/data") and c.run_dir == Path("/run/stockticker") and c.version == "0.1.0"
def test_fake_flags(): assert load_config({"STOCKTICKER_FAKE_SOURCE": "1"}).fake_source is True

# test_app_basic.py (httpx AsyncClient + ASGITransport)
async def test_health(client): r = await client.get("/api/health"); assert r.json() == {"ok": True, "version": "0.1.0"}
async def test_index_served(client): assert "<html" in (await client.get("/")).text
```

- [ ] **Step 3: Run** `cd backend && pip install -e .[dev] && pytest -q` → FAIL (modules missing).
- [ ] **Step 4: Implement** the files above. `pyproject.toml`: deps `fastapi`, `starlette`, `pydantic`, `uvicorn`, `httpx` pinned to the PyroTV versions where present (fastapi 0.163.2, starlette 1.10.0, pydantic 2.14.3, uvicorn 0.54.0) and the newest httpx; dev extra `pytest`, `pytest-asyncio`. `conftest.py` provides `config` (tmp data dir, fake source/hw) and `client` fixtures.
- [ ] **Step 5: Run** `pytest -q` → PASS. `node --test frontend/tests` → PASS (copied keyboard tests from PyroTV `frontend/tests/keyboard.test.js`, adapted imports).
- [ ] **Step 6: Commit** `feat: repo skeleton, config, atomic writes, app factory`.

### Task 2: Settings model and power-safe store

**Files:**
- Create: `backend/stockticker/settings.py`, `backend/stockticker/settings_store.py`, `backend/tests/test_settings.py`, `backend/tests/test_settings_store.py`

**Interfaces:**
- Consumes: `atomic_write_json`.
- Produces (pydantic v2 models, all `model_config = ConfigDict(extra="ignore")`):
  - `ElementType = Literal["name","price","change","chart","open","prev_close","day_range","volume","range_52w","currency","market_state","updated","extended"]`
  - `Element(type: ElementType, enabled: bool = True, options: dict[str, Any] = {})`
  - `ELEMENT_DEFAULT_OPTIONS: dict[ElementType, dict]` = `name {"show": "name"}` (`name|ticker|both`), `price {"decimals": 2}`, `change {"show": "both"}` (`pct|abs|both`), `chart {"period": "1d", "show_limits": True}` (`1d|5d|1mo|1y`), others `{}`.
  - `default_template() -> list[Element]`: all 13 types in the order of `ElementType`; enabled = `name, price, change, chart, open, prev_close`; rest disabled.
  - `PriceLimit(id: str, direction: Literal["above","below"], level: float (gt=0), repeat: bool = False, margin_pct: float = 0.5 (ge=0, le=20), armed: bool = True)`
  - `Stock(id: str, symbol: str (1..32 chars), name: str, elements: list[Element] | None = None, limits: list[PriceLimit] = [])` — `None` elements = use template.
  - `Display(mode: Literal["rows","grid"] = "rows", rows_per_page: int = 5 (1..8), page_seconds: int = 10 (3..120))`
  - `Refresh(open_s: int = 60 (30..3600), closed_s: int = 900 (60..86400))`
  - `NightWindow(start: str = "23:00", end: str = "07:00")` validated `^([01]\d|2[0-3]):[0-5]\d$`
  - `Night(enabled: bool = False, action: Literal["dim","off"] = "off", weekday: NightWindow = NightWindow(), weekend: NightWindow = NightWindow(start="23:00", end="09:00"))`
  - `Settings(schema_version: int = 1, stocks: list[Stock] = [] (max_length=16), template: list[Element] = default_template(), display, refresh, timezone: str = "Europe/Stockholm" (must load in `zoneinfo`), night, wifi_country: str = "SE" (`^[A-Z]{2}$`))`; validator: stock ids unique.
  - `elements_for(settings: Settings, stock: Stock) -> list[Element]`
  - `migrate(raw: dict) -> dict` — v1: returns raw; unknown higher `schema_version` raises `ValueError`.
  - `SettingsStore(path: Path)`: `load() -> LoadResult(settings: Settings, source: Literal["file","backup","defaults"])`; `save(settings: Settings) -> None` (first `atomic_write_bytes(path.with_suffix(".json.bak"), <current file bytes>)` if the current file is valid, then `atomic_write_json(path, settings.model_dump(mode="json"))`); attribute `current: Settings`.

- [ ] **Step 1: Write failing tests**

```python
def test_default_template_order_and_enabled():
    t = default_template()
    assert [e.type for e in t][:6] == ["name","price","change","chart","open","prev_close"]
    assert [e.type for e in t if e.enabled] == ["name","price","change","chart","open","prev_close"]
    assert len(t) == 13

def test_limits(): 
    with pytest.raises(ValidationError): Settings(stocks=[Stock(id=str(i), symbol="A", name="A") for i in range(17)])
    with pytest.raises(ValidationError): Display(rows_per_page=9)
    with pytest.raises(ValidationError): Settings(timezone="Mars/Olympus")
    with pytest.raises(ValidationError): NightWindow(start="24:00")

def test_elements_for_uses_template_when_none(): ...  # stock.elements None → settings.template

# store
def test_missing_file_gives_defaults(tmp_path): r = SettingsStore(tmp_path/"settings.json").load(); assert r.source == "defaults"
def test_roundtrip(tmp_path): ...  # save then load → source "file", equal settings
def test_truncated_file_falls_back_to_backup(tmp_path):
    s = SettingsStore(p := tmp_path/"settings.json"); s.save(Settings(timezone="Europe/London")); s.save(Settings(timezone="Asia/Tokyo"))
    p.write_bytes(p.read_bytes()[:10])
    r = SettingsStore(p).load(); assert r.source == "backup" and r.settings.timezone == "Europe/London"
@pytest.mark.parametrize("junk", [b"", b"\x00\x00\x00", b"{not json", b'{"stocks": 5}'])
def test_both_corrupt_gives_defaults(tmp_path, junk):
    (tmp_path/"settings.json").write_bytes(junk); (tmp_path/"settings.json.bak").write_bytes(junk)
    assert SettingsStore(tmp_path/"settings.json").load().source == "defaults"
def test_save_never_overwrites_good_backup_with_corrupt_current(tmp_path): ...
def test_future_schema_version_is_not_silently_loaded(tmp_path): ...  # schema_version 99 → backup/defaults, file left untouched on disk
```

- [ ] **Step 2: Run** `pytest backend/tests/test_settings*.py -q` → FAIL.
- [ ] **Step 3: Implement** both modules per the interfaces.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: settings model and power-safe settings store`.

### Task 3: Quote model, change calculation, market state, fake source

**Files:**
- Create: `backend/stockticker/quotes/{__init__,model,change,market,fake}.py`, `backend/tests/test_change.py`, `test_market.py`, `test_fake_source.py`

**Interfaces:**
- Produces:
  - `MarketState = Literal["PRE","REGULAR","POST","CLOSED","ALWAYS"]` (`ALWAYS` = 24/7 crypto)
  - `@dataclass Quote(symbol: str, name: str, currency: str | None, quote_type: str, price: float | None, change_abs: float | None, change_pct: float | None, open: float | None, prev_close: float | None, day_high: float | None, day_low: float | None, volume: int | None, high_52w: float | None, low_52w: float | None, market_state: MarketState, exchange: str | None, exchange_tz: str | None, delay_min: int | None, ext_price: float | None, ext_change_pct: float | None, fetched_at: float)`; `to_json() -> dict`, `Quote.from_json(d) -> Quote`.
  - `@dataclass SeriesPoint(t: int, price: float)`; `@dataclass Series(symbol: str, period: Literal["1d","5d","1mo","1y"], points: list[SeriesPoint], fetched_at: float)`; `to_json/from_json`.
  - `@dataclass SearchHit(symbol: str, name: str, exchange: str, quote_type: str)`
  - Errors: `SourceError(Exception)`, `RateLimited(SourceError)`, `UnknownSymbol(SourceError)`.
  - `class QuoteSource(Protocol)`: `async def fetch(self, symbol: str) -> tuple[Quote, Series]` (series = `"1d"`; for crypto the last 24 h), `async def series(self, symbol: str, period: str) -> Series`, `async def search(self, text: str) -> list[SearchHit]`.
  - `compute_change(quote_type: str, price: float | None, prev_close: float | None, points: list[SeriesPoint], now: float) -> tuple[float | None, float | None]` — `CRYPTOCURRENCY`: reference = point with `t` closest to `now - 86400`, only if within 7200 s, else `(None, None)`; otherwise reference = `prev_close`. Returns `(price - ref, (price - ref) / ref * 100)`; `None` if price/ref missing or ref == 0.
  - `market_state(quote_type: str, periods: dict | None, now: float) -> MarketState` — crypto → `ALWAYS`; `periods` is Yahoo `currentTradingPeriod` (`pre`/`regular`/`post` each `{start,end}` epoch s); outside all → `CLOSED`; `None` → `CLOSED`.
  - `FakeSource(seed: int = 1, clock: Callable[[], float] = time.time)` implementing `QuoteSource`; symbols `TEL2-B.ST`, `TELIA.ST`, `VOLV-B.ST`, `ERIC-B.ST`, `BTC-USD`, `AAPL`; deterministic random walk; `UnknownSymbol` for others; `fail_next: SourceError | None` attribute for tests.

- [ ] **Step 1: Write failing tests**

```python
def test_stock_change_vs_prev_close():
    a, p = compute_change("EQUITY", 132.40, 130.05, [], now=0)
    assert a == pytest.approx(2.35) and p == pytest.approx(1.80700, abs=1e-4)
def test_crypto_uses_24h_ago_not_prev_close():
    now = 1_000_000; pts = [SeriesPoint(now - 86400 + 300, 100.0), SeriesPoint(now - 3600, 120.0)]
    assert compute_change("CRYPTOCURRENCY", 99.0, 50.0, pts, now) == (pytest.approx(-1.0), pytest.approx(-1.0))
def test_crypto_without_24h_point_gives_none(): assert compute_change("CRYPTOCURRENCY", 99.0, 50.0, [SeriesPoint(10, 1.0)], 1_000_000) == (None, None)
def test_missing_values_give_none(): assert compute_change("EQUITY", None, 1.0, [], 0) == (None, None); assert compute_change("EQUITY", 1.0, 0.0, [], 0) == (None, None)
@pytest.mark.parametrize("now,expected", [(50,"PRE"),(150,"REGULAR"),(250,"POST"),(400,"CLOSED")])
def test_market_state(now, expected):
    per = {"pre": {"start": 0, "end": 100}, "regular": {"start": 100, "end": 200}, "post": {"start": 200, "end": 300}}
    assert market_state("EQUITY", per, now) == expected
def test_crypto_always(): assert market_state("CRYPTOCURRENCY", None, 0) == "ALWAYS"
async def test_fake_source_unknown(): with pytest.raises(UnknownSymbol): await FakeSource().fetch("NOPE")
def test_quote_json_roundtrip(): ...
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: quote model, change rules, market state, fake source`.

### Task 4: Yahoo source

**Files:**
- Create: `backend/stockticker/quotes/yahoo.py`, `backend/tests/test_yahoo.py` (uses Task 0 fixtures)

**Interfaces:**
- Consumes: Task 3 model, `compute_change`, `market_state`.
- Produces:
  - `CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"`, `SEARCH_URL = "https://query2.finance.yahoo.com/v1/finance/search"`, `USER_AGENT` = a current desktop browser UA string.
  - `parse_chart(symbol: str, payload: dict, now: float) -> tuple[Quote, Series]` (pure). Mapping: price `meta.regularMarketPrice`; prev_close `meta.previousClose` else `meta.chartPreviousClose`; open = `open` of the first non-null candle with `t >= regular.start`; day high/low, volume, 52 w, currency, `instrumentType` → `quote_type`, name `longName` else `shortName` else symbol, `exchangeName`, `exchangeTimezoneName`; `delay_min` from the delay field found in Task 0 if any, else `None`; extended: in `POST` the last non-null close with `t >= regular.end` and `ext_change_pct` vs regular price; in `PRE` the last close with `t < regular.start` vs prev_close; otherwise `None`. Series points = non-null closes; period `"1d"`. Raises `UnknownSymbol` when `chart.error.code == "Not Found"` or result empty.
  - `parse_search(payload: dict) -> list[SearchHit]` — only `quoteType` in `EQUITY, ETF, CRYPTOCURRENCY, INDEX, MUTUALFUND`, max 8.
  - `class YahooSource(client: httpx.AsyncClient, clock=time.time)` implementing `QuoteSource`. `fetch` uses `range=1d&interval=5m&includePrePost=true`; for symbols whose last known `quote_type` is `CRYPTOCURRENCY` uses `range=2d&interval=15m` (first fetch of an unknown symbol that turns out crypto immediately refetches with 2d). `series(symbol, period)`: `5d→range=5d&interval=30m`, `1mo→range=1mo&interval=1d`, `1y→range=1y&interval=1d`. HTTP 429 → `RateLimited`; 404 → `UnknownSymbol`; other HTTP/network/JSON errors → `SourceError`. Timeout 15 s.
- **If Task 0 found the chart endpoint needs a crumb:** implement `YahooSource` on `yfinance` instead (pin it), keeping the same class name, signatures and error mapping; `parse_*` tests then run on `yfinance`-shaped data.

- [ ] **Step 1: Write failing tests** (fixtures from Task 0; `httpx.MockTransport` for HTTP)

```python
def test_parse_tel2(): q, s = parse_chart("TEL2-B.ST", load("chart_tel2.json"), now=FIXTURE_NOW)
    assert q.currency == "SEK" and q.quote_type == "EQUITY" and q.price > 0 and q.prev_close > 0 and s.period == "1d" and s.points
def test_parse_btc_is_crypto_24h(): q, _ = parse_chart("BTC-USD", load("chart_btc_2d.json"), now=...); assert q.market_state == "ALWAYS" and q.change_pct is not None
def test_parse_aapl_post_has_extended(): q, _ = parse_chart("AAPL", load("chart_aapl_post.json"), now=<a time inside post>); assert q.ext_price is not None
def test_invalid_symbol_raises(): with pytest.raises(UnknownSymbol): parse_chart("NOSUCH.ST", load("chart_invalid.json"), now=0)
def test_missing_fields_become_none():
    p = load("chart_tel2.json"); m = p["chart"]["result"][0]["meta"]
    for k in ("fiftyTwoWeekHigh","fiftyTwoWeekLow","regularMarketVolume","previousClose"): m.pop(k, None)
    p["chart"]["result"][0]["indicators"]["quote"][0]["open"] = [None] * 3 + p["chart"]["result"][0]["indicators"]["quote"][0]["open"][3:]
    q, _ = parse_chart("TEL2-B.ST", p, now=FIXTURE_NOW); assert q.high_52w is None and q.volume is None and q.price is not None
def test_parse_search_filters(): hits = parse_search(load("search_telia.json")); assert hits and all(h.quote_type in ALLOWED for h in hits) and len(hits) <= 8
async def test_429_maps_to_rate_limited(): ...
async def test_network_error_maps_to_source_error(): ...
async def test_first_crypto_fetch_refetches_2d(): ...  # MockTransport records two requests, second has range=2d
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: Yahoo quote source`.

### Task 5: Quote cache and poller

**Files:**
- Create: `backend/stockticker/cache.py`, `backend/stockticker/poller.py`, `backend/tests/test_cache.py`, `backend/tests/test_poller.py`

**Interfaces:**
- Consumes: `QuoteSource`, `Settings`/`elements_for`, `EventBus`, `atomic_write_json`.
- Produces:
  - `QuoteCache(path: Path)`: `quotes: dict[str, Quote]`, `series: dict[tuple[str, str], Series]`, `load() -> None` (corrupt/missing → empty, never raises), `flush() -> None` (only if `dirty`), `put_quote(q)`, `put_series(s)`.
  - `next_delay(settings: Settings, any_open: bool, failures: int, rate_limited: bool) -> float` — base = `refresh.open_s` if any_open else `refresh.closed_s`; failures > 0 → `min(base * 2**failures, 1800)`; rate_limited → `max(300, that)`.
  - `class Poller(source, get_settings: Callable[[], Settings], cache: QuoteCache, bus: EventBus, on_quote: Callable[[Stock, Quote, bool], None], clock=time.time)`: `async def tick() -> float` (one round; returns delay), `async def run() -> None` (loop with `asyncio.sleep(tick())`, flush cache every 900 s), `async def refresh_now() -> None`, `status: SourceStatus(ok: bool, error: str | None, last_ok: float | None, interval_s: float)`.
  - Per round: `fetch` each stock independently (one failing symbol records an error for that symbol only — `symbol_errors: dict[str, str]`); `any_open` = some quote's market_state in `PRE, REGULAR, POST, ALWAYS` (`ALWAYS` counts: crypto moves 24/7). Long series (`5d/1mo/1y`) refreshed only for periods used by an enabled chart element, when older than 3600 s. `on_quote(stock, quote, fresh=True)` called per new quote.
  - SSE events published: `{"type":"quotes","quotes":{symbol: Quote.to_json()}}`, `{"type":"series","series":Series.to_json()}`, `{"type":"source","ok":…,"error":…,"last_ok":…,"interval_s":…,"symbol_errors":{…}}`.
  - Error strings (Swedish, shown in UI "Om"): `RateLimited` → `"Yahoo begränsar anropen – väntar"`, `UnknownSymbol` → `"Okänd ticker"`, other → `"Ingen kontakt med Yahoo"`.

- [ ] **Step 1: Write failing tests**

```python
def test_next_delay():
    s = Settings()
    assert next_delay(s, True, 0, False) == 60 and next_delay(s, False, 0, False) == 900
    assert next_delay(s, True, 2, False) == 240 and next_delay(s, True, 10, False) == 1800
    assert next_delay(s, True, 1, True) == 300
async def test_one_bad_symbol_does_not_block_others(): ...  # FakeSource + stock "NOPE": quotes event contains TEL2-B.ST, symbol_errors has NOPE
async def test_failure_keeps_last_quote_and_marks_source_down(): ...  # fail_next=SourceError → cache still has old quote, status.ok False
async def test_long_series_only_for_used_periods(): ...  # chart period "1y" enabled → series(…,"1y") called once within 3600 s
def test_cache_corrupt_file_loads_empty(tmp_path): ...
def test_cache_flush_roundtrip(tmp_path): ...
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: quote cache and poller with backoff`.

### Task 6: Analysis tools and price limits (alerts)

**Files:**
- Create: `backend/stockticker/tools/__init__.py`, `backend/stockticker/tools/price_limit.py`, `backend/stockticker/alerts.py`, `backend/tests/test_price_limit.py`, `backend/tests/test_alerts.py`

**Interfaces:**
- Consumes: `PriceLimit`, `Stock`, `Quote`, `SettingsStore`, `EventBus`.
- Produces:
  - `check_limit(limit: PriceLimit, price: float) -> tuple[bool, PriceLimit]` — above: fires when `armed and price >= level`; below: `armed and price <= level`. On fire: `armed=False`. Re-arm only if `repeat` and price is back past `level*(1 - margin_pct/100)` (above) / `level*(1 + margin_pct/100)` (below).
  - `class Tool(Protocol)`: `name: str`; `def evaluate(self, stock: Stock, quote: Quote) -> tuple[list["AlertEvent"], Stock]`. `TOOLS: list[Tool] = [PriceLimitTool()]` — the extension point for future tools.
  - `@dataclass AlertEvent(id: str, stock_id: str, symbol: str, name: str, direction: str, level: float, price: float, at: float)`; `to_json()`.
  - `class AlertEngine(store: SettingsStore, bus: EventBus, is_night: Callable[[], bool], clock=time.time)`: `on_quote(stock: Stock, quote: Quote, fresh: bool) -> None` (ignores `fresh=False`; runs all `TOOLS`; saves settings only if a limit changed); `active: list[AlertEvent]` (shown until acked); `night_queue: list[AlertEvent]`; `ack(alert_id: str) -> None`; `release_night_queue() -> None`.
  - SSE: `{"type":"alert","alert":…}` by day; at night events go to `night_queue` and on release `{"type":"alert_summary","alerts":[…]}`; `{"type":"alerts","active":[…]}` after every ack.

- [ ] **Step 1: Write failing tests**

```python
def L(**k): return PriceLimit(id="x", direction=k.get("d","above"), level=140.0, repeat=k.get("r",False))
def test_above_fires_and_disarms(): f, l = check_limit(L(), 140.0); assert f and not l.armed
def test_below(): assert check_limit(L(d="below"), 139.9)[0]
def test_not_fired_inside(): assert not check_limit(L(), 139.99)[0]
def test_repeat_rearms_only_past_margin():
    _, l = check_limit(L(r=True), 141.0)
    assert check_limit(l, 139.5)[1].armed is False          # 139.5 > 140*0.995=139.3
    assert check_limit(l, 139.2)[1].armed is True
def test_one_shot_never_rearms(): _, l = check_limit(L(), 141.0); assert check_limit(l, 100.0)[1].armed is False
async def test_stale_quote_ignored(): ...  # on_quote(fresh=False) → no events
async def test_night_queues_then_summarises(): ...  # is_night True → no "alert" event; release_night_queue → one alert_summary with 2 alerts
async def test_fire_persists_disarm(tmp_path): ...  # store reloaded from disk shows armed False
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: analysis tool registry and price limits`.

### Task 7: Core API and live board (rows mode)

**Files:**
- Modify: `backend/stockticker/app.py`
- Create: `backend/tests/test_api_core.py`, `frontend/index.html` (full), `frontend/css/{app,board}.css`, `frontend/js/{main,api,i18n,format,layout,elements,chart,gestures}.js`, `frontend/js/views/{board,statusbar}.js`, `frontend/vendor/uplot/*`, `frontend/tests/{format,layout,elements}.test.js`

**Interfaces:**
- Consumes: Tasks 2–6.
- Produces (HTTP, JSON):
  - `GET /api/state` → `{"version", "settings", "settings_source", "quotes": {sym: Quote}, "series": [Series], "source": SourceStatus, "alerts": [AlertEvent], "night": "day"|"dim"|"off", "time_synced": bool}`
  - `PUT /api/settings` body `Settings` → 200 saved settings / 422 validation; publishes `{"type":"settings","settings":…}` and triggers `poller.refresh_now()` when stocks changed.
  - `GET /api/search?q=` → `[SearchHit]` (q < 2 chars → `[]`; source error → 502 `{"error": "<Swedish>"}`)
  - `GET /api/series/{symbol}?period=` → `Series` (from cache, fetch if missing)
  - `POST /api/alerts/{id}/ack` → 204
  - `GET /api/events` → SSE; first event `{"type":"hello","version":…}`.
  - `create_app` lifespan starts `Poller.run()` and flushes the cache on shutdown. `Deps` gets `source: QuoteSource | None` (None → Yahoo or Fake per config).
- Frontend (pure modules, tested with `node --test`):
  - `format.js`: `fmtPrice(v: number|null, decimals=2) -> string` (`"132,40"`, `null → "–"`), `fmtPct(v) -> "+1,8 %"` / `"−0,6 %"` (U+2212 minus, 1 decimal), `fmtAbs(v, decimals)`, `fmtVolume(v) -> "1,2 M"` / `"850 k"`, `fmtAgo(fetchedAt: number, now: number) -> "nyss" | "2 min sedan" | "3 h sedan"` (negative or > 7 days → `""`).
  - `layout.js`: `pages(stocks: any[], perPage: number) -> any[][]`; `gridDims(n: number) -> {cols, rows}` (1→1×1, 2→2×1, 3–4→2×2, 5–6→3×2, 7–9→3×3, 10–12→4×3, 13–16→4×4); `rowHeight(perPage: number, screenH=800, statusH=56) -> number`.
  - `elements.js`: `ELEMENTS: Record<ElementType, {label: string, render(quote, el, ctx) -> HTMLElement, options?: OptionSpec[]}>`; `isStale(quote, intervalS, now) -> boolean` (`now - fetched_at > 3*intervalS`).
  - `chart.js`: `mountChart(container, series, {limits, up}) -> {update(series, limits), destroy()}` wrapping uPlot; no axes on rows, limit lines dashed.
  - `views/board.js`: `renderBoard(root, state)` rows mode; auto page rotation every `display.page_seconds`; swipe left/right (`gestures.js`, copy from PyroTV) changes page; empty list → `t("board.empty")` = `"Inga aktier ännu – tryck på ⚙ för att lägga till"`.
  - `views/statusbar.js`: clock in `settings.timezone` (`Intl.DateTimeFormat("sv-SE", {timeZone})`), market chips per exchange (`ÖPPEN`, `STÄNGD`, `FÖRHANDEL`, `EFTERHANDEL`, `DYGNET RUNT`), `"⟳ " + fmtAgo`, Wi-Fi icon (tap → settings/wifi), gear (tap → settings), `"Tiden ej synkad"` when `time_synced` false.
  - Rows show a small `"fördröjd N min"` tag when `quote.delay_min` is set; a toast `"Inställningarna kunde inte läsas – säkerhetskopian används"` / `"… – standardinställningar används"` appears when `settings_source` is `backup` / `defaults`.
  - `main.js`: loads `/api/state`, subscribes SSE (`api.js` adapted from PyroTV), reloads the page when `hello.version` differs from the loaded version, `POST /api/health/ui` once the first board render completes (endpoint added in Task 13; ignore 404 until then).

- [ ] **Step 1: Write failing backend tests**: `test_state_shape`, `test_put_settings_validates` (rows_per_page 9 → 422), `test_put_settings_persists_and_publishes`, `test_search_short_query_empty`, `test_search_error_502`, `test_sse_hello_first`, `test_ack_removes_alert`.
- [ ] **Step 2: Write failing frontend tests**

```js
test("fmtPrice sv-SE", () => { assert.equal(fmtPrice(132.4), "132,40"); assert.equal(fmtPrice(97412, 0), "97\u00a0412"); assert.equal(fmtPrice(null), "–"); });
test("fmtPct sign", () => { assert.equal(fmtPct(1.807), "+1,8 %"); assert.equal(fmtPct(-0.6), "\u22120,6 %"); });
test("fmtAgo guards bad clocks", () => { assert.equal(fmtAgo(1000, 1000 + 120), "2 min sedan"); assert.equal(fmtAgo(5000, 1000), ""); assert.equal(fmtAgo(0, 30 * 86400), ""); });
test("gridDims", () => { assert.deepEqual(gridDims(12), {cols: 4, rows: 3}); assert.deepEqual(gridDims(16), {cols: 4, rows: 4}); });
test("pages", () => { assert.equal(pages(Array(12).fill(0), 5).length, 3); });
test("isStale", () => { assert.ok(isStale({fetched_at: 0}, 60, 181)); assert.ok(!isStale({fetched_at: 0}, 60, 179)); });
```

- [ ] **Step 3: Run** `pytest -q` and `node --test frontend/tests` → FAIL.
- [ ] **Step 4: Implement** backend routes, then frontend. Dark theme; up `#22c55e`-ish green, down red; stale rows at 50 % opacity with the "senast uppdaterad" text shown regardless of the element setting.
- [ ] **Step 5: Run** both suites → PASS. Manually: `STOCKTICKER_FAKE_SOURCE=1 STOCKTICKER_FAKE_HW=1 STOCKTICKER_DATA_DIR=./dev_data uvicorn stockticker.main:app --factory --port 8080`, open `http://127.0.0.1:8080/` at 1280×800, add stocks via `PUT /api/settings`, check 5 and 8 rows.
- [ ] **Step 6: Commit** `feat: core API and live rows board`.

### Task 8: Grid mode and alert banner

**Files:**
- Create: `frontend/js/views/grid.js`, `frontend/js/alerts.js`, `frontend/tests/alerts.test.js`
- Modify: `frontend/js/views/board.js`, `frontend/css/board.css`

**Interfaces:**
- Consumes: `gridDims`, `fmt*`, `/api/alerts/{id}/ack`, SSE `alert`, `alert_summary`, `alerts`.
- Produces:
  - `renderGrid(root, state)` — tiles: name, price, `fmtPct`; tile background green/red by `change_pct` sign, neutral when `null`; stale tiles dimmed.
  - `alerts.js`: `bannerText(alert) -> string` = `"TEL2 B över 140,00"` / `"… under …"`; `summaryText(n) -> "2 larm under natten"` (`1 larm under natten`); `showAlerts(state)` — banner stays until tapped (tap → ack), the affected row/tile blinks (CSS animation) while its alert is active.

- [ ] **Step 1: Failing tests:** `bannerText` above/below with Swedish decimals; `summaryText(1)` and `summaryText(2)`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS; manual check in fake mode with a limit just under the fake price.
- [ ] **Step 5: Commit** `feat: price-only grid mode and alert banner`.

### Task 9: Settings UI — stocks, rows/elements, display, limits

**Files:**
- Create: `frontend/js/views/settings/{index,stocks,rows,display}.js`, `frontend/css/settings.css`, `frontend/tests/settings.test.js`
- Modify: `frontend/js/main.js` (router: board ↔ settings; copy `router.js` pattern from PyroTV if useful)

**Interfaces:**
- Consumes: `GET /api/search`, `PUT /api/settings`, `keyboard.js`, `ELEMENTS`.
- Produces (pure helpers in `settings/rows.js` / `stocks.js`, tested):
  - `addStock(settings, hit: SearchHit) -> settings` (new `id` via `crypto.randomUUID()`, `elements: null`; refuses past 16 with `t("stocks.full")` = `"Max 16 aktier"`; refuses duplicate symbol).
  - `moveStock(settings, from, to)`, `removeStock(settings, id)`.
  - `toggleElement(elements, type)`, `moveElement(elements, from, to)`, `setOption(elements, type, key, value)`.
  - `copyToAll(settings, stockId) -> settings` (every stock gets a deep copy of that stock's effective elements).
  - `saveAsTemplate(settings, stockId)`.
  - `addLimit(stock, {direction, level, repeat}) -> stock`, `removeLimit(stock, id)`; level parsed from Swedish input (`"140,5"` → `140.5`), invalid → error text `"Ogiltigt pris"`.
- Screens: settings home (big tiles: Aktier, Rader och element, Visning, Wifi, System, Uppdatering, Klar); stock list with drag handles, "Lägg till" opens search with the on-screen keyboard (debounced 400 ms), result list → tap adds; per-stock editor: elements list with on/off switches, drag to reorder, option chips, "Använd för alla rader", "Spara som standard", price limits list; Display: rows/grid toggle, rows per page 1–8 stepper, page interval. Every change is sent with `PUT /api/settings` when the user taps "Spara" on that screen (no write per tap).

- [ ] **Step 1: Failing tests** for every pure helper above (including 17th stock refused, duplicate refused, `copyToAll` deep-copies, Swedish decimal parsing).
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS; manual pass on 1280×800 with touch emulation.
- [ ] **Step 5: Commit** `feat: touchscreen settings for stocks, elements, display and limits`.

### Task 10: Clock, timezone, night mode, display power

**Files:**
- Create: `backend/stockticker/{clock,night,display}.py`, `backend/tests/test_clock.py`, `test_night.py`, `test_display.py`, `frontend/js/views/settings/system.js` (timezone, night, refresh interval parts)
- Modify: `backend/stockticker/app.py` (`POST /api/display/wake`, start `NightController`), `frontend/js/main.js` (dim overlay, tap → wake)

**Interfaces:**
- Consumes: `Settings.night/timezone`, `AlertEngine.release_night_queue`, spike `## Display power`.
- Produces:
  - `async def time_synced(run=run_cmd) -> bool` — `timedatectl show -p NTPSynchronized --value` == `"yes"`; fake hw → `True`.
  - `in_night(night: Night, local: datetime) -> bool` — every time belongs to the night of an **evening date** E: `E = local.date()` if `local.hour >= 12` else `local.date() - 1 day`. Evenings Friday and Saturday use `weekend`, all others `weekday`. For evening E the window starts at `E + start` if `start >= 12:00`, else at `E+1 + start`, and ends at `E+1 + end`. `start == end` → never. (So Thursday night 23:00–07:00 ends Friday 07:00 on the weekday window; Friday night uses the weekend window.)
  - `class SwayDisplay(output: str, run=run_cmd)`: `set_power(on: bool) -> bool` (`swaymsg output <output> power on|off`); `class FakeDisplay` records calls.
  - `class NightController(get_settings, display, alerts: AlertEngine, synced: Callable[[], Awaitable[bool]], bus, clock=time.time)`: `state: Literal["day","dim","off"]`; `async def evaluate() -> None` (every 30 s); `wake() -> None` keeps `"day"` for `WAKE_SECONDS = 300`; when going night→day calls `alerts.release_night_queue()`; when not synced or `night.enabled` false → always `"day"`. Publishes `{"type":"night","state":…}`. `"dim"` = frontend overlay `rgba(0,0,0,.75)`; `"off"` = `set_power(False)`.
  - If the spike found touches are not delivered while the output is off: add `TouchWaker` in `display.py` that reads `/dev/input/event*` (stdlib, like `touch-calibrate.py`) and calls `wake()` on `BTN_TOUCH`.
  - `POST /api/display/wake` → 204.

- [ ] **Step 1: Failing tests**

```python
W = NightWindow
N = Night(enabled=True, weekday=W(start="23:00", end="07:00"), weekend=W(start="01:00", end="09:00"))
def at(s): return datetime.fromisoformat(s)
def test_weekday_crossing_midnight(): assert in_night(N, at("2026-12-22T23:30")) and in_night(N, at("2026-12-23T06:59")) and not in_night(N, at("2026-12-23T07:00"))
def test_friday_night_uses_weekend(): assert not in_night(N, at("2026-12-25T23:30")) and in_night(N, at("2026-12-26T08:00"))  # Fri 25th evening: weekend window Sat 01:00–09:00
def test_thursday_night_is_weekday(): assert in_night(N, at("2026-12-25T06:30")) and not in_night(N, at("2026-12-25T08:00"))  # Thu 24th evening: 23:00–07:00
def test_equal_start_end_never(): assert not in_night(Night(enabled=True, weekday=W(start="22:00", end="22:00")), at("2026-12-22T22:30"))
async def test_unsynced_clock_never_night(): ...  # synced False → state "day", display never powered off
async def test_wake_holds_day_for_300s(): ...
async def test_night_to_day_releases_queue(): ...
async def test_off_powers_display(): ...  # FakeDisplay.calls == [False] then [True] on wake
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement** backend, then settings UI (timezone list from `Intl.supportedValuesOf("timeZone")` with Europe/Stockholm first; night on/off, dim/off, weekday + weekend times; refresh intervals open/closed).
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: timezone, time sync, night mode and display power`.

### Task 11: Wi-Fi backend

**Files:**
- Create: `backend/stockticker/wifi.py`, `backend/stockticker/portal.py`, `backend/tests/test_wifi.py`, `backend/tests/test_portal.py`
- Modify: `backend/stockticker/app.py`

**Interfaces:**
- Consumes: spike `## NM profiles on /data`, `## Portal window`.
- Produces:
  - `parse_terse(line: str) -> list[str]` — splits nmcli `-t` output on unescaped `:` and unescapes `\:` and `\\`.
  - `@dataclass Network(ssid: str, signal: int, security: str, in_use: bool)`; `@dataclass Saved(name: str, uuid: str, priority: int, active: bool)`; `@dataclass WifiStatus(ssid: str | None, signal: int | None, ip: str | None, connectivity: Literal["full","portal","limited","none","unknown"])`.
  - `class WifiError(Exception)` with `code: Literal["wrong_password","not_found","timeout","no_permission","failed"]`; `map_nmcli_error(stderr: str, returncode: int) -> str` (`"Secrets were required"`/`"802-1x"` auth failure → `wrong_password`; `"No network with SSID"` → `not_found`; `"Not authorized"` → `no_permission`; timeout → `timeout`).
  - `class Wifi(run: Callable[[list[str], float], CmdResult])` — `CmdResult(returncode: int, stdout: str, stderr: str)`; methods: `scan() -> list[Network]` (`nmcli -t -f IN-USE,SSID,SIGNAL,SECURITY device wifi list --rescan yes`; dedupe by SSID keeping strongest; hide empty SSIDs; sort by signal), `saved() -> list[Saved]`, `status() -> WifiStatus`, `connect_psk(ssid, password: str | None, hidden: bool = False)`, `connect_enterprise(ssid, identity, password, eap: Literal["peap","ttls"])` (`peap` → phase2 `mschapv2`, `ttls` → `pap`), `activate(uuid)`, `forget(uuid)`, `set_priority(uuid, priority: int)`, `set_country(cc: str)` (`sudo -n /usr/sbin/iw reg set <CC>`, `cc` must match `^[A-Z]{2}$`). Timeout 45 s for connect, 20 s otherwise. Passwords never appear in logs or exceptions.
  - `class PortalWindow(run_bg: Callable[[list[str]], Process])`: `open(url: str = "http://neverssl.com") -> None` starts Chromium `--app=<url>` with the app_id/flags recorded in the spike, plus `wvkbd-mobintl` if the spike says it works; `close() -> None` terminates both; `is_open: bool`.
  - Routes: `GET /api/wifi` → `{"status", "saved"}`; `POST /api/wifi/scan` → `[Network]`; `POST /api/wifi/connect` `{ssid, password?, hidden?, enterprise?: {identity, password, eap}}` → `WifiStatus` or 400 `{"code": …}`; `POST /api/wifi/{uuid}/activate`; `DELETE /api/wifi/{uuid}`; `PUT /api/wifi/{uuid}/priority {priority}`; `PUT /api/wifi/country {cc}` (also saved to settings and re-applied at startup); `POST /api/wifi/portal/open`; `POST /api/wifi/portal/close`. A background check every 60 s publishes `{"type":"wifi","status":…}`.

- [ ] **Step 1: Failing tests** (fake `run` returning canned nmcli output)

```python
def test_parse_terse_escapes(): assert parse_terse(r"*:Kafé\: Gäst:72:WPA2") == ["*", "Kafé: Gäst", "72", "WPA2"]
def test_parse_terse_backslash(): assert parse_terse(r" :a\\b:10:") == [" ", "a\\b", "10", ""]
def test_scan_dedupes_and_sorts(): ...
def test_connect_passes_args_as_list_with_specials():
    calls = []; w = Wifi(fake(calls)); w.connect_psk('Hotel "Gäst" 5G', "p@ss:w;rd\\ 😀")
    assert calls[0][0][:4] == ["nmcli", "device", "wifi", "connect"] and 'Hotel "Gäst" 5G' in calls[0][0] and "p@ss:w;rd\\ 😀" in calls[0][0]
def test_hidden_adds_flag(): ...
def test_wrong_password_maps(): with pytest.raises(WifiError) as e: Wifi(fails("Error: Connection activation failed: Secrets were required, but not provided.")).connect_psk("x", "y"); assert e.value.code == "wrong_password"
def test_password_not_in_error_text(): ...
def test_enterprise_peap_args(): ...  # contains "802-1x.eap", "peap", "802-1x.phase2-auth", "mschapv2"
def test_country_validated(): with pytest.raises(ValueError): Wifi(fake([])).set_country("se; reboot")
def test_status_portal(): ...  # connectivity check prints "portal" → status.connectivity == "portal"
def test_portal_open_close(): ...
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: Wi-Fi backend with captive portal support`.

### Task 12: Wi-Fi settings screen

**Files:**
- Create: `frontend/js/views/settings/wifi.js`, `frontend/tests/wifi.test.js`
- Modify: `frontend/js/views/statusbar.js` (icon state), `frontend/js/main.js` (portal bar)

**Interfaces:**
- Consumes: Task 11 routes and `wifi` SSE.
- Produces:
  - `wifiErrorText(code) -> string`: `wrong_password → "Fel lösenord"`, `not_found → "Nätverket hittades inte"`, `timeout → "Det tog för lång tid – försök igen"`, `no_permission → "Saknar behörighet (kontakta installationen)"`, `failed → "Det gick inte att ansluta"`.
  - `signalBars(signal: number) -> 0|1|2|3|4` (0 <20, 1 <40, 2 <60, 3 <80, 4 ≥80).
  - Screen: current connection (name, signal, IP, connectivity in words: `"Ansluten"`, `"Inloggning krävs"`, `"Ingen internetanslutning"`); "Sök nätverk" list (lock icon, bars); tap → password field with on-screen keyboard and "Visa lösenord"; "Företagsnät" toggle reveals identity + EAP choice (PEAP/TTLS); "Lägg till dolt nätverk"; saved networks list with "Anslut", "Glöm", up/down priority; Wi-Fi country picker (`SE` default). When connectivity is `portal`: a banner `"Det här nätverket kräver inloggning"` with button `"Logga in på nätverket"` → `POST /api/wifi/portal/open` and the kiosk shows an 80 px top bar `"Klar"` (→ `portal/close`) while the portal window is open.
  - Status bar Wi-Fi icon: bars when full, `!` when portal/limited, crossed when none.

- [ ] **Step 1: Failing tests** for `wifiErrorText` (all five codes) and `signalBars` edges (19, 20, 79, 80).
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: Wi-Fi settings screen with hotel login flow`.

### Task 13: In-app update check, install request, health

**Files:**
- Create: `backend/stockticker/updates.py`, `backend/stockticker/system.py`, `backend/tests/test_updates.py`, `backend/tests/test_system.py`, `frontend/js/views/settings/update.js`, `frontend/js/views/calibrate.js`, `frontend/tests/update.test.js`
- Modify: `backend/stockticker/app.py`, `frontend/js/views/settings/system.js` (Om + Kalibrera)
- (`touch-calibrate.py --progress` itself is added in Task 15; tests here use a fake script that prints the JSON lines.)

**Interfaces:**
- Consumes: `Config.repo/update_dir/run_dir/version`.
- Produces:
  - `parse_version(tag: str) -> tuple[int, int, int] | None` (`"v1.2.3"`/`"1.2.3"`; anything else `None`).
  - `@dataclass Release(version: str, notes: str, published_at: str)`; `async def latest_release(client: httpx.AsyncClient, repo: str) -> Release | None` (`GET https://api.github.com/repos/{repo}/releases/latest`, `Accept: application/vnd.github+json`; 404 → `None`; non-semver tag → `None`).
  - `class UpdateManager(config, client, run=run_cmd, bus)`: `async def check() -> {"current", "latest", "available": bool, "notes"}`; `request_install(version: str) -> None` (writes `update_dir/request.json` `{"version": …}` atomically, then `systemctl start --no-block stockticker-updater.service`); `status() -> dict` from `update_dir/status.json` (missing → `{"state":"idle"}`); while state not in `idle, done, failed, rolled_back` it polls every 2 s and publishes `{"type":"update", …}`.
  - `mark_ui_healthy(version: str) -> None` writes `run_dir/"healthy"` with the version string (directory created by systemd `RuntimeDirectory=`).
  - Routes: `GET /api/update/check`, `POST /api/update/install {version}` (refuses if not `available` → 409), `GET /api/update/status`, `POST /api/health/ui {version}` (204; writes healthy only if `version == config.version`).
  - `system.py`: `about() -> {"version", "ip", "data_free_mb", "data_total_mb", "source": SourceStatus}`; `class Calibrator(script: Path, run_bg)`: `start() -> None` runs `python3 <script> --progress` and turns its JSON lines (`{"corner": 0..3}`, `{"done": true}`, `{"error": "…"}`) into SSE `{"type":"calibrate", …}`; `cancel()`. Routes `GET /api/system/about`, `POST /api/system/calibrate`, `POST /api/system/calibrate/cancel`.
  - Frontend `update.js`: state texts `idle → ""`, `downloading → "Laddar ner…"`, `verifying → "Kontrollerar signatur…"`, `installing → "Installerar…"`, `switching → "Startar om…"`, `waiting_health → "Startar ny version…"`, `done → "Klar – version X"`, `rolled_back → "Den nya versionen startade inte. Gick tillbaka till X."`, `failed → "Uppdateringen misslyckades: <message>"`; buttons "Sök efter uppdatering" / "Installera vX" with release notes shown. `calibrate.js`: full-screen view with a target in the current corner and `"Tryck mitt på krysset"`, an "Avbryt" button in the centre only.

- [ ] **Step 1: Failing tests**

```python
@pytest.mark.parametrize("t,v", [("v1.2.3",(1,2,3)),("1.10.0",(1,10,0)),("v1.2",None),("nightly",None)])
def test_parse_version(t, v): assert parse_version(t) == v
async def test_check_available(): ...  # MockTransport tag v0.2.0, current 0.1.0 → available True
async def test_check_same_or_older_not_available(): ...
async def test_check_offline_returns_error_not_crash(): ...  # → {"available": False, "error": "Ingen kontakt med GitHub"}
async def test_request_install_writes_request_and_starts_unit(tmp_path): ...  # run called with ["systemctl","start","--no-block","stockticker-updater.service"]
async def test_install_refused_when_not_available(): ...  # 409
async def test_health_ui_only_for_own_version(tmp_path): ...
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS (`node --test` for the state-text map too).
- [ ] **Step 5: Commit** `feat: in-app update check, health report, calibration and about`.

### Task 14: Updater (root side) and release tooling

**Files:**
- Create: `updater/pyproject.toml`, `updater/stockticker_updater/{__init__,versions,sign,layout,release,status,main}.py`, `updater/tests/test_{sign,layout,release,main}.py`, `tools/release/keygen.py`, `tools/release/make_release.py`, `deploy/release-key.pub` (generated in Step 6)

**Interfaces:**
- Consumes: release asset names and `release.json` from Global Constraints; health file contract from Task 13 (`/run/stockticker/healthy` contains the version).
- Produces (package is independent of `stockticker`; it duplicates `parse_version` on purpose so a broken app release can never break the updater):
  - `sign.verify(pubkey_b64: str, data: bytes, sig: bytes) -> bool` (Ed25519, raw 32-byte public key, base64 in the key file).
  - `layout.AppLayout(root: Path = Path("/data/app"))`: `releases`, `current` (symlink), `pending_file`; `active_version() -> str | None`; `switch_to(version) -> None` (symlink `current.tmp` → `releases/<v>`, `os.replace` onto `current`, fsync dir); `cleanup_partials() -> None` (remove `releases/*.partial`); `prune(keep: int = 2) -> None` (never removes current or the version named in `pending.json`).
  - `release.fetch(repo, version, http_get) -> tuple[bytes, bytes]` from `https://github.com/{repo}/releases/download/v{version}/stockticker-{version}.tar.gz` and `.sig`; `release.unpack(tar: bytes, dest: Path) -> None` (`tarfile` `filter="data"`, rejects absolute and `..` paths); `release.read_manifest(dir) -> {"version": str, "deploy_level": int}` (`VERSION` + `release.json`); `release.build_venv(dir, run, pip_cache: Path) -> None` (`python3 -m venv dir/venv`, `dir/venv/bin/pip install --require-hashes -r dir/requirements.lock --cache-dir <pip_cache>`, `dir/venv/bin/pip install --no-deps dir/backend`).
  - `status.write(update_dir: Path, state: str, version: str | None = None, message: str = "") -> None` (atomic).
  - `main.install(cfg, deps) -> int`: read `request.json` → `downloading` → `verifying` (bad signature → `failed`, nothing on disk changed except `.partial` removal) → manifest `deploy_level` > `/etc/stockticker/deploy-level` → `failed` with `"Kräver systemuppdatering via SSH"` → `installing` into `releases/<v>.partial`, build venv, rename to `releases/<v>` → write `pending.json` `{"new", "previous", "started": <epoch>}` → `switching` (`switch_to(new)`, `systemctl restart stockticker.service`) → `waiting_health` (poll `run_dir/healthy` == new for 60 s) → ok: remove pending, `prune(2)`, `done`; else `switch_to(previous)`, restart, delete `releases/<new>`, `rolled_back`.
  - `main.verify_pending(cfg, deps) -> int` (boot): no pending → 0; `current == new` → wait 90 s for health, ok → clear, else roll back as above; `current == previous` (power cut before switch) → clear pending, remove the half-installed release.
  - `main.install_local(cfg, deps, source: Path) -> int` (used by `install.sh`): copies a checkout's `VERSION`, `release.json`, `requirements.lock`, `backend/`, `frontend/` into `releases/<v>`, builds venv, switches; no signature (trusted local source).
  - CLI: `python3 -m stockticker_updater install | verify-pending | install-local --source <dir>`; config from `/etc/stockticker.env` (`STOCKTICKER_REPO`) and constants `KEY_FILE=/etc/stockticker/release-key.pub`, `DEPLOY_LEVEL_FILE=/etc/stockticker/deploy-level`, `UPDATE_DIR=/data/update`, `RUN_DIR=/run/stockticker`.
  - `tools/release/keygen.py --out <private key path outside the repo>`: writes the private key (0600) and prints/writes `deploy/release-key.pub`.
  - `tools/release/make_release.py --key <path>`: refuses if the git tree is dirty or `VERSION` already has a tag; regenerates `requirements.lock` (`uv pip compile backend/pyproject.toml --generate-hashes --python-version 3.11 --python-platform aarch64-unknown-linux-gnu -o requirements.lock`) and refuses if it changed but is uncommitted; builds `dist/stockticker-<v>.tar.gz` from `git archive HEAD` (top-level `VERSION release.json requirements.lock backend frontend`), signs it, then runs `gh release create v<v> dist/… --title v<v> --notes-file <file>` (or prints the command when `--dry-run`).

- [ ] **Step 1: Failing tests** (all with tmp dirs and fakes for HTTP, `systemctl`, sleeping and the health file)

```python
def test_verify_rejects_tampered(): pub, sign = keypair(); d = b"abc"; s = sign(d); assert verify(pub, d, s) and not verify(pub, d + b"x", s)
def test_switch_is_atomic_and_points_to_release(tmp_path): ...
def test_unpack_rejects_traversal(tmp_path): ...  # member "../evil" → ValueError, dest untouched
def test_bad_signature_changes_nothing(tmp_path): ...  # current unchanged, status "failed", no releases/<v>
def test_download_error_mid_way(tmp_path): ...  # http_get raises on .sig → failed, current unchanged
def test_deploy_level_too_high(tmp_path): ...
def test_healthy_update_prunes_to_two(tmp_path): ...  # releases 0.1.0,0.2.0,0.3.0 → after 0.3.0 healthy: 0.2.0 + 0.3.0 remain
def test_unhealthy_update_rolls_back(tmp_path): ...  # health never written → current == previous, releases/<new> removed, status rolled_back, restart called twice
def test_verify_pending_after_power_cut_after_switch(tmp_path): ...  # pending new==current, health appears → pending cleared
def test_verify_pending_after_power_cut_after_switch_unhealthy(tmp_path): ...  # → rolled back
def test_verify_pending_power_cut_before_switch(tmp_path): ...  # current==previous → pending cleared, new dir removed
def test_partials_cleaned(tmp_path): ...
```

- [ ] **Step 2: Run** `cd updater && pytest -q` → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Generate the release key** with the owner on their PC: `python tools/release/keygen.py --out %USERPROFILE%\.stockticker\release-key` (the private key never enters the repo); commit `deploy/release-key.pub`.
- [ ] **Step 6: Commit** `feat: signed-release updater with rollback, release tooling`.

### Task 15: Deployment (installer, units, kiosk, security)

**Files:**
- Create (copy from PyroTV and adapt): `deploy/install.sh`, `deploy/overlay.sh`, `deploy/kiosk.sh`, `deploy/offline.html`, `deploy/sway.conf`, `deploy/touch-calibrate.py`
- Create: `deploy/stockticker.service`, `deploy/stockticker-updater.service`, `deploy/stockticker-updater-verify.service`, `deploy/50-stockticker.rules`, `deploy/stockticker.sudoers`, `deploy/nm-connectivity.conf`, `deploy/sshd-keyonly.conf`, `deploy/stockticker.env.example`, `deploy/README.md`, `backend/tests/test_deploy.py`

**Interfaces:**
- Consumes: everything above; spike results for portal rules, NM bind mount and display power.
- Produces the on-device layout:
  - User `stockticker` (groups `video, render, input, netdev`), autologin tty1 → sway → `kiosk.sh` → Chromium `--kiosk http://127.0.0.1:8080/`; `loginctl enable-linger`.
  - `stockticker.service`: `User=stockticker`, `EnvironmentFile=/etc/stockticker.env`, `RuntimeDirectory=stockticker`, `WorkingDirectory=/data/app/current`, `ExecStart=/data/app/current/venv/bin/uvicorn stockticker.main:app --factory --host 127.0.0.1 --port 8080 --no-server-header --no-access-log --timeout-graceful-shutdown 3`, `Restart=always`, `RestartSec=2`. Env file sets `SWAYSOCK`/`XDG_RUNTIME_DIR`/`WAYLAND_DISPLAY` as PyroTV does, `STOCKTICKER_REPO`, `STOCKTICKER_STATIC=/data/app/current/frontend`.
  - `stockticker-updater.service`: `Type=oneshot`, root, `ExecStart=/usr/bin/python3 -m stockticker_updater install` with `PYTHONPATH=/opt/stockticker-updater`. `stockticker-updater-verify.service`: oneshot at boot, `After=stockticker.service`, `ExecStart=… verify-pending`.
  - Read-only root contents: `/opt/stockticker-updater/` (updater package), `/opt/stockticker/deploy/` (scripts incl. `touch-calibrate.py`), `/etc/stockticker/release-key.pub`, `/etc/stockticker/deploy-level` = `1`.
  - `/data` layout: `app/releases/`, `app/current`, `app/pip-cache/`, `update/`, `cache/`, `network/system-connections/` (root 0700), `settings.json`, `touch-calibration.conf`.
  - fstab bind line for NM profiles exactly as validated in the spike; `nm-connectivity.conf` → `/etc/NetworkManager/conf.d/`.
  - `50-stockticker.rules` (polkit): user `stockticker` may use `org.freedesktop.NetworkManager.*` actions needed for wifi (copy PyroTV `00-pyrotv-nm.rules` scope and extend to connection add/modify/delete) and `org.freedesktop.systemd1.manage-units` **only** for unit `stockticker-updater.service` with verb `start`.
  - `stockticker.sudoers` → `/etc/sudoers.d/stockticker` (0440, `visudo -c` checked): `stockticker ALL=(root) NOPASSWD: /usr/sbin/iw reg set [A-Z][A-Z]`.
  - `sshd-keyonly.conf` → `/etc/ssh/sshd_config.d/10-stockticker.conf`: `PasswordAuthentication no`, `KbdInteractiveAuthentication no`; installer copies the invoking sudo user's `~/.ssh/authorized_keys` check and **refuses this step** (warning, leaves passwords on) if that user has no authorized key.
  - `sway.conf`: kiosk output `HDMI-A-1` 1280×800, `include /data/touch-calibration*.conf`, portal window rules from the spike, no titlebars.
  - `touch-calibrate.py`: PyroTV's tool + `--progress` (JSON lines on stdout per corner tapped, `{"done": true}` / `{"error": …}`).
  - `install.sh`: PyroTV's structure and safety (Bookworm check, `--dry-run`, `--yes`, `--dev`, data partition creation, `YES` confirmation, overlay enabled last) minus mpv/ffmpeg/PipeWire/hotspot/USB; packages `sway chromium(-browser) wvkbd network-manager python3-venv python3-cryptography rsync parted e2fsprogs zram-tools overlayroot fonts-dejavu-core`; installs the updater, keys, units, polkit, sudoers, sshd drop-in, NM config, then runs `python3 -m stockticker_updater install-local --source <checkout>`.
  - `deploy/README.md`: install from scratch (PyroTV's steps 1–8 adapted), how to make a release (`make_release.py`), OS-level changes (`overlay.sh disable` → reboot → re-run `install.sh` → `overlay.sh enable` → reboot), and the verify checklist from Task 16.
- [ ] **Step 1: Failing static tests** in `backend/tests/test_deploy.py` (as PyroTV's `test_deploy.py` does): service binds `127.0.0.1` not `0.0.0.0`; polkit rule mentions `stockticker-updater.service` and `start` and no other unit; sudoers line matches exactly; sshd drop-in has `PasswordAuthentication no`; `install.sh` contains `bookworm` check and calls `install-local`; `bash -n` passes on every `*.sh` (skip on Windows if no bash).
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement** by copying and trimming PyroTV files. **Step 4: Run** → PASS; `sudo ./deploy/install.sh --dry-run` on the Pi shows the plan without errors.
- [ ] **Step 5: Commit** `feat: Pi deployment with read-only root, updater units and key-only SSH`.

### Task 16: End-to-end smoke test (PC)

**Files:**
- Create: `e2e/package.json`, `e2e/playwright.config.ts`, `e2e/run_server.py`, `e2e/smoke.spec.ts` (structure copied from PyroTV `e2e/`)

**Interfaces:**
- Consumes: backend with `STOCKTICKER_FAKE_SOURCE=1`, `STOCKTICKER_FAKE_HW=1`, tmp data dir; Wi-Fi via a fake runner injected through `Deps`.
- [ ] **Step 1: Write the test** at viewport 1280×800: empty board shows `"Inga aktier ännu"`; gear → Aktier → Lägg till → type `tel` with the on-screen keyboard → tap `TEL2-B.ST` → Spara → board shows a row with a price and `%`; switch to grid → tile visible; set rows per page 8 → row height < 110 px; add limit below the fake price → banner appears → tap → gone; reload page → settings persisted.
- [ ] **Step 2: Run** `cd e2e && npx playwright test` → FAIL first (before any fix needed), then PASS.
- [ ] **Step 3: Commit** `test: e2e smoke test of board, settings, grid and alerts`.

### Task 17: Install on the Pi, acceptance test, first signed release

**Files:**
- Modify: `deploy/README.md` (results), `docs/spike-results.md` (anything new)

- [ ] **Step 1: Fresh install** on the spike SD card (re-flash Bookworm Legacy, follow `deploy/README.md`): `sudo ./deploy/install.sh --yes`, reboot. Verify over SSH: `findmnt -no FSTYPE /` = `overlay`; `findmnt -no FSTYPE /data` = `ext4`; `readlink /data/app/current` → `releases/0.1.0`; `curl -s 127.0.0.1:8080/api/health`; `ss -ltn` shows `127.0.0.1:8080` only; `ssh -o PreferredAuthentications=password` is refused.
- [ ] **Step 2: Owner checkpoint (hands on):** touchscreen shows the board; calibrate from Settings → System; add 5 stocks incl. `TEL2-B.ST`, `BTC-USD`, `AAPL`; 8 rows; grid; a limit fires and acks.
- [ ] **Step 3: Wi-Fi checkpoint:** connect to the owner's network from the screen, then to the owner's phone hotspot, reboot → reconnects to the best saved one; forget one; wrong password shows "Fel lösenord". If a captive-portal network is available (or simulate one with a phone/laptop hotspot + portal), the login flow works with the on-screen keyboard.
- [ ] **Step 4: Power-cut checkpoint:** owner pulls power 5 times — while idle, while saving settings, while connecting Wi-Fi. Every boot comes back to the board with settings intact.
- [ ] **Step 5: Night checkpoint:** set a night window 2 minutes ahead → screen turns off (or dims); tap wakes it; queued alert summary shows after the window.
- [ ] **Step 6: First signed release:** bump `VERSION` to `0.1.1` (a visible change, e.g. version in "Om"), commit, `python tools/release/make_release.py --key …`. On the Pi: Settings → Uppdatering → "Sök efter uppdatering" shows v0.1.1 → Installera → board returns on 0.1.1. Then publish a deliberately broken `0.1.2` (backend raises at start) → the device returns to 0.1.1 with the "startade inte" message. Owner pulls power during `waiting_health` of a further good release once → device boots on a working version.
- [ ] **Step 7: Delete the broken 0.1.2 release** from GitHub (ask the owner first), update `deploy/README.md` with anything learned, commit `docs: acceptance results`.
