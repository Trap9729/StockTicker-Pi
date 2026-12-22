"""Wi-Fi through NetworkManager (nmcli). Blocking: async callers use `asyncio.to_thread`.

nmcli gets an argument list, never a shell string. Passwords never go into logs or exceptions:
an error carries only a code, never nmcli's output.

nmcli must speak English and UTF-8 here (the error texts and "yes"/"portal" are matched), so
`run` has to set the locale: `proc.run_c_locale`.
"""

from __future__ import annotations

import logging
import re
import uuid as uuidlib
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Literal, get_args

from .proc import CmdResult

log = logging.getLogger(__name__)

CONNECT_TIMEOUT_S = 45.0
# nmcli gives up by itself before run_cmd kills it at CONNECT_TIMEOUT_S.
_CONNECT = ["nmcli", "--wait", "40"]
CMD_TIMEOUT_S = 20.0

ErrorCode = Literal["wrong_password", "not_found", "timeout", "no_permission", "failed"]
Connectivity = Literal["full", "portal", "limited", "none", "unknown"]
Eap = Literal["peap", "ttls"]

_PHASE2 = {"peap": "mschapv2", "ttls": "pap"}
_WIFI_TYPE = "802-11-wireless"
_SCAN_FIELDS = "IN-USE,SSID,SIGNAL,SECURITY"
_SAVED_FIELDS = "NAME,UUID,TYPE,AUTOCONNECT-PRIORITY,ACTIVE"
# "802-1x.<property>: invalid" is a mistake in the command, not a rejected login.
_AUTH_8021X = re.compile(r"802-1x(?!\.[a-z])|802\.1x supplicant", re.IGNORECASE)


@dataclass
class Network:
    ssid: str
    signal: int
    security: str  # nmcli's words, e.g. "WPA2" or "WPA2 802.1X"; empty = open network
    in_use: bool


@dataclass
class Saved:
    name: str
    uuid: str
    priority: int
    active: bool
    ssid: str | None = None  # None: could not be read. The profile name is often something else


@dataclass
class WifiStatus:
    ssid: str | None
    signal: int | None
    ip: str | None
    connectivity: Connectivity


class WifiError(Exception):
    def __init__(self, code: ErrorCode) -> None:
        super().__init__(code)
        self.code: ErrorCode = code


def map_nmcli_error(stderr: str, returncode: int) -> ErrorCode:
    # "No network with SSID" first: it quotes the SSID, which could contain any of the other texts.
    if "No network with SSID" in stderr or "unknown connection" in stderr:
        return "not_found"
    if "Not authorized" in stderr or "a password is required" in stderr:  # the latter is sudo -n
        return "no_permission"
    # "wireless-security.psk: property is invalid": a password too short or long for WPA.
    if "Secrets were required" in stderr or "wireless-security.psk" in stderr or _AUTH_8021X.search(stderr):
        return "wrong_password"
    if returncode in (124, 3) or "Timeout expired" in stderr:  # run_cmd's timeout, nmcli's own
        return "timeout"
    return "failed"


def parse_terse(line: str) -> list[str]:
    """Split one line of `nmcli -t` output on unescaped ':' and undo the backslash escapes."""
    fields, field, escaped = [], [], False
    for ch in line:
        if escaped:
            field.append(ch)
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == ":":
            fields.append("".join(field))
            field = []
        else:
            field.append(ch)
    fields.append("".join(field))
    return fields


def _rows(stdout: str, columns: int) -> list[list[str]]:
    # split("\n"), not splitlines(): an SSID may contain U+2028 and friends.
    rows = (parse_terse(line) for line in stdout.split("\n"))
    return [r for r in rows if len(r) == columns]


def _int(text: str) -> int:
    try:
        return int(text)
    except ValueError:
        return 0


def _check_passable(*values: str) -> None:
    """NUL and lone surrogates cannot be process arguments, and Python's own error would quote
    the value (which may be a password)."""
    for value in values:
        if "\x00" in value or any("\ud800" <= c <= "\udfff" for c in value):
            raise WifiError("failed")


class Wifi:
    def __init__(self, run: Callable[[list[str], float], CmdResult]) -> None:
        self.run = run

    def _call(self, args: list[str], timeout: float = CMD_TIMEOUT_S) -> str:
        r = self.run(args, timeout)
        if r.returncode != 0:
            raise WifiError(map_nmcli_error(r.stderr, r.returncode))
        return r.stdout

    # --- reading ---------------------------------------------------------------------------

    def _list(self, rescan: bool) -> list[Network]:
        args = ["nmcli", "-t", "-f", _SCAN_FIELDS, "device", "wifi", "list", "--rescan", "yes" if rescan else "no"]
        return [
            Network(ssid, _int(signal), "" if security == "--" else security, in_use == "*")
            for in_use, ssid, signal, security in _rows(self._call(args), 4)
        ]

    def scan(self) -> list[Network]:
        best: dict[str, Network] = {}
        for net in self._list(rescan=True):
            if not net.ssid:
                continue
            seen = best.get(net.ssid)
            if seen is None:
                best[net.ssid] = net
                continue
            strongest = net if net.signal > seen.signal else seen
            best[net.ssid] = replace(strongest, in_use=seen.in_use or net.in_use)
        return sorted(best.values(), key=lambda n: (-n.signal, n.ssid))

    def saved(self) -> list[Saved]:
        found, ask = [], True
        for entry in self._profiles():
            ssid = None
            if ask:
                try:
                    ssid = self._ssid(entry.uuid)
                except WifiError as e:
                    ask = e.code != "timeout"  # NetworkManager hangs: do not wait once per profile
                    log.warning("could not read the ssid of a saved network: %s", e.code)
            found.append(replace(entry, ssid=ssid))
        return found

    def _ssid(self, uuid: str) -> str | None:
        # -e no: the one value as it is, not escaped. Only the newline is not part of it.
        out = self._call(["nmcli", "-e", "no", "-g", "802-11-wireless.ssid", "connection", "show", uuid])
        return out.removesuffix("\n") or None

    def _profiles(self) -> list[Saved]:
        """The saved Wi-Fi profiles without their SSIDs: one nmcli call."""
        out = self._call(["nmcli", "-t", "-f", _SAVED_FIELDS, "connection", "show"])
        found = [
            Saved(name, uuid, _int(priority), active == "yes")
            for name, uuid, kind, priority, active in _rows(out, 5)
            if kind == _WIFI_TYPE
        ]
        return sorted(found, key=lambda s: (-s.priority, s.name.casefold()))

    def status(self) -> WifiStatus:
        """Never raises for a failing nmcli: unknown parts are None / "unknown"."""
        check = self.run(["nmcli", "networking", "connectivity", "check"], CMD_TIMEOUT_S)
        word = check.stdout.strip()
        connectivity: Connectivity = word if check.returncode == 0 and word in get_args(Connectivity) else "unknown"
        try:
            current = next((n for n in self._list(rescan=False) if n.in_use), None)
        except WifiError:
            current = None
        return WifiStatus(
            ssid=current.ssid or None if current else None,
            signal=current.signal if current else None,
            ip=self._ip(),
            connectivity=connectivity,
        )

    def _ip(self) -> str | None:
        try:
            devices = _rows(self._call(["nmcli", "-t", "-f", "DEVICE,TYPE", "device"]), 2)
            device = next((name for name, kind in devices if kind == "wifi"), None)
            if device is None:
                return None
            out = self._call(["nmcli", "-t", "-f", "IP4.ADDRESS", "device", "show", device])
        except WifiError:
            return None
        for row in _rows(out, 2):
            if row[1]:
                return row[1].split("/")[0]
        return None

    # --- changing --------------------------------------------------------------------------

    def connect_psk(self, ssid: str, password: str | None, hidden: bool = False) -> None:
        _check_passable(ssid, password or "")
        args = [*_CONNECT, "device", "wifi", "connect", ssid]
        if password:
            args += ["password", password]
        if hidden:
            args += ["hidden", "yes"]
        before = self._profile_ids()
        try:
            self._call(args, CONNECT_TIMEOUT_S)
        except WifiError:
            self._drop_new(before)
            raise

    def _profile_ids(self) -> set[str] | None:
        try:
            return {s.uuid for s in self._profiles()}
        except WifiError as e:
            log.warning("could not list the saved networks: %s", e.code)
            return None

    def _drop_new(self, before: set[str] | None) -> None:
        """nmcli keeps the profile of a failed first connect. It would show up as a saved
        network and be retried with the wrong password, so remove what this attempt added.
        Nothing that existed before is touched; without that list, nothing at all."""
        if before is None:
            return
        try:
            for entry in self._profiles():
                if entry.uuid not in before and not entry.active:
                    self.forget(entry.uuid)
        except WifiError as e:
            log.warning("could not remove the profile of a failed connection: %s", e.code)

    def connect_enterprise(self, ssid: str, identity: str, password: str, eap: Eap, hidden: bool = False) -> None:
        _check_passable(ssid, identity, password)
        new = str(uuidlib.uuid4())
        args = [
            "nmcli", "connection", "add", "type", "wifi",
            "ifname", "*",
            "con-name", ssid,
            "ssid", ssid,
            "connection.uuid", new,
            "wifi-sec.key-mgmt", "wpa-eap",
            "802-1x.eap", eap,
            "802-1x.phase2-auth", _PHASE2[eap],
            "802-1x.identity", identity,
            "802-1x.password", password,
        ]  # fmt: skip
        if hidden:
            args += ["802-11-wireless.hidden", "yes"]
        self._call(args)
        try:
            self.activate(new)
        except WifiError:
            try:
                self.forget(new)
            except WifiError as e:
                log.warning("could not remove the profile of a failed connection: %s", e.code)
            raise

    def activate(self, uuid: str) -> None:
        self._call([*_CONNECT, "connection", "up", "uuid", uuid], CONNECT_TIMEOUT_S)

    def forget(self, uuid: str) -> None:
        self._call(["nmcli", "connection", "delete", "uuid", uuid])

    def set_priority(self, uuid: str, priority: int) -> None:
        self._call(["nmcli", "connection", "modify", "uuid", uuid, "connection.autoconnect-priority", str(priority)])

    def set_country(self, cc: str) -> None:
        if not re.fullmatch(r"[A-Z]{2}", cc):
            raise ValueError("country code must be two capital letters")
        self._call(["sudo", "-n", "/usr/sbin/iw", "reg", "set", cc])


class FakeWifi:
    """In-memory stand-in for fake hardware: a few networks, and every connect succeeds."""

    def __init__(self) -> None:
        self._networks = [
            Network("Hemma", 82, "WPA2", True),
            Network("Kafé: Gäst", 67, "WPA2", False),
            Network("Hotel Guest", 54, "", False),
            Network("eduroam", 41, "WPA2 802.1X", False),
        ]
        self._saved = [Saved("Hemma", "00000000-0000-4000-8000-000000000001", 0, True, "Hemma")]

    def scan(self) -> list[Network]:
        return [replace(n) for n in self._networks]

    def saved(self) -> list[Saved]:
        return sorted((replace(s) for s in self._saved), key=lambda s: (-s.priority, s.name.casefold()))

    def status(self) -> WifiStatus:
        current = next((n for n in self._networks if n.in_use), None)
        if current is None:
            return WifiStatus(None, None, None, "none")
        return WifiStatus(current.ssid, current.signal, "192.168.1.50", "full")

    def connect_psk(self, ssid: str, password: str | None, hidden: bool = False) -> None:
        if not any(n.ssid == ssid for n in self._networks):
            self._networks.append(Network(ssid, 50, "WPA2" if password else "", False))
        if not any(s.ssid == ssid for s in self._saved):
            self._saved.append(Saved(ssid, str(uuidlib.uuid4()), 0, False, ssid))
        self._use(ssid)

    def connect_enterprise(self, ssid: str, identity: str, password: str, eap: Eap, hidden: bool = False) -> None:
        self.connect_psk(ssid, password, hidden)

    def activate(self, uuid: str) -> None:
        self._use(self._find(uuid).ssid)

    def forget(self, uuid: str) -> None:
        entry = self._find(uuid)
        self._saved.remove(entry)
        if entry.active:
            self._use(None)

    def set_priority(self, uuid: str, priority: int) -> None:
        self._find(uuid).priority = priority

    def set_country(self, cc: str) -> None:
        pass

    def _find(self, uuid: str) -> Saved:
        for entry in self._saved:
            if entry.uuid == uuid:
                return entry
        raise WifiError("not_found")

    def _use(self, ssid: str | None) -> None:
        for n in self._networks:
            n.in_use = n.ssid == ssid
        for s in self._saved:
            s.active = s.ssid == ssid
