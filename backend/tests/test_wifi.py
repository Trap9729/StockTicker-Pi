from __future__ import annotations

import asyncio
import dataclasses
import logging
import threading

import httpx
import pytest

from stockticker import app as app_module
from stockticker.app import Deps, create_app
from stockticker.display import FakeDisplay
from stockticker.proc import CmdResult
from stockticker.quotes.fake import FakeSource
from stockticker.settings import Settings, preserve_backend_state
from stockticker.wifi import (
    FakeWifi,
    Network,
    Saved,
    Wifi,
    WifiError,
    WifiStatus,
    map_nmcli_error,
    parse_terse,
)

# A password that contains the SSID: it must never come back out.
SECRET = "Hotell Gäst: hunter2"
UUID_A = "11111111-1111-1111-1111-111111111111"
UUID_B = "22222222-2222-2222-2222-222222222222"

SAVED_FIELDS = "NAME,UUID,TYPE,AUTOCONNECT-PRIORITY,ACTIVE"


def fake(calls: list, replies: dict[str, object] | None = None):
    """A `run` that records (args, timeout). `replies` maps a substring of the joined command
    to stdout (str) or a CmdResult; everything else succeeds with no output."""

    def run(args: list[str], timeout: float) -> CmdResult:
        calls.append((list(args), timeout))
        joined = " ".join(args)
        for needle, reply in (replies or {}).items():
            if needle in joined:
                return reply if isinstance(reply, CmdResult) else CmdResult(0, str(reply), "")
        return CmdResult(0, "", "")

    return run


def err(stderr: str, returncode: int = 4) -> CmdResult:
    return CmdResult(returncode, "", stderr)


def fails(stderr: str, returncode: int = 4):
    return lambda args, timeout: err(stderr, returncode)


def connect_call(calls: list) -> tuple[list[str], float]:
    return next(c for c in calls if "connect" in c[0])


def deleted(calls: list) -> list[str]:
    return [args[-1] for args, _ in calls if "delete" in args]


def profile(name: str, uuid: str, active: str = "no") -> str:
    return f"{name}:{uuid}:802-11-wireless:0:{active}\n"


def connecting(calls: list, before: str, after: str, failure: str = "Secrets were required"):
    """A `run` whose connect fails, and whose profile list is `after` from then on."""
    state = {"tried": False}

    def run(args: list[str], timeout: float) -> CmdResult:
        calls.append((list(args), timeout))
        if "connect" in args or "up" in args:
            state["tried"] = True
            return err(failure)
        if SAVED_FIELDS in args:
            return CmdResult(0, after if state["tried"] else before, "")
        return CmdResult(0, "", "")

    return run


# --- parsing ---------------------------------------------------------------------------------


def test_parse_terse_escapes():
    assert parse_terse(r"*:Kafé\: Gäst:72:WPA2") == ["*", "Kafé: Gäst", "72", "WPA2"]


def test_parse_terse_backslash():
    assert parse_terse(r" :a\\b:10:") == [" ", "a\\b", "10", ""]


@pytest.mark.parametrize(
    ("stderr", "code", "expected"),
    [
        ("Error: Connection activation failed: Secrets were required, but not provided.", 4, "wrong_password"),
        ("Error: Connection activation failed: (7) 802.1X supplicant took too long to authenticate.", 4, "wrong_password"),
        ("Error: 802-1x authentication failed", 4, "wrong_password"),
        ("Error: 802-11-wireless-security.psk: property is invalid.", 1, "wrong_password"),
        ("Error: No network with SSID 'x' found.", 10, "not_found"),
        ("Error: unknown connection 'abc'.", 10, "not_found"),
        ("Error: Failed to add/activate new connection: Not authorized to control networking.", 4, "no_permission"),
        ("sudo: a password is required", 1, "no_permission"),
        ("timeout", 124, "timeout"),
        ("Error: Timeout expired (45 seconds)", 3, "timeout"),
        ("Error: 802-1x.phase2-auth: property is invalid.", 1, "failed"),
        ("something else", 1, "failed"),
    ],
)
def test_map_nmcli_error(stderr, code, expected):
    assert map_nmcli_error(stderr, code) == expected


# --- reading ---------------------------------------------------------------------------------


def test_scan_dedupes_and_sorts():
    out = "\n".join(
        [
            r" :Grannen:40:WPA2",
            r" :Kafé\: Gäst:30:WPA2",
            r"*:Kafé\: Gäst:20:WPA2",
            r" :Kafé\: Gäst:81:WPA2",
            r" ::90:WPA2",  # hidden network: no SSID
            r" :Öppet:55:",
            "garbage",
            "",
        ]
    )
    calls: list = []
    nets = Wifi(fake(calls, {"wifi list": out})).scan()
    assert nets == [
        Network("Kafé: Gäst", 81, "WPA2", True),
        Network("Öppet", 55, "", False),
        Network("Grannen", 40, "WPA2", False),
    ]
    assert calls == [
        (["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "device", "wifi", "list", "--rescan", "yes"], 20.0)
    ]


def test_scan_failure_raises():
    with pytest.raises(WifiError) as e:
        Wifi(fails("Error: Not authorized")).scan()
    assert e.value.code == "no_permission"


def test_saved_keeps_wifi_only_highest_priority_first():
    out = "\n".join(
        [
            f"Hemma:{UUID_A}:802-11-wireless:0:no",
            f"Wired connection 1:{UUID_B}:802-3-ethernet:0:yes",
            f"Jobbet\\: 5G:{UUID_B}:802-11-wireless:10:yes",
        ]
    )
    calls: list = []
    assert Wifi(fake(calls, {SAVED_FIELDS: out})).saved() == [
        Saved("Jobbet: 5G", UUID_B, 10, True),
        Saved("Hemma", UUID_A, 0, False),
    ]
    assert calls[0][0] == ["nmcli", "-t", "-f", SAVED_FIELDS, "connection", "show"]


def _status_replies(connectivity: str = "full") -> dict:
    return {
        "connectivity check": connectivity + "\n",
        "DEVICE,TYPE": "eth0:ethernet\nwlp2s0:wifi\nlo:loopback\n",
        "IP4.ADDRESS": "IP4.ADDRESS[1]:192.168.1.23/24\nIP4.ADDRESS[2]:10.0.0.2/8\n",
        "wifi list": " :Annan:90:WPA2\n*:Hemma:64:WPA2\n",
    }


def test_status_portal():
    calls: list = []
    status = Wifi(fake(calls, _status_replies("portal"))).status()
    assert status == WifiStatus("Hemma", 64, "192.168.1.23", "portal")
    args = [c[0] for c in calls]
    assert ["nmcli", "networking", "connectivity", "check"] in args
    assert ["nmcli", "-t", "-f", "IP4.ADDRESS", "device", "show", "wlp2s0"] in args
    assert ["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "device", "wifi", "list", "--rescan", "no"] in args


@pytest.mark.parametrize("output", ["", "sideways", "Error: nope"])
def test_status_unexpected_connectivity_is_unknown(output):
    assert Wifi(fake([], _status_replies(output))).status().connectivity == "unknown"


def test_status_never_raises_when_nmcli_fails():
    assert Wifi(fails("boom")).status() == WifiStatus(None, None, None, "unknown")


# --- connecting ------------------------------------------------------------------------------


def test_connect_passes_args_as_list_with_specials():
    calls: list = []
    Wifi(fake(calls)).connect_psk('Hotel "Gäst" 5G', "p@ss:w;rd\\ 😀")
    args, timeout = connect_call(calls)
    assert args[:6] == ["nmcli", "--wait", "40", "device", "wifi", "connect"]
    assert 'Hotel "Gäst" 5G' in args and "p@ss:w;rd\\ 😀" in args
    assert timeout == 45.0


def test_open_network_has_no_password_argument():
    calls: list = []
    Wifi(fake(calls)).connect_psk("Öppet", None)
    assert connect_call(calls)[0] == ["nmcli", "--wait", "40", "device", "wifi", "connect", "Öppet"]


def test_hidden_adds_flag():
    calls: list = []
    Wifi(fake(calls)).connect_psk("Dolt", "lösenord1", hidden=True)
    assert connect_call(calls)[0][5:] == ["connect", "Dolt", "password", "lösenord1", "hidden", "yes"]


def test_wrong_password_maps():
    with pytest.raises(WifiError) as e:
        Wifi(fails("Error: Connection activation failed: Secrets were required, but not provided.")).connect_psk("x", "y")
    assert e.value.code == "wrong_password"


def test_password_not_in_error_text(caplog):
    caplog.set_level(logging.DEBUG)
    with pytest.raises(WifiError) as e:
        Wifi(fails(f"Error: Secrets were required. password was {SECRET}")).connect_psk("Hotell Gäst", SECRET)
    assert e.value.code == "wrong_password"
    assert "hunter2" not in str(e.value) + repr(e.value) + repr(vars(e.value)) + caplog.text


@pytest.mark.parametrize("bad", ["a\x00b", "a\ud800b"])
def test_unpassable_text_fails_without_running_anything(bad):
    calls: list = []
    with pytest.raises(WifiError) as e:
        Wifi(fake(calls)).connect_psk("x", bad)
    assert e.value.code == "failed" and calls == []


def test_failed_connect_keeps_a_saved_profile_of_the_same_name():
    calls: list = []
    saved = profile("Hotell", UUID_A)
    with pytest.raises(WifiError) as e:
        Wifi(connecting(calls, saved, saved)).connect_psk("Hotell", "fel")
    assert e.value.code == "wrong_password" and deleted(calls) == []


@pytest.mark.parametrize("failure", ["Secrets were required", "Error: Timeout expired (40 seconds)"])
def test_failed_connect_removes_the_profile_it_created(failure):
    calls: list = []
    before = profile("X", UUID_A)
    after = before + profile("X 1", UUID_B)  # nmcli's name for a second profile of an SSID
    with pytest.raises(WifiError):
        Wifi(connecting(calls, before, after, failure)).connect_psk("X", "fel")
    assert deleted(calls) == [UUID_B]


def test_failed_connect_keeps_a_new_profile_that_is_active():
    calls: list = []
    with pytest.raises(WifiError):
        Wifi(connecting(calls, "", profile("X", UUID_B, "yes"))).connect_psk("X", "fel")
    assert deleted(calls) == []


def test_nothing_is_removed_when_the_snapshot_failed():
    calls: list = []
    listings = iter([err("boom"), CmdResult(0, profile("X", UUID_A), "")])

    def run(args: list[str], timeout: float) -> CmdResult:
        calls.append((list(args), timeout))
        if SAVED_FIELDS in args:
            return next(listings)
        return err("Secrets were required") if "connect" in args else CmdResult(0, "", "")

    with pytest.raises(WifiError) as e:
        Wifi(run).connect_psk("X", "fel")
    assert e.value.code == "wrong_password" and deleted(calls) == []


def test_enterprise_peap_args():
    calls: list = []
    Wifi(fake(calls)).connect_enterprise("eduroam", "anna@uni.se", "p: å", "peap")
    add, add_timeout = calls[0]
    assert add[:4] == ["nmcli", "connection", "add", "type"] and add_timeout == 20.0
    assert add[4] == "wifi"
    pairs = dict(zip(add[5::2], add[6::2]))
    assert pairs["ssid"] == "eduroam" and pairs["con-name"] == "eduroam"
    assert pairs["wifi-sec.key-mgmt"] == "wpa-eap"
    assert pairs["802-1x.eap"] == "peap" and pairs["802-1x.phase2-auth"] == "mschapv2"
    assert pairs["802-1x.identity"] == "anna@uni.se" and pairs["802-1x.password"] == "p: å"
    assert "802-11-wireless.hidden" not in pairs
    up = ["nmcli", "--wait", "40", "connection", "up", "uuid", pairs["connection.uuid"]]
    assert (up, 45.0) in calls


def test_enterprise_ttls_uses_pap_and_hidden():
    calls: list = []
    Wifi(fake(calls)).connect_enterprise("Dolt", "a", "b", "ttls", hidden=True)
    add = calls[0][0]
    assert add[add.index("802-1x.eap") + 1] == "ttls"
    assert add[add.index("802-1x.phase2-auth") + 1] == "pap"
    assert add[add.index("802-11-wireless.hidden") + 1] == "yes"


def test_enterprise_success_removes_no_saved_profile():
    calls: list = []
    Wifi(fake(calls, {SAVED_FIELDS: profile("eduroam", UUID_A)})).connect_enterprise("eduroam", "a", "b", "peap")
    assert deleted(calls) == []


def test_enterprise_failure_removes_the_profile_it_added():
    calls: list = []
    run = fake(calls, {"connection up": err("Secrets were required")})
    with pytest.raises(WifiError) as e:
        Wifi(run).connect_enterprise("eduroam", "a", "b", "peap")
    assert e.value.code == "wrong_password"
    add = calls[0][0]
    uuid = add[add.index("connection.uuid") + 1]
    assert calls[-1][0] == ["nmcli", "connection", "delete", "uuid", uuid]


def test_saved_profile_commands():
    calls: list = []
    w = Wifi(fake(calls))
    w.activate(UUID_A)
    w.forget(UUID_A)
    w.set_priority(UUID_A, -5)
    assert calls == [
        (["nmcli", "--wait", "40", "connection", "up", "uuid", UUID_A], 45.0),
        (["nmcli", "connection", "delete", "uuid", UUID_A], 20.0),
        (["nmcli", "connection", "modify", "uuid", UUID_A, "connection.autoconnect-priority", "-5"], 20.0),
    ]


def test_country():
    calls: list = []
    Wifi(fake(calls)).set_country("GB")
    assert calls == [(["sudo", "-n", "/usr/sbin/iw", "reg", "set", "GB"], 20.0)]


@pytest.mark.parametrize("cc", ["se; reboot", "se", "SWE", "SE\n", ""])
def test_country_validated(cc):
    calls: list = []
    with pytest.raises(ValueError):
        Wifi(fake(calls)).set_country(cc)
    assert calls == []


def test_fake_wifi_connects_and_remembers():
    w = FakeWifi()
    assert len(w.scan()) >= 3
    w.connect_psk("Kafé: Gäst", "vadsomhelst")
    assert w.status().ssid == "Kafé: Gäst" and w.status().connectivity == "full"
    saved = next(s for s in w.saved() if s.name == "Kafé: Gäst")
    assert saved.active
    w.set_priority(saved.uuid, 7)
    assert w.saved()[0] == dataclasses.replace(saved, priority=7)
    w.forget(saved.uuid)
    assert w.status().ssid is None
    with pytest.raises(WifiError) as e:
        w.activate(saved.uuid)
    assert e.value.code == "not_found"


# --- settings --------------------------------------------------------------------------------


def test_country_is_backend_owned_in_settings_put():
    merged = preserve_backend_state(Settings(wifi_country="SE"), Settings(wifi_country="GB"))
    assert merged.wifi_country == "GB"


# --- routes ----------------------------------------------------------------------------------


class SpyWifi(FakeWifi):
    def __init__(self) -> None:
        super().__init__()
        self.threads: list[int] = []
        self.countries: list[str] = []
        self.error: WifiError | None = None
        self.gate: threading.Event | None = None
        self.entered = threading.Event()

    def status(self) -> WifiStatus:
        self.threads.append(threading.get_ident())
        return super().status()

    def connect_psk(self, ssid, password, hidden=False) -> None:
        self.threads.append(threading.get_ident())
        self.entered.set()
        if self.gate is not None:
            assert self.gate.wait(5)
        if self.error is not None:
            raise self.error
        super().connect_psk(ssid, password, hidden)

    def set_country(self, cc: str) -> None:
        self.countries.append(cc)
        if self.error is not None:
            raise self.error


@pytest.fixture
def wifi() -> SpyWifi:
    return SpyWifi()


@pytest.fixture
def app(config, wifi):
    return create_app(config, deps=Deps(source=FakeSource(seed=1), wifi=wifi))


@pytest.fixture
async def api(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as c:
        yield c


async def test_get_wifi_runs_off_the_event_loop(api, wifi):
    r = await api.get("/api/wifi")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"status", "saved", "portal_open"}
    assert set(body["status"]) == {"ssid", "signal", "ip", "connectivity"}
    assert set(body["saved"][0]) == {"name", "uuid", "priority", "active", "ssid"}
    assert body["saved"][0]["ssid"] == "Hemma"
    assert body["portal_open"] is False
    assert wifi.threads and threading.get_ident() not in wifi.threads


async def test_scan_route(api):
    r = await api.post("/api/wifi/scan")
    assert r.status_code == 200
    assert set(r.json()[0]) == {"ssid", "signal", "security", "in_use"}


async def test_connect_route_returns_status_and_publishes(api, app):
    q = app.state.bus.subscribe()
    r = await api.post("/api/wifi/connect", json={"ssid": "Kafé: Gäst", "password": "hemligt123", "hidden": True})
    assert r.status_code == 200 and r.json()["ssid"] == "Kafé: Gäst"
    assert q.get_nowait() == {"type": "wifi", "status": r.json()}


async def test_connect_route_enterprise(api):
    body = {"ssid": "eduroam", "enterprise": {"identity": "a@b.se", "password": "p", "eap": "ttls"}}
    r = await api.post("/api/wifi/connect", json=body)
    assert r.status_code == 200 and r.json()["ssid"] == "eduroam"


async def test_connect_error_is_only_a_code(api, wifi, caplog):
    caplog.set_level(logging.DEBUG)
    wifi.error = WifiError("wrong_password")
    r = await api.post("/api/wifi/connect", json={"ssid": "Hotell Gäst", "password": SECRET})
    assert r.status_code == 400 and r.json() == {"code": "wrong_password"}
    assert "hunter2" not in caplog.text


@pytest.mark.parametrize(
    "body",
    [
        {"password": SECRET},
        {"ssid": "", "password": SECRET},
        {"ssid": "x", "password": [SECRET]},
        {"ssid": "x", "enterprise": {"identity": "a", "password": SECRET, "eap": "tls"}},
        [SECRET],
    ],
)
async def test_invalid_body_never_echoes_the_password(api, body, caplog):
    caplog.set_level(logging.DEBUG)
    r = await api.post("/api/wifi/connect", json=body)
    assert r.status_code == 400 and r.json() == {"code": "invalid"}
    assert "hunter2" not in caplog.text


async def test_other_validation_errors_keep_the_default_response(api):
    r = await api.put("/api/settings", json={"timezone": "Nowhere/City"})
    assert r.status_code == 422


async def test_second_connect_while_one_runs_is_busy(api, wifi):
    wifi.gate = threading.Event()
    first = asyncio.create_task(api.post("/api/wifi/connect", json={"ssid": "a"}))
    assert await asyncio.to_thread(wifi.entered.wait, 5)
    try:
        second = await api.post("/api/wifi/connect", json={"ssid": "b"})
        assert second.status_code == 409 and second.json() == {"code": "busy"}
        third = await api.post(f"/api/wifi/{UUID_A}/activate")
        assert third.status_code == 409 and third.json() == {"code": "busy"}
        assert (await api.get("/api/wifi")).status_code == 200  # reads are not blocked
        assert (await api.post("/api/wifi/scan")).status_code == 200
        forget = asyncio.create_task(api.delete(f"/api/wifi/{wifi.saved()[0].uuid}"))
        await asyncio.sleep(0.05)
        assert not forget.done()  # waits its turn
    finally:
        wifi.gate.set()
    assert (await first).status_code == 200
    assert (await forget).status_code == 204


async def test_activate_priority_forget(api, wifi):
    uuid = wifi.saved()[0].uuid
    r = await api.post(f"/api/wifi/{uuid}/activate")
    assert r.status_code == 200 and r.json()["ssid"] == wifi.saved()[0].name
    assert (await api.put(f"/api/wifi/{uuid}/priority", json={"priority": 5})).status_code == 204
    assert wifi.saved()[0].priority == 5
    assert (await api.delete(f"/api/wifi/{uuid}")).status_code == 204
    assert uuid not in [s.uuid for s in wifi.saved()]
    r = await api.post(f"/api/wifi/{uuid}/activate")
    assert r.status_code == 400 and r.json() == {"code": "not_found"}


async def test_bad_uuid_and_priority_are_rejected(api):
    r = await api.delete("/api/wifi/--help")
    assert r.status_code == 400 and r.json() == {"code": "invalid"}
    r = await api.put(f"/api/wifi/{UUID_A}/priority", json={"priority": 1000})
    assert r.status_code == 400 and r.json() == {"code": "invalid"}


async def test_country_route_applies_and_saves(api, app, wifi):
    r = await api.put("/api/wifi/country", json={"cc": "GB"})
    assert r.status_code == 204 and wifi.countries == ["GB"]
    assert app.state.store.current.wifi_country == "GB"
    assert app.state.config.settings_path.exists()
    # A later settings save from a stale page must not undo it.
    await api.put("/api/settings", json=Settings().model_dump(mode="json"))
    assert app.state.store.current.wifi_country == "GB"


async def test_country_route_failure_saves_nothing(api, app, wifi):
    wifi.error = WifiError("no_permission")
    r = await api.put("/api/wifi/country", json={"cc": "GB"})
    assert r.status_code == 400 and r.json() == {"code": "no_permission"}
    assert app.state.store.current.wifi_country == "SE"
    r = await api.put("/api/wifi/country", json={"cc": "se; reboot"})
    assert r.status_code == 400 and r.json() == {"code": "invalid"}


def test_fake_hw_gets_fake_wifi(config):
    app = create_app(config)
    assert isinstance(app.state.wifi, FakeWifi)


async def test_background_check_publishes(app, monkeypatch):
    monkeypatch.setattr(app_module, "WIFI_CHECK_S", 0.01)
    q = app.state.bus.subscribe()

    async def next_wifi_event() -> dict:
        while (event := await q.get())["type"] != "wifi":
            pass
        return event

    async with app.router.lifespan_context(app):
        for _ in range(2):
            event = await asyncio.wait_for(next_wifi_event(), 5)
            assert set(event["status"]) == {"ssid", "signal", "ip", "connectivity"}
    assert app.state.wifi_task.done()


def _real_hw_app(config, wifi):
    cfg = dataclasses.replace(config, fake_hw=False)

    async def synced() -> bool:
        return True

    deps = Deps(source=FakeSource(seed=1), wifi=wifi, display=FakeDisplay(), time_synced=synced)
    return create_app(cfg, deps=deps)


async def _wait_for(predicate) -> None:
    async with asyncio.timeout(5):
        while not predicate():
            await asyncio.sleep(0.01)


@pytest.mark.parametrize("error", [None, WifiError("no_permission")])
async def test_saved_country_is_applied_at_startup(config, wifi, monkeypatch, caplog, error):
    monkeypatch.setattr(app_module.TouchWaker, "start", lambda self: None)
    monkeypatch.setattr(app_module.TouchWaker, "stop", lambda self: None)
    wifi.error = error
    app = _real_hw_app(config, wifi)
    app.state.store.save(Settings(wifi_country="NO"))
    async with app.router.lifespan_context(app):
        await _wait_for(lambda: wifi.countries)
        if error is not None:
            await _wait_for(lambda: "wifi country" in caplog.text)
    assert wifi.countries == ["NO"]


async def test_fake_hw_does_not_apply_country_at_startup(app, wifi):
    async with app.router.lifespan_context(app):
        await asyncio.sleep(0.05)
    assert wifi.countries == []


# --- SSID of saved profiles ------------------------------------------------------------------

SSID_QUERY = ["nmcli", "-e", "no", "-g", "802-11-wireless.ssid", "connection", "show"]


def test_saved_reads_the_ssid_of_each_wifi_profile():
    listing = profile("preconfigured", UUID_A) + f"Wired:{UUID_B}:802-3-ethernet:0:no\n"
    calls: list = []
    found = Wifi(fake(calls, {SAVED_FIELDS: listing, f"connection show {UUID_A}": " Kafé: a\\b \n"})).saved()
    # Spaces, ':' and '\' are part of the name; the profile name is something else.
    assert found == [Saved("preconfigured", UUID_A, 0, False, " Kafé: a\\b ")]
    assert calls[1:] == [([*SSID_QUERY, UUID_A], 20.0)]


@pytest.mark.parametrize("reply", ["", "\n", err("Error: unknown connection", 10)])
def test_saved_ssid_is_none_when_it_cannot_be_read(reply):
    run = fake([], {SAVED_FIELDS: profile("Hemma", UUID_A), "connection show " + UUID_A: reply})
    assert Wifi(run).saved() == [Saved("Hemma", UUID_A, 0, False, None)]


def test_saved_stops_asking_for_ssids_after_a_timeout():
    listing = profile("A", UUID_A) + profile("B", UUID_B)
    calls: list = []
    run = fake(calls, {SAVED_FIELDS: listing, "802-11-wireless.ssid": err("timeout", 124)})
    assert [s.ssid for s in Wifi(run).saved()] == [None, None]
    assert len(calls) == 2  # the list and one question, not one wait per profile


def test_failed_connect_does_not_ask_for_ssids():
    calls: list = []
    saved = profile("Hemma", UUID_A)
    with pytest.raises(WifiError):
        Wifi(connecting(calls, saved, saved)).connect_psk("Nytt", "fel")
    assert not any("802-11-wireless.ssid" in args for args, _ in calls)


def test_fake_wifi_saved_profiles_have_ssids():
    w = FakeWifi()
    w.connect_psk("Hotel Guest", None)
    assert {s.ssid for s in w.saved()} == {"Hemma", "Hotel Guest"}


async def test_get_wifi_says_whether_the_portal_window_is_open(api):
    assert (await api.get("/api/wifi")).json()["portal_open"] is False
    await api.post("/api/wifi/portal/open")
    assert (await api.get("/api/wifi")).json()["portal_open"] is True
    await api.post("/api/wifi/portal/close")
    assert (await api.get("/api/wifi")).json()["portal_open"] is False
