#!/usr/bin/env python3
"""StockTicker: calibrate the touchscreen when taps land in the wrong place.

    deploy/touch-calibrate.py              # over SSH: tap the 4 corners, then it applies + saves
    deploy/touch-calibrate.py --progress   # from the app (Settings > System > Kalibrera)
    deploy/touch-calibrate.py --reset      # forget the calibration

Some touch controllers report positions over an area larger than the panel, so
the visible screen only covers a rectangle of the touch area (for example the top
right corner). This tool reads four taps straight from the touch device (evdev),
works out the libinput calibration matrix and

  - saves it to /data/touch-calibration.conf, which sway.conf includes at every
    start (/data stays writable with the read-only root enabled), and
  - applies it to the running sway session right away.

--progress is the app's mode: the app draws a cross near each corner and this
tool prints one JSON line per step on stdout (nothing else goes to stdout):
    {"corner": n}      tap the cross in corner n: 0 top-left, 1 top-right,
                       2 bottom-right, 3 bottom-left (in that order)
    {"done": true}     saved and applied
    {"error": "..."}   failed (Swedish text, shown to the user); nothing changed
                       unless the text says so
Without --progress you tap the very corners of the screen and press Enter
before each one (no crosses are shown).

Runs as the kiosk user (`stockticker`, group `input`) with the kiosk running.
Python 3 standard library only (the app starts it with its own interpreter).
Copied from PyroTV's tool (owner-tested on the same screen) and extended.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import select
import struct
import subprocess
import sys
import tempfile
import time

try:
    import fcntl
except ImportError:  # Windows dev machine: only the pure functions run there (tests)
    fcntl = None

EV_KEY, EV_ABS = 1, 3
ABS_X, ABS_Y = 0x00, 0x01
ABS_MT_SLOT, ABS_MT_X, ABS_MT_Y, ABS_MT_ID = 0x2F, 0x35, 0x36, 0x39
BTN_TOUCH = 0x14A
EVENT = struct.Struct("llHHi")  # struct input_event on 64-bit Linux (24 bytes)
DEFAULT_OUT = "/data/touch-calibration.conf"
DEFAULT_OUTPUT = "HDMI-A-1"
DEFAULT_SIZE = (1280, 800)
IDENTITY = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
TAP_TIMEOUT_S = 60.0

# Corner order of the protocol; the frontend's CORNER_CLASSES (tl, tr, br, bl) match it.
CORNERS = ("TOP-LEFT", "TOP-RIGHT", "BOTTOM-RIGHT", "BOTTOM-LEFT")
# Where the app draws each cross: its centre is 20 px inset + half of the 80 px cross
# from both edges (frontend/css/settings.css, .calibrate-cross).
CROSS_CENTER_PX = 60
# Without --progress the user taps the very corners.
CORNER_TARGETS = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
# Taps on the same edge (e.g. top-left and bottom-left) must agree within this
# share of the screen's span; anything else is a stray tap (such as the "Avbryt"
# button in the middle) and must not become a calibration.
EDGE_TOLERANCE = 0.25
MIN_SPAN = 0.05

MSG_NO_DEVICE = "Ingen pekskärm hittades"
MSG_NO_SWAY = "Skärmsessionen hittades inte"
MSG_NO_INPUT = "Pekskärmen syns inte i skärmsessionen"
MSG_BAD_TAPS = "Trycken stämde inte med kryssen. Försök igen."
MSG_TIMEOUT = "Ingen beröring. Försök igen."
MSG_SAVE = "Kunde inte spara kalibreringen"
MSG_APPLY = "Kalibreringen sparades men gäller först efter omstart"
MSG_FAILED = "Kalibreringen misslyckades"


class CalibrationError(Exception):
    """A step failed; the message is shown to the user."""


# --- pure parts (tested on the PC) ---------------------------------------------------------

def corner_line(n: int) -> str:
    return json.dumps({"corner": n})


def done_line() -> str:
    return json.dumps({"done": True})


def error_line(message: str) -> str:
    return json.dumps({"error": message}, ensure_ascii=False)


def cross_targets(width: int, height: int, center_px: int = CROSS_CENTER_PX):
    """Normalised screen positions of the four crosses, in CORNERS order."""
    left, right = center_px / width, (width - center_px) / width
    top, bottom = center_px / height, (height - center_px) / height
    return ((left, top), (right, top), (right, bottom), (left, bottom))


def normalize(value: int, lo: int, hi: int) -> float:
    return (value - lo) / (hi - lo)


def compute_matrix(points, targets):
    """libinput calibration matrix (a, b, c, d, e, f) that maps the tapped points
    (normalised touch coordinates, CORNERS order) onto the targets (normalised screen
    coordinates). Scale and offset per axis; raises CalibrationError for taps that
    cannot be the four corners in order."""
    tl, tr, br, bl = points
    x_left, x_right = (tl[0] + bl[0]) / 2, (tr[0] + br[0]) / 2
    y_top, y_bottom = (tl[1] + tr[1]) / 2, (bl[1] + br[1]) / 2
    span_x, span_y = x_right - x_left, y_bottom - y_top
    if span_x < MIN_SPAN or span_y < MIN_SPAN:
        raise CalibrationError(MSG_BAD_TAPS)  # too close together, or in the wrong order
    if (abs(tl[0] - bl[0]) > EDGE_TOLERANCE * span_x or abs(tr[0] - br[0]) > EDGE_TOLERANCE * span_x
            or abs(tl[1] - tr[1]) > EDGE_TOLERANCE * span_y or abs(bl[1] - br[1]) > EDGE_TOLERANCE * span_y):
        raise CalibrationError(MSG_BAD_TAPS)
    ttl, ttr, tbr, tbl = targets
    tx_left, tx_right = (ttl[0] + tbl[0]) / 2, (ttr[0] + tbr[0]) / 2
    ty_top, ty_bottom = (ttl[1] + ttr[1]) / 2, (tbl[1] + tbr[1]) / 2
    sx = (tx_right - tx_left) / span_x
    sy = (ty_bottom - ty_top) / span_y
    return (sx, 0.0, tx_left - x_left * sx, 0.0, sy, ty_top - y_top * sy)


def fmt(matrix) -> str:
    return " ".join(f"{v:.6f}" for v in matrix)


def config_text(idents, matrix) -> str:
    """The file sway.conf includes; matrix None = no calibration (header only)."""
    head = "# Written by deploy/touch-calibrate.py; included by sway.conf. Re-run it to change.\n"
    if matrix is None:
        return head
    return head + "".join(f'input "{i}" calibration_matrix {fmt(matrix)}\n' for i in idents)


def _fsync_dir(directory: str) -> None:
    if os.name == "nt":
        return
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save_conf(path: str, text: str) -> None:
    """Replace the file whole (temp file + fsync + rename), so a power cut leaves the
    old or the new calibration, never half a line. If the directory does not let this
    user create files, overwrite in place (the file is far smaller than one block)."""
    data = text.encode("utf-8")
    directory = os.path.dirname(os.path.abspath(path))
    try:
        fd, tmp = tempfile.mkstemp(dir=directory, prefix=f".{os.path.basename(path)}.", suffix=".tmp")
    except OSError:
        fd, tmp = None, None
    if fd is not None:
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, 0o644)
            os.replace(tmp, path)
            _fsync_dir(directory)
            return
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o644)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view):]
        os.ftruncate(fd, len(data))
        os.fsync(fd)
    finally:
        os.close(fd)


# --- evdev -------------------------------------------------------------------------------

def _ioc(direction, nr, size):
    return (direction << 30) | (size << 16) | (ord("E") << 8) | nr


def has_abs(fd, code):
    buf = bytearray(8)
    fcntl.ioctl(fd, _ioc(2, 0x20 + EV_ABS, len(buf)), buf)
    return bool(buf[code // 8] >> (code % 8) & 1)


def abs_range(fd, code):
    buf = bytearray(24)  # struct input_absinfo: value, min, max, fuzz, flat, resolution
    fcntl.ioctl(fd, _ioc(2, 0x40 + code, len(buf)), buf)
    _value, lo, hi, _fuzz, _flat, _res = struct.unpack("6i", buf)
    return lo, hi


def device_name(fd):
    buf = bytearray(256)
    fcntl.ioctl(fd, _ioc(2, 0x06, len(buf)), buf)
    return bytes(buf).split(b"\0", 1)[0].decode("utf-8", "replace")


def open_device(path):
    return os.open(path, os.O_RDONLY | os.O_NONBLOCK)


def close_device(fd):
    os.close(fd)


def find_touch_device(path=None):
    """Return (path, name, x_code, y_code). Prefers a multitouch device."""
    candidates = [path] if path else sorted(glob.glob("/dev/input/event*"))
    fallback = None
    for p in candidates:
        try:
            fd = open_device(p)
        except OSError:
            continue
        try:
            name = device_name(fd)
            if has_abs(fd, ABS_MT_X) and has_abs(fd, ABS_MT_Y):
                return p, name, ABS_MT_X, ABS_MT_Y
            # Single-touch fallback, but never the "... Mouse" twin some controllers add.
            if fallback is None and has_abs(fd, ABS_X) and has_abs(fd, ABS_Y) and "mouse" not in name.lower():
                fallback = (p, name, ABS_X, ABS_Y)
        except OSError:
            pass
        finally:
            close_device(fd)
    return fallback


def drain(fd):
    while select.select([fd], [], [], 0)[0]:
        if not os.read(fd, EVENT.size * 64):
            break


def wait_for_tap(fd, xc, yc, timeout=None):
    """Block until one finger touches and lifts; return its last raw (x, y), or None
    when nothing was tapped within `timeout` seconds."""
    drain(fd)
    deadline = None if timeout is None else time.monotonic() + timeout
    x = y = None
    slot = 0
    while True:
        released = False
        wait = None if deadline is None else deadline - time.monotonic()
        if wait is not None and wait <= 0:
            return None
        if not select.select([fd], [], [], wait)[0]:  # the device is non-blocking: wait for events
            continue
        try:
            data = os.read(fd, EVENT.size * 64)
        except BlockingIOError:
            continue
        for off in range(0, len(data) - EVENT.size + 1, EVENT.size):
            _s, _u, etype, code, value = EVENT.unpack_from(data, off)
            if etype == EV_ABS:
                if code == ABS_MT_SLOT:
                    slot = value
                elif slot == 0 and code == xc:
                    x = value
                elif slot == 0 and code == yc:
                    y = value
                elif slot == 0 and code == ABS_MT_ID and value == -1:
                    released = True
            elif etype == EV_KEY and code == BTN_TOUCH and value == 0:
                released = True
        if released and x is not None and y is not None:
            return x, y


# --- sway --------------------------------------------------------------------------------

def sway_socket():
    sock = os.environ.get("SWAYSOCK")
    if sock:
        return sock
    found = sorted(glob.glob(f"/run/user/{os.getuid()}/sway-ipc*.sock"))
    return found[0] if found else None


def swaymsg(sock, *args):
    return subprocess.run(["swaymsg", "-s", sock, *args], capture_output=True, text=True)


def matching_inputs(sock, dev_name):
    """sway identifiers of the touch device and its twins (e.g. "... Mouse")."""
    res = swaymsg(sock, "-t", "get_inputs")
    if res.returncode != 0:
        raise CalibrationError(MSG_NO_SWAY)
    return [i["identifier"] for i in json.loads(res.stdout)
            if i.get("type") in ("touch", "pointer") and i.get("name", "").startswith(dev_name)]


def output_size(sock, name):
    """Logical size of the touchscreen output (where the app draws the crosses)."""
    try:
        res = swaymsg(sock, "-t", "get_outputs")
        if res.returncode == 0:
            for out in json.loads(res.stdout):
                rect = out.get("rect") or {}
                if out.get("name") == name and rect.get("width") and rect.get("height"):
                    return int(rect["width"]), int(rect["height"])
    except (OSError, ValueError):
        pass
    return DEFAULT_SIZE


# --- main --------------------------------------------------------------------------------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--device", help="evdev path (default: auto-detect)")
    ap.add_argument("--out", default=DEFAULT_OUT, help=f"file to save (default {DEFAULT_OUT})")
    ap.add_argument("--reset", action="store_true", help="remove the calibration")
    ap.add_argument("--progress", action="store_true", help="JSON lines for the app (see above)")
    ap.add_argument("--timeout", type=float, default=TAP_TIMEOUT_S,
                    help=f"--progress: seconds to wait for each tap (default {TAP_TIMEOUT_S:.0f})")
    args = ap.parse_args(argv)
    progress = args.progress

    def say(text):  # human-readable output: stdout is the JSON channel in --progress mode
        print(text, file=sys.stderr if progress else sys.stdout, flush=True)

    def emit(line):
        if progress:
            print(line, flush=True)

    try:
        run(args, say, emit)
    except CalibrationError as e:
        if progress:
            emit(error_line(str(e)))
        else:
            print(f"error: {e}", file=sys.stderr)
        return 1
    except Exception as e:  # noqa: BLE001 - the app must always get a final line
        if not progress:
            raise
        print(f"touch-calibrate: {e!r}", file=sys.stderr, flush=True)
        emit(error_line(MSG_FAILED))
        return 1
    emit(done_line())
    return 0


def run(args, say, emit) -> None:
    found = find_touch_device(args.device)
    if not found:
        raise CalibrationError(MSG_NO_DEVICE)
    path, name, xc, yc = found
    sock = sway_socket()
    if not sock:
        raise CalibrationError(MSG_NO_SWAY)
    idents = matching_inputs(sock, name)
    if not idents:
        raise CalibrationError(MSG_NO_INPUT)
    say(f"touch device: {name} ({path}); sway inputs: {', '.join(idents)}")

    if args.reset:
        matrix, text = IDENTITY, config_text(idents, None)
    else:
        if args.progress:
            targets = cross_targets(*output_size(sock, os.environ.get("STOCKTICKER_SWAY_OUTPUT", DEFAULT_OUTPUT)))
        else:
            targets = CORNER_TARGETS
            say("Tap the very CORNERS of the visible picture, as precisely as you can.")
            say("(The page behind may react to the taps; that is fine.)\n")
        fd = open_device(path)
        try:
            x_lo, x_hi = abs_range(fd, xc)
            y_lo, y_hi = abs_range(fd, yc)
            if x_hi <= x_lo or y_hi <= y_lo:
                raise CalibrationError(MSG_FAILED)
            say(f"touch range: x {x_lo}..{x_hi}, y {y_lo}..{y_hi}")
            points = []
            for n, label in enumerate(CORNERS):
                if args.progress:
                    emit(corner_line(n))
                    tap = wait_for_tap(fd, xc, yc, timeout=args.timeout)
                else:
                    input(f"Press Enter, then tap the {label} corner of the screen... ")
                    tap = wait_for_tap(fd, xc, yc)
                if tap is None:
                    raise CalibrationError(MSG_TIMEOUT)
                point = (normalize(tap[0], x_lo, x_hi), normalize(tap[1], y_lo, y_hi))
                points.append(point)
                say(f"  {label}: x={point[0]:.4f} y={point[1]:.4f}  (raw {tap[0]}, {tap[1]})")
        finally:
            close_device(fd)
        matrix = compute_matrix(points, targets)
        text = config_text(idents, matrix)
        say(f"matrix: {fmt(matrix)}")

    # Save first: if that fails, nothing has changed.
    try:
        save_conf(args.out, text)
    except OSError as e:
        say(f"could not save to {args.out}: {e}")
        raise CalibrationError(MSG_SAVE) from e
    say(f"{'removed calibration from' if args.reset else 'saved to'} {args.out}")
    applied = 0
    for ident in idents:
        res = swaymsg(sock, f'input "{ident}" calibration_matrix {fmt(matrix)}')
        if res.returncode == 0:
            applied += 1
        else:
            say(f"warning: swaymsg failed for {ident}: {res.stderr.strip() or res.stdout.strip()}")
    if not applied:
        raise CalibrationError(MSG_APPLY)
    say("Applied. Tap around to check; run again if it is still off.")


if __name__ == "__main__":
    sys.exit(main())
