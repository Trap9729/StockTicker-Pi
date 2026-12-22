# StockTicker-Pi — build status

Last updated: 2026-12-22. The work is on branch `build/v0.1`. It is not merged into `main`.

Every task below follows the plan in `docs/superpowers/plans/2026-12-21-stockticker.md`. Each one was built, then reviewed by a separate reviewer, then fixed until the review was clean.

## Done (built, reviewed and tests passing on the PC)

| Task | What |
|---|---|
| 1 | Repo skeleton, config, atomic writes, app factory |
| 2 | Settings model and power-safe store (`.bak` fallback) |
| 3 | Quote model, change calculation, market state, fake source |
| 4 | Yahoo Finance source (no crumb needed, checked from the PC) |
| 5 | Quote cache and poller (backoff, per-symbol errors) |
| 6 | Price limits (kursgräns) and the alert engine with a night queue |
| 7 | Core API and the live board (rows mode) |
| 8 | Grid mode and the alert banner |
| 9 | Settings UI: stocks, rows/elements, display, limits |
| 10 | Clock, timezone, night mode (dim or off), display power, touch to wake |
| 11 | Wi-Fi backend (nmcli), captive-portal window, a block on cross-site requests to the API |
| 12 | Wi-Fi settings screen with the hotel login flow and the "Klar" bar |
| 13 | In-app update check and install button, UI health handshake, touch calibration screen |
| 14 | Root updater: Ed25519-signed releases, atomic switch, health wait, rollback (also after a power cut), release tooling |

Test counts at the last run on the PC:
- backend: 438 passed, 3 skipped (the skipped tests need Linux)
- frontend: 121 passed
- updater: 146 passed, 8 skipped (real symlink, FIFO and file-mode tests that only run on the Pi)
- release tools: 14 passed

## In progress

- **Task 15, deployment.** This covers `deploy/`: the installer, systemd units, sway/kiosk config, polkit, sudoers, the key-only SSH drop-in and the README. It is built, and the review found no way it could brick the Pi. A fix round was running when this note was written. It covers:
  - no root writes in paths the app user owns;
  - a stricter SSH key check, so a broken key cannot lock the owner out;
  - a test that runs the polkit rule itself, not just its text.

  If the fix commit is not on this branch yet, that round has not landed. Do not run `install.sh` on a Pi until Task 15 is marked done here.

## Not done

- **Task 16:** end-to-end smoke test on the PC (Playwright, 1280×800).
- **Task 0, steps 3–6: hardware spike on the real Pi.** It needs a separate SD card, not the PyroTV card. Everything that depends on the hardware was built against assumptions marked `Antaget (PC) — verifiera på Pi` in `docs/spike-results.md` and in the "Verifiera på Pi" checklist in `deploy/README.md`:
  - placement of the captive-portal window, and the Chromium `--app` app_id;
  - the on-screen keyboard (`wvkbd`) over the portal window;
  - NetworkManager profiles bind-mounted on `/data`;
  - touch wake while the HDMI output is off;
  - nmcli output formats (the terse parsing and the per-profile SSID query);
  - the symlink switch under power loss.
- **Task 17:** install on the Pi, the acceptance test and the first signed release.
- **Final review of the whole branch.** It must also check the whole branch against the Global Constraints in the plan.
- Merging `build/v0.1` into `main`.

## Waiting on the owner

1. **OK to generate the release signing key** on the PC. The private key stays outside the repo, and only `deploy/release-key.pub` is committed. Until then, `install.sh` works but in-app updates stay off. It prints a warning about this.
2. **A spare SD card with Raspberry Pi OS Lite 64-bit (Bookworm)** and the owner's SSH public key, plus the Pi's address and user name. Claude never types passwords. The owner types any Wi-Fi password.

## Known minor items left for the final review

These are recorded in the build log; none of them blocks a first install.
- Yahoo: the symbol is not URL-encoded in requests, and a rate limit can starve the symbols at the end of the list.
- Wi-Fi:
  - the password is visible in the process list while nmcli runs;
  - old enterprise profiles pile up after "Byt lösenord";
  - every `GET /api/wifi` makes one nmcli call per saved profile.
- The API accepts an Origin on any port of 127.0.0.1/localhost. It should match the Host instead.
- Night mode: at the October daylight-saving change, a night window that ends between 02:00 and 03:00 switches twice. This is accepted and pinned by a test.
- Updater:
  - an interrupted rollback reports a generic message;
  - `install-local` allows downgrades.
