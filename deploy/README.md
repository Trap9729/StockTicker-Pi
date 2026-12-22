# StockTicker deployment (Raspberry Pi 4B, Raspberry Pi OS Lite 64-bit Bookworm)

This folder turns a fresh Raspberry Pi OS Lite card into the StockTicker kiosk:
it boots straight into the board, survives power cuts (read-only root plus a
separate writable `/data` partition), updates itself from signed GitHub
releases with automatic rollback, and is administered over SSH with keys only.

> **Status: written on a PC, NOT yet run on a Pi.** The structure is copied
> from PyroTV's `deploy/` (owner-tested on the same screen and Pi model), but
> everything specific to StockTicker still has to be checked on the real
> hardware. Go through [Verifiera på Pi](#verifiera-på-pi) during the Pi
> spike and the acceptance test (plan Task 17); write results into
> `docs/spike-results.md`.

## Files

| File | Installed to | Purpose |
|---|---|---|
| `install.sh` | run from the checkout | One-shot, idempotent installer (`--dry-run`, `--yes`, `--dev`, ...) |
| `stockticker.service` | `/etc/systemd/system/` | Backend: `uvicorn --app-dir /data/app/current/backend stockticker.main:app --factory` on `127.0.0.1:8080` as user `stockticker` |
| `stockticker-updater.service` | `/etc/systemd/system/` | Root oneshot started by the app: installs the requested release (`python3 -m stockticker_updater install`) |
| `stockticker-updater-verify.service` | `/etc/systemd/system/` (enabled) | Root oneshot at boot: settles an update a power cut interrupted (`verify-pending`) |
| `stockticker.env.example` | `/etc/stockticker.env` | Paths, update repository, sway output, session sockets |
| `sway.conf` | `/opt/stockticker/deploy/` (used in place: `sway -c`, root-owned) | Kiosk compositor: output, touch mapping, window rules (kiosk + portal) |
| `bash_profile` | `/home/stockticker/.bash_profile` (copied by `stockticker` itself) | On tty1: sets `SWAYSOCK`, starts `sway -c /opt/stockticker/deploy/sway.conf` |
| `kiosk.sh` | `/opt/stockticker/deploy/` | Waits for the backend, keeps Chromium running |
| `offline.html` | `/opt/stockticker/deploy/` | Static page Chromium shows if the backend is not up after ~90 s; retries every 5 s |
| `touch-calibrate.py` | `/opt/stockticker/deploy/` | Touch calibration (Settings > System > Kalibrera, or over SSH), saved to `/data/touch-calibration.conf` |
| `overlay.sh` | `/opt/stockticker/deploy/` | `status` / `enable` / `disable` the read-only root |
| `50-stockticker.rules` | `/etc/polkit-1/rules.d/00-stockticker.rules` | User `stockticker` may manage Wi-Fi with `nmcli` and start (only start) the updater unit |
| `stockticker.sudoers` | `/etc/sudoers.d/stockticker` (0440) | Exactly `iw reg set XX` (Wi-Fi country) |
| `sshd-keyonly.conf` | `/etc/ssh/sshd_config.d/10-stockticker.conf` | No password login (only installed if you have a key) |
| `nm-connectivity.conf` | `/etc/NetworkManager/conf.d/stockticker-connectivity.conf` | Connectivity check, so hotel login pages are detected |
| `chromium-policy.json` | `/etc/chromium{,-browser}/policies/managed/stockticker.json` | No password manager, autofill or translate bubble |
| `release-key.pub` | `/etc/stockticker/release-key.pub` | Public release-signing key. **Not created yet** (see [Making a release](#making-a-release)) |

Also installed: the updater package (`updater/stockticker_updater`) to
`/opt/stockticker-updater/`, and `/etc/stockticker/deploy-level` (`1`).

## How it fits together

- **One user for the appliance: `stockticker`** (groups `video`, `render`,
  `input`, `netdev`; no password, no SSH). tty1 logs in automatically as
  `stockticker` and `~/.bash_profile` runs
  `sway -c /opt/stockticker/deploy/sway.conf` (nothing in `~/.config`; the
  installer does no root file operation in that home), which starts `kiosk.sh`
  (Chromium `--app=http://127.0.0.1:8080/`: a window without browser UI that
  fills the screen as the only tiled window; deliberately not fullscreen, so
  the floating hotel-login window can draw above it). `input` is needed because the
  app reads the touchscreen itself (touch wakes the screen at night).
- **The backend is a system service running as that same user**, bound to
  `127.0.0.1` only (the app also checks the Host header). It reaches the sway
  session through `/etc/stockticker.env`: `XDG_RUNTIME_DIR=/run/user/<uid>`,
  `WAYLAND_DISPLAY=wayland-1` and `SWAYSOCK=/run/user/<uid>/sway-ipc.sock`.
  `.bash_profile` exports the same `SWAYSOCK` before starting sway (sway then
  uses that path instead of one with its pid in it). `loginctl enable-linger`
  makes `/run/user/<uid>` exist from boot. If the app stops while night mode
  has the screen off, `ExecStopPost` turns every output back on.
- **The app lives on `/data`**, not in the root: `/data/app/releases/<version>/`
  (code + its own venv), `/data/app/current` -> the active release, switched
  atomically by the updater. The **updater** lives in the read-only root
  (`/opt/stockticker-updater`, system `python3` + apt `python3-cryptography`),
  so a broken release can never break the rollback.
- **Updates**: the app writes `/data/update/request.json` and runs
  `systemctl start --no-block stockticker-updater.service` (allowed by the
  polkit rule, nothing else is). The updater downloads, checks the Ed25519
  signature with `/etc/stockticker/release-key.pub`, builds, switches,
  restarts the app and waits for the UI to report healthy; otherwise it
  switches back. At boot `stockticker-updater-verify.service` finishes any
  update a power cut interrupted.
- **Storage**: `/` is a read-only overlay (writes go to RAM and vanish on
  reboot); `/boot/firmware` is read-only; `/data` is ext4
  (`noatime,commit=30`). The journal is in RAM (32 MB), swap is zram.
  Wi-Fi profiles live in `/data/network/system-connections`, bind-mounted over
  `/etc/NetworkManager/system-connections` before NetworkManager starts.
- **Ownership on `/data`**: `/data` itself `root:stockticker 1775` (the app
  replaces `settings.json` atomically, i.e. creates a temp file next to it; the
  sticky bit stops it from renaming root's directories); `/data/app` root;
  `/data/network/system-connections` root 0700. `/data/update`, `/data/cache`,
  `settings.json(.bak)` and `touch-calibration*.conf` are created by
  `stockticker` itself (`runuser`). Root never creates, chowns, chmods or
  writes the app's paths; it refuses a symlink, or a directory it does not
  own, where it expects one of its own directories, and stops (instead of
  chowning) if `update/` or `cache/` exists but is not `stockticker`'s.
- **Security**: SSH with keys only; the app can only start the updater unit
  (polkit) and set the Wi-Fi country (`sudo iw reg set XX`); Chromium stores
  no passwords or autofill data (hotel logins on a device in public places).
  The settings are open to anyone at the touchscreen, by design.
  **Accepted residual risk**: the polkit rule gives `stockticker`
  NetworkManager's `settings.modify.system`, so the app user (and so anyone
  who takes over the app) can add, change or delete *any* system connection,
  including Wi-Fi profiles with their passwords and, in principle, wired or
  VPN profiles. The Wi-Fi screen needs it (saving, forgetting and
  prioritising networks); NetworkManager has no narrower action for that.
- **System time** is UTC; the app shows the time zone chosen in its settings.

## Which OS image

**Raspberry Pi OS Lite 64-bit, Debian 12 "Bookworm" (the Legacy image).** The
installer refuses any other release (`VERSION_CODENAME` must be `bookworm`;
`--allow-other-os` overrides it, untested). The current Imager default is
Trixie, which differs in exactly what this installer relies on (first-boot
resize, Imager customisation via cloud-init, packages). PyroTV's
`deploy/README.md`, section "Which OS image", has the details and sources.

In **Raspberry Pi Imager**: *Choose OS* -> **Raspberry Pi OS (other)** ->
**Raspberry Pi OS (Legacy, 64-bit) Lite** (Debian Bookworm). After the first
boot `grep VERSION_CODENAME /etc/os-release` must print `bookworm`.

## Install from scratch

1. **Flash a SEPARATE SD card**: not the PyroTV card (that one stays as it
   is). Use the Bookworm Legacy image above. In the Imager's OS customisation:
   - user name of your choice; the Imager also asks for a password. Choose it
     yourself and keep it to yourself: the installer never needs it, and
     nobody (not Claude, not a script) should ask you for it;
   - **SSH: enable, "Allow public-key authentication only"**, and paste your
     PC's public key. On Windows it is `%USERPROFILE%\.ssh\id_ed25519.pub`
     (create it once with `ssh-keygen -t ed25519` in PowerShell if it does not
     exist). Only the `.pub` file is ever copied anywhere;
   - Wi-Fi for the install (or plug in Ethernet): the install downloads
     packages and Python wheels, so it needs internet.
2. **Before the first boot, stop the root partition from filling the card.**
   Re-insert the card in the PC and open `cmdline.txt` on the `bootfs`
   partition (one single line). Delete the token

   ```
   init=/usr/lib/raspberrypi-sys-mods/firstboot
   ```

   and nothing else; keep it one line; save. Otherwise Bookworm grows the root
   partition to the whole card on the first boot and there is no room for
   `/data`. `install.sh` later grows the root to 12 GiB and puts `/data` in the
   rest. (Side effects, from PyroTV's README: SSH host keys are still
   generated; the Imager's `firstrun.sh` still runs, do not remove its
   `systemd.run=...` tokens. If you find a `custom.toml` instead of
   `firstrun.sh`, see PyroTV's README step 2.)
3. **Boot** the Pi with the card, wait a minute, then from the PC:
   `ssh <user>@<pi address>` (it must log in with your key, without asking for
   a password).
4. **Get the code onto the Pi**:

   ```
   sudo apt-get update && sudo apt-get install -y git
   git clone https://github.com/<owner>/StockTicker-Pi.git ~/StockTicker-Pi
   ```

   (or copy the folder from the PC with `scp -r`). The installer reads the
   update repository from the clone's `origin`; with a copied folder pass
   `--repo <owner>/StockTicker-Pi`.
5. **Look at the plan first** (changes nothing):

   ```
   cd ~/StockTicker-Pi
   sudo ./deploy/install.sh --dry-run
   ```

   Run as root, the dry run also reads the real partition table and prints the
   exact `sfdisk` commands it would run.
6. **Install**:

   ```
   sudo ./deploy/install.sh            # asks you to type YES before partitioning
   sudo ./deploy/install.sh --yes      # no question (non-interactive)
   sudo ./deploy/install.sh --dev      # keep the SD card writable (development)
   ```

   Other options: `--disk /dev/mmcblk0`, `--root-size 12GiB`, `--country SE`,
   `--hostname stockticker`, `--repo owner/name`. Re-running is safe.
   Read the summary at the end: it repeats every warning (for example a
   missing release key or SSH password login left on). It is also printed
   when a step fails half-way, then marked FAILED: do not reboot, fix the
   error and re-run.
7. **Reboot**: `sudo reboot`. The touchscreen shows the board. Then check over
   SSH:

   ```
   sudo /opt/stockticker/deploy/overlay.sh status   # / overlay, /data ext4 on mmcblk0p3
   readlink /data/app/current                       # releases/0.1.0
   curl -s 127.0.0.1:8080/api/health                # {"ok":true,...}
   ss -ltn | grep 8080                              # 127.0.0.1:8080 only
   ssh -o PreferredAuthentications=password <user>@<pi>   # from the PC: must be refused
   ```

8. **Touch**: if taps land in the wrong place, Settings > System >
   Kalibrera (or over SSH: `sudo -u stockticker SWAYSOCK=/run/user/$(id -u stockticker)/sway-ipc.sock python3 /opt/stockticker/deploy/touch-calibrate.py`).

### What the installer does, in order

1. Preflight: the checkout is complete; Linux, root, aarch64; stops unless
   `VERSION_CODENAME` is `bookworm`; stops while the overlay is on.
2. The data partition (below): grow the root, create `/data`, `/etc/fstab`,
   mount. First, because the root is still the size of the OS image.
3. `apt-get install`: `sway`, Chromium (`chromium-browser` if the Pi
   repository offers it, else `chromium`), `wvkbd`, `network-manager`,
   `polkitd`, `iw`, `python3-venv`, `python3-cryptography`, `curl`, `rsync`,
   `parted`, `e2fsprogs`, `util-linux`, `dbus-user-session`,
   `fonts-dejavu-core`, `zram-tools`, `overlayroot` (not with `--dev`).
4. User `stockticker`, its groups, `loginctl enable-linger`; the `/data`
   directories and their owners.
5. `/etc/stockticker.env` (kept if it exists; uid and repository filled in).
6. The updater to `/opt/stockticker-updater`; `/etc/stockticker/release-key.pub`
   (if `deploy/release-key.pub` exists, else a warning) and `deploy-level`.
7. `deploy/` to `/opt/stockticker/deploy`; the three systemd units.
8. polkit rule, sudoers (checked with `visudo -c` first), Chromium policy,
   journald in RAM, zram, UTC + timesyncd.
9. NetworkManager: connectivity check, the current Wi-Fi profiles copied to
   `/data/network/system-connections`, the bind mount in `/etc/fstab`.
10. SSH key-only, **only if** the user who ran `sudo` has a key in
    `~/.ssh/authorized_keys` that `ssh-keygen -l` accepts, and that file,
    `~/.ssh` and the home directory belong to that user (or root) and are not
    writable by group or others (what sshd's StrictModes checks). Otherwise a
    warning says which check failed, and password login stays on.
11. Kiosk session (autologin; `.bash_profile` copied by `stockticker` itself
    from `/opt/stockticker/deploy/bash_profile`), host name, Wi-Fi country.
12. The app: `python3 -m stockticker_updater install-local --source <checkout>`
    (builds `/data/app/releases/<VERSION>` with its venv and switches
    `current`; skipped with a warning if the installed app is newer than the
    checkout), then starts it.
13. **Last**: the read-only root and boot partition (`overlay.sh enable`), so
    everything above is already on the card. Skipped with `--dev`.

### The data partition

Same rules as PyroTV (owner-tested): only ever on the card holding the
running root (`/` must be partition 2 of `--disk`); MBR with p1 FAT, p2 root
and optionally p3. An existing p3 (ext4, label `data`) is reused and never
reformatted; anything else on p3 stops the installer. With only p1 and p2,
after the plan and `YES` (or `--yes`) it saves the table to
`/root/stockticker-ptable-<date>.sfdisk`, grows p2 with `sfdisk -N 2`, appends
p3, runs `partx -u` + `resize2fs`, and formats p3 only if `blkid -p` finds
nothing on it. `/etc/fstab` gets
`UUID=<uuid> /data ext4 defaults,noatime,commit=30,nofail 0 2` (UUID so a USB
stick called "data" never becomes `/data`; `nofail` so a broken `/data` still
boots far enough for SSH). Before each change to `/etc/fstab` the old file is
kept: `/etc/fstab.stockticker-data.bak` (from before the `/data` line, the
original) and `/etc/fstab.stockticker-nm.bak` (from before the Wi-Fi bind
mount line).

## Logs, restart, recovery

- Backend: `journalctl -u stockticker -f`; updater:
  `journalctl -u stockticker-updater -u stockticker-updater-verify`;
  sway/Chromium/kiosk: `journalctl -t sway`. The journal is in RAM and starts
  empty on every boot.
- Restart the backend: `sudo systemctl restart stockticker`. Restart the kiosk
  browser: `sudo pkill -u stockticker -f -- --user-data-dir=/tmp/chromium-kiosk`.
  Restart the whole session: `sudo systemctl restart getty@tty1`.
- App versions: `ls /data/app/releases`, `readlink /data/app/current`; update
  status: `cat /data/update/status.json`.
- If the backend does not answer within ~90 s after boot, the kiosk shows
  "StockTicker startar inte" (`deploy/offline.html`), which retries every 5 s.
  Usual cause: `/data` did not mount (`findmnt /data`).
- If the Pi does not come up at all: put the card in a PC and remove
  `overlayroot=tmpfs:recurse=0` from `cmdline.txt` on `bootfs`.

## Making a release

Done on the owner's PC; see `tools/release/make_release.py` for details.

1. **Once: the signing key** (needs the owner's go-ahead, ledger ruling R6;
   not done yet). `python tools/release/keygen.py --out %USERPROFILE%\.stockticker\release-key`
   writes the private key outside the repository and `deploy/release-key.pub`
   into it. Commit only `deploy/release-key.pub`. Then get it onto the Pi
   with the OS-level procedure below (until then `install.sh` warns
   "Uppdateringar via appen är avstängda tills release-nyckeln finns" and the
   updater refuses every download).
2. **Each release**: bump `VERSION`, commit, then from a clean checkout:

   ```
   python tools/release/make_release.py --key %USERPROFILE%\.stockticker\release-key --dry-run
   python tools/release/make_release.py --key %USERPROFILE%\.stockticker\release-key
   ```

   It builds `dist/stockticker-<v>.tar.gz`, signs it, checks the signature
   against `deploy/release-key.pub` and publishes a GitHub release with `gh`.
   On the device: Settings > Uppdatering > "Sök efter uppdatering".
3. A release that needs something new in the OS (packages, units, ...) must
   raise `deploy_level` in `release.json` above the device's
   `/etc/stockticker/deploy-level`; the device then shows "Kräver
   systemuppdatering via SSH" instead of installing it. Raise `DEPLOY_LEVEL`
   in `install.sh` in the same change, and apply it with the procedure below.

## OS-level changes (overlay on)

While the overlay is active, every change to `/` (`/etc/stockticker.env`,
`/opt/...`, packages) is lost at the next reboot; `/data` is not affected.
App updates do not need this; changes to the OS, the units, the updater, the
release key or `/etc/stockticker.env` do:

```
sudo /opt/stockticker/deploy/overlay.sh disable && sudo reboot
# ...after the reboot, root is writable:
cd ~/StockTicker-Pi && git pull
sudo ./deploy/install.sh            # re-applies everything; /data is reused
#   (or edit /etc/stockticker.env, apt upgrade, ...)
sudo ./deploy/overlay.sh enable && sudo reboot
```

(`install.sh` itself ends with `overlay.sh enable`, so the last line is only
needed after manual edits or with `--dev`.) Always use `overlay.sh`, not
`raspi-config`'s menu: the installer sets `overlayroot=tmpfs:recurse=0`, which
`raspi-config` cannot switch off. **Why `recurse=0`**: overlayroot's default
puts an overlay on every filesystem in `/etc/fstab`, which would make `/data`
(and the Wi-Fi profiles) silently non-persistent. `/boot/firmware` stays
read-only after one `disable`; for `apt upgrade` (kernel updates write there)
run `overlay.sh disable` once more after the first reboot.

## Verifiera på Pi

Nothing below has run on hardware. Tick each item during the Pi spike /
Task 17 and fix the files here where reality differs. Items marked R9 are
assumptions made on the PC (`docs/spike-results.md`, "Antaget (PC)").

- [ ] **OS release** `bookworm`; card prep (no `firstboot` token) keeps the
      root small; SSH with the Imager key works.
- [ ] **Partitioning + overlay**: `lsblk` shows p2 = 12 GiB, p3 = the rest;
      after reboot `findmnt /` is `overlay`, `findmnt /data` is `ext4` (rw),
      `/boot/firmware` is `ro`; re-running the installer reuses p3.
- [ ] **Install checks** (Task 17 step 1): `readlink /data/app/current` ->
      `releases/0.1.0`; `curl -s 127.0.0.1:8080/api/health`; `ss -ltn` shows
      `127.0.0.1:8080` only; password SSH is refused.
- [ ] **sway IPC socket** (R9): `ls /run/user/$(id -u stockticker)` shows
      `sway-ipc.sock` and `wayland-1`; `sudo -u stockticker
      SWAYSOCK=/run/user/$(id -u stockticker)/sway-ipc.sock swaymsg -t get_outputs` works.
- [ ] **Kiosk window** (R9): the board is a Chromium `--app` window, NOT
      fullscreen (`swaymsg -t get_tree`: app_id `stockticker-kiosk`,
      `"fullscreen_mode": 0`, rect 1280x800 at 0,0). It shows no title bar,
      tabs or address bar, and fills the whole screen. If the app_id is
      `chromium`/`chromium-browser` instead (Chromium ignoring `--class`), fix
      the sway rules (never with a `^chromium` match, which would also catch
      the portal).
- [ ] **Chromium `--app` app_ids** (R9): Chromium may ignore `--class` for
      `--app` windows and name them after the URL instead, in the style
      `chrome-<host>__<path>-Default` (e.g. `chrome-127.0.0.1__-Default` for
      the board; the port may appear in it too). Read the real app_id of all
      three windows: the board, the offline page (`file://`, shown when the
      backend is down) and the portal window
      (`swaymsg -t get_tree | grep app_id`). If they are of that style, try in
      `sway.conf` (and re-check with `get_tree`):

      ```
      for_window [app_id="^chrome-127\.0\.0\.1"] move to output HDMI-A-1
      for_window [app_id="^chrome-(?!127\.0\.0\.1)"] floating enable, resize set 1280 720, move position 0 80
      ```

      The second (portal) rule must not catch the board or the offline page:
      if the offline page's app_id does not start with `chrome-127.0.0.1`,
      add it to the lookahead as well, e.g.
      `^chrome-(?!127\.0\.0\.1|__opt_stockticker)`.
- [ ] **Portal window app_id and rules** (R9): with a captive-portal network
      (or a phone hotspot with a portal), "Logga in på nätverket" opens a
      window with app_id `stockticker-portal`, floating at 0,80 sized
      1280x720, drawn above the tiled kiosk window and under the kiosk's
      "Klar" bar, which stays visible and tappable. "Klar" closes it.
- [ ] **wvkbd** (R9): `wvkbd-mobintl` appears above the portal window, types
      into its fields (å ä ö), and disappears with "Klar".
- [ ] **NM bind mount** (R9): after reboot `findmnt /etc/NetworkManager/system-connections`
      shows `/data/network/system-connections`; a network added from the
      screen survives two reboots; the Imager's install Wi-Fi was copied
      there; the Pi boots (and SSH works) with `/data` unplugged/broken.
- [ ] **nmcli SSID query** (R9): `nmcli -e no -g 802-11-wireless.ssid connection show <uuid>`
      as user `stockticker` prints the SSID (also with spaces, `:`, å ä ö);
      saved networks match the scan list.
- [ ] **polkit** (R9): scanning, connecting, forgetting, prioritising and
      "Sök efter uppdatering" > "Installera" work from the app without "Not
      authorized" in `journalctl -u stockticker`; `sudo -u stockticker
      systemctl restart stockticker-updater.service` is refused. Trim the NM
      action list to what is really asked for.
- [ ] **Wi-Fi country**: changing it in the settings runs `sudo -n iw reg set`
      without a password prompt (`iw reg get`).
- [ ] **Touch wakes the screen while off** (R9): set a night window; the
      output goes off (`swaymsg output HDMI-A-1 power off`); a tap wakes it
      (TouchWaker reads `/dev/input/event*`, group `input`). After
      `sudo systemctl restart stockticker` during "off", the screen comes back
      on (`ExecStopPost`).
- [ ] **Calibration from the app**: Settings > System > Kalibrera shows the
      crosses in order top-left, top-right, bottom-right, bottom-left;
      `/data/touch-calibration.conf` is written and applied; "Avbryt" leaves
      the old calibration.
- [ ] **Symlink switch under power loss** (R9, spike step 6): pull the power
      during an update's `waiting_health`; the device boots on a working
      version, `verify-pending` settles it (`journalctl -u
      stockticker-updater-verify`), and the verify unit runs only after the
      kiosk is up (boot-to-board time well under its 90 s health wait).
- [ ] **Power pull** 5x: idle, while saving settings, while connecting
      Wi-Fi. Every boot comes back to the board with settings intact.
- [ ] **Chromium**: no password-save or translate bubble
      (`chrome://policy` lists `/etc/chromium*/policies/managed/stockticker.json`);
      which package is installed (`chromium-browser` or `chromium`).
- [ ] **Service hardening** (`ProtectSystem=full`, `PrivateTmp`) breaks
      nothing: Wi-Fi, portal window, calibration, screen power, update.
- [ ] **zram** active (`swapon --show`), `dphys-swapfile` disabled; time
      zone UTC; time syncs (`timedatectl`).
