#!/usr/bin/env bash
# StockTicker appliance installer for Raspberry Pi OS Lite 64-bit (Bookworm), Pi 4B.
#
#   sudo ./deploy/install.sh [--dry-run] [--yes] [--dev] [options]
#
#   --dry-run          print every step and command, change nothing (needs no
#                      root and no Linux tools; reads the disk only if it can)
#   --yes              do not ask before changing the partition table
#   --dev              development mode: skip the read-only overlay root and
#                      read-only boot partition (the SD card stays writable)
#   --disk DEV         the card holding root (default /dev/mmcblk0)
#   --root-size N      grow the root partition to N GiB (default 12)
#   --country CC       Wi-Fi regulatory country (default SE)
#   --hostname NAME    host name, for ssh NAME.local (default stockticker)
#   --repo OWNER/NAME  GitHub repository the app checks for updates
#                      (default: the checkout's git remote "origin")
#   --allow-other-os   run on a release other than Bookworm (UNTESTED; the
#                      installer refuses by default, see README "Which OS image")
#
# Idempotent: safe to re-run (that is also how OS-level changes are applied:
# see deploy/README.md). The data partition (/data, label "data") is created
# once and is NEVER reformatted. Read deploy/README.md first: the root
# partition must NOT have been expanded to fill the card (edit cmdline.txt
# before the first boot).
#
# Copied from PyroTV's installer (owner-tested on the same hardware) and trimmed.
# UNVERIFIED on this device: written on a PC; acceptance happens on the Pi.
set -euo pipefail

# --- settings -----------------------------------------------------------------
readonly APP_USER="stockticker"
readonly OPT_DIR="/opt/stockticker"
readonly UPDATER_DIR="/opt/stockticker-updater"
readonly ETC_DIR="/etc/stockticker"
readonly DATA_MNT="/data"
readonly DATA_LABEL="data"
readonly ENV_FILE="/etc/stockticker.env"
# OS level this installer provides; a release needing more is refused by the
# updater ("Kräver systemuppdatering via SSH"). Raise it when this file starts
# installing something new that releases depend on.
readonly DEPLOY_LEVEL=1
readonly MIN_DATA_GIB=4
readonly MIN_ROOT_GIB=6
readonly ALIGN=2048                 # sectors (1 MiB with 512-byte sectors)
# OS releases (/etc/os-release VERSION_CODENAME, space-separated) this installer
# was written and reviewed for. Anything else is refused (see --allow-other-os).
readonly ALLOWED_CODENAMES="bookworm"
# Wi-Fi profiles live on /data (the root is a RAM overlay). nofail: like /data
# itself, a failed mount must not drop the Pi into emergency mode (no SSH);
# NetworkManager then simply starts without the saved profiles.
readonly NM_ETC_DIR="/etc/NetworkManager/system-connections"
readonly NM_BIND_LINE="/data/network/system-connections /etc/NetworkManager/system-connections none bind,nofail,x-systemd.before=NetworkManager.service 0 0"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
readonly SCRIPT_DIR
SRC_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
readonly SRC_ROOT
# Public half of the release signing key (tools/release/keygen.py). Missing
# until the owner has created it: then app updates stay off (see install_keys).
KEY_SRC="$SCRIPT_DIR/release-key.pub"

DRY_RUN=0
ASSUME_YES=0
DEV_MODE=0
ALLOW_OTHER_OS=0
DISK="/dev/mmcblk0"
ROOT_SIZE_GIB=12
COUNTRY="SE"
NEW_HOSTNAME="stockticker"
REPO=""
APP_UID=""
WARNINGS=()

# --- helpers ------------------------------------------------------------------
log() { printf '\n==> %s\n' "$*"; }
info() { printf '    %s\n' "$*"; }
warn() { printf '    WARNING: %s\n' "$*" >&2; WARNINGS+=("$*"); }
die() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

# run CMD...: execute, or only print it in --dry-run.
run() {
    if (( DRY_RUN )); then
        printf '    [dry-run] %s\n' "$*"
    else
        printf '    + %s\n' "$*"
        "$@"
    fi
}

have() { command -v "$1" >/dev/null 2>&1; }

# write_file PATH MODE OWNER: write stdin to PATH (atomically), or print it.
write_file() {
    local path="$1" mode="$2" owner="$3" tmp
    if (( DRY_RUN )); then
        printf '    [dry-run] write %s (mode %s, owner %s):\n' "$path" "$mode" "$owner"
        sed 's/^/        | /'
        return 0
    fi
    install -d "$(dirname "$path")"
    tmp="$(mktemp "${path}.XXXXXX")"
    cat >"$tmp"
    chmod "$mode" "$tmp"
    chown "$owner" "$tmp"
    sync "$tmp"
    mv -f "$tmp" "$path"
    info "wrote $path"
}

# part_dev DISK N -> /dev/mmcblk0p2 or /dev/sda2
part_dev() {
    if [[ "$1" =~ [0-9]$ ]]; then printf '%sp%s' "$1" "$2"; else printf '%s%s' "$1" "$2"; fi
}

usage() {
    awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "$0"
    exit "${1:-0}"
}

valid_repo() { [[ "$1" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]]; }

parse_args() {
    while (( $# )); do
        case "$1" in
            --dry-run) DRY_RUN=1 ;;
            --yes|-y) ASSUME_YES=1 ;;
            --dev) DEV_MODE=1 ;;
            --allow-other-os) ALLOW_OTHER_OS=1 ;;
            --disk) DISK="${2:?--disk needs a value}"; shift ;;
            --root-size)
                ROOT_SIZE_GIB="${2:?--root-size needs a value}"; shift
                ROOT_SIZE_GIB="${ROOT_SIZE_GIB%GiB}"
                ROOT_SIZE_GIB="${ROOT_SIZE_GIB%G}"
                ;;
            --country) COUNTRY="${2:?--country needs a value}"; shift ;;
            --hostname) NEW_HOSTNAME="${2:?--hostname needs a value}"; shift ;;
            --repo) REPO="${2:?--repo needs a value}"; shift ;;
            -h|--help) usage 0 ;;
            *) die "unknown option: $1 (see --help)" ;;
        esac
        shift
    done
    [[ "$ROOT_SIZE_GIB" =~ ^[0-9]+$ ]] || die "--root-size must be a whole number of GiB, e.g. 12GiB"
    (( ROOT_SIZE_GIB >= MIN_ROOT_GIB )) || die "--root-size must be at least ${MIN_ROOT_GIB}GiB"
    [[ "$DISK" =~ ^/dev/[A-Za-z0-9]+$ ]] || die "--disk must look like /dev/mmcblk0"
    [[ "$NEW_HOSTNAME" =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$ ]] || die "invalid --hostname"
    [[ "$COUNTRY" =~ ^[A-Z]{2}$ ]] || die "--country must be a 2-letter code like SE"
    [[ -z "$REPO" ]] || valid_repo "$REPO" || die "--repo must look like owner/name"
}

overlay_active() {
    grep -q 'overlayroot=tmpfs' /proc/cmdline 2>/dev/null \
        || [[ "$(findmnt -no FSTYPE / 2>/dev/null || true)" == "overlay" ]]
}

# Hard stop unless the OS codename is one this installer was written and
# reviewed for. Trixie (Raspberry Pi OS since October 2025, Imager's default)
# differs in exactly what this script relies on: the first-boot resize
# (`resize` token + resize_early/rpi-resize.service instead of
# init=.../firstboot), Imager customisation (cloud-init) and package names.
check_os() {
    local codename="" pretty="unknown" allowed
    if [[ -r /etc/os-release ]]; then
        # shellcheck disable=SC1091
        codename="$(. /etc/os-release && printf '%s' "${VERSION_CODENAME:-}")"
        # shellcheck disable=SC1091
        pretty="$(. /etc/os-release && printf '%s' "${PRETTY_NAME:-unknown}")"
    fi
    info "OS: $pretty (VERSION_CODENAME=${codename:-?})"
    for allowed in $ALLOWED_CODENAMES; do
        if [[ "$codename" == "$allowed" ]]; then
            return 0
        fi
    done
    local msg="this installer supports only Raspberry Pi OS with VERSION_CODENAME in: $ALLOWED_CODENAMES
(this system: '${codename:-unknown}'). Re-flash the card with Raspberry Pi Imager:
  Raspberry Pi OS (other) -> Raspberry Pi OS (Legacy, 64-bit) Lite   (Debian 12 Bookworm)
See deploy/README.md, 'Which OS image'. To run anyway (untested): --allow-other-os"
    if (( ALLOW_OTHER_OS )); then
        warn "!!! --allow-other-os: '${codename:-unknown}' is NOT a tested release ($ALLOWED_CODENAMES).
             The first-boot resize, package names and overlay handling may differ. Continuing at your own risk."
    elif (( DRY_RUN )); then
        warn "a real run would STOP here: $msg"
    else
        die "$msg"
    fi
}

preflight() {
    log "Preflight"
    local f
    for f in VERSION release.json requirements.lock backend/pyproject.toml frontend/index.html \
             updater/stockticker_updater/main.py; do
        [[ -f "$SRC_ROOT/$f" ]] || die "cannot find $f in the checkout at $SRC_ROOT"
    done
    info "checkout: $SRC_ROOT (version $(tr -d '[:space:]' <"$SRC_ROOT/VERSION"))"
    if (( DRY_RUN )); then
        info "dry-run: nothing will be changed."
        if [[ "$(uname -s 2>/dev/null || true)" != "Linux" ]]; then
            info "not running on Linux: system checks skipped, plan shown with placeholders."
            return 0
        fi
    else
        [[ "$(uname -s)" == "Linux" ]] || die "this installer runs on the Raspberry Pi (Linux) only; try --dry-run"
        [[ "$(id -u)" -eq 0 ]] || die "run as root: sudo $0 $*"
    fi
    if overlay_active; then
        if (( DRY_RUN )); then
            warn "the overlay root filesystem is ACTIVE: a real run would refuse (changes would vanish on reboot)"
        else
            die "the overlay root filesystem is active, so every change would be lost on reboot.
Disable it first: sudo $SCRIPT_DIR/overlay.sh disable && sudo reboot"
        fi
    fi
    check_os
    [[ "$(uname -m)" == "aarch64" ]] || warn "expected aarch64 (64-bit Pi OS), got $(uname -m)"
}

# --- packages -------------------------------------------------------------------
chromium_package() {
    # Raspberry Pi OS has shipped its (hardware-accelerated) build as
    # `chromium-browser`, newer images as `chromium` (with chromium-browser as
    # a transitional package). Prefer chromium-browser when it exists so we
    # never swap the Pi build for plain Debian's.
    local p cand
    for p in chromium-browser chromium; do
        cand="$(apt-cache policy "$p" 2>/dev/null | awk '/Candidate:/ {print $2}')"
        if [[ -n "$cand" && "$cand" != "(none)" ]]; then
            printf '%s' "$p"
            return 0
        fi
    done
    printf 'chromium'
}

install_packages() {
    log "Installing packages (apt)"
    local chromium="chromium-browser|chromium"
    if (( ! DRY_RUN )); then
        run apt-get update
        chromium="$(chromium_package)"
    fi
    # curl: kiosk.sh waits for the app with it. polkitd: the polkit rule. iw: the
    # sudoers line (Wi-Fi country). wvkbd: on-screen keyboard of the portal window.
    local -a pkgs=(
        sway "$chromium" wvkbd
        network-manager polkitd iw
        python3-venv python3-cryptography
        curl rsync parted e2fsprogs util-linux
        dbus-user-session fonts-dejavu-core zram-tools
    )
    (( DEV_MODE )) || pkgs+=(overlayroot)
    run env DEBIAN_FRONTEND=noninteractive apt-get install -y "${pkgs[@]}"
}

# --- user -------------------------------------------------------------------------
create_user() {
    log "User $APP_USER"
    if (( ! DRY_RUN )) && id "$APP_USER" >/dev/null 2>&1; then
        info "user $APP_USER exists"
    else
        # No password: it only logs in through the tty1 autologin, never over SSH.
        run useradd --create-home --user-group --shell /bin/bash "$APP_USER"
    fi
    # input: the app reads /dev/input/event* itself (touch wakes the screen at
    # night; calibration). netdev: NetworkManager. video/render: sway + Chromium.
    local g
    local -a groups=()
    for g in video render input netdev; do
        if (( DRY_RUN )) || getent group "$g" >/dev/null; then
            groups+=("$g")
        else
            warn "group $g does not exist; $APP_USER not added to it"
        fi
    done
    if (( ${#groups[@]} )); then
        run usermod -aG "$(IFS=,; echo "${groups[*]}")" "$APP_USER"
    fi
    if (( DRY_RUN )) && ! id "$APP_USER" >/dev/null 2>&1; then
        APP_UID="<uid>"
    else
        APP_UID="$(id -u "$APP_USER")"
    fi
    info "$APP_USER uid=$APP_UID"
    # /run/user/<uid> exists from boot, before the autologin, so the app's
    # swaymsg / portal window find the session's sockets as soon as it is up.
    run loginctl enable-linger "$APP_USER"
}

# --- data partition -------------------------------------------------------------
# Globals filled by inspect_disk.
P_LABEL="" P1_TYPE="" P2_START=0 P2_SIZE=0 NPARTS=0 P3_START=0 P3_SIZE=0 DISK_SECTORS=0

inspect_disk() {
    local line node start size type n=0
    DISK_SECTORS="$(cat "/sys/block/$(basename "$DISK")/size")"
    [[ "$(blockdev --getss "$DISK")" == "512" ]] || die "$DISK does not use 512-byte sectors; refusing"
    while read -r line; do
        line="${line%$'\r'}"
        if (( n == 0 )); then
            P_LABEL="$line"
        else
            read -r node start size type <<<"$line"
            case "$node" in
                "$(part_dev "$DISK" 1)") P1_TYPE="$type" ;;
                "$(part_dev "$DISK" 2)") P2_START="$start"; P2_SIZE="$size"; [[ "$type" == "83" ]] || die "partition 2 has type $type, expected 83 (Linux)" ;;
                "$(part_dev "$DISK" 3)") P3_START="$start"; P3_SIZE="$size" ;;
                *) die "unexpected partition $node on $DISK; refusing to touch the disk" ;;
            esac
        fi
        n=$((n + 1))
    done < <(sfdisk --json "$DISK" | python3 -c '
import json, sys
t = json.load(sys.stdin)["partitiontable"]
print(t["label"])
for p in t.get("partitions", []):
    print(p["node"], p["start"], p["size"], p["type"])
')
    NPARTS=$((n - 1))
    [[ "$P_LABEL" == "dos" ]] || die "$DISK has a '$P_LABEL' partition table, expected 'dos' (MBR) as on Pi OS images"
    [[ "$P1_TYPE" =~ ^(b|c|e)$ ]] || die "partition 1 is not the FAT boot partition (type '$P1_TYPE')"
    (( P2_SIZE > 0 )) || die "no root partition 2 on $DISK"
    (( NPARTS == 2 || NPARTS == 3 )) || die "$DISK has $NPARTS partitions, expected 2 or 3"
}

describe_disk() {
    info "disk $DISK: $((DISK_SECTORS / 2048)) MiB, $NPARTS partitions ($P_LABEL)"
    info "root $(part_dev "$DISK" 2): start $P2_START, $((P2_SIZE / 2048)) MiB"
    if (( NPARTS == 3 )); then info "data $(part_dev "$DISK" 3): start $P3_START, $((P3_SIZE / 2048)) MiB"; fi
}

confirm_disk_change() {
    if (( DRY_RUN )); then
        info "[dry-run] a real run asks for confirmation here (or needs --yes)"
        return 0
    fi
    if (( ASSUME_YES )); then
        info "--yes given: proceeding"
        return 0
    fi
    if [[ -t 0 ]]; then
        local answer
        printf '\n    The partition table of %s will be changed as shown above.\n' "$DISK"
        printf '    Type YES (capitals) to continue: '
        read -r answer
        [[ "$answer" == "YES" ]] || die "aborted by user; nothing changed on $DISK"
    else
        die "disk changes need confirmation: re-run with --yes (after reading the plan with --dry-run)"
    fi
}

# Signature check: 0 = something is on the device, 1 = blank. Dies on errors.
has_signature() {
    # Plain `blkid -p` also prints PART_ENTRY_* lines (the partition table
    # entry), so even a blank partition "has output". Ask only for the
    # on-disk signature usage (filesystem, raid, crypto, ...).
    local rc=0 usage
    usage="$(blkid -p -o value -s USAGE "$1" 2>/dev/null)" || rc=$?
    case "$rc" in
        0) [[ -n "$usage" ]] && return 0 || return 1 ;;
        2) return 1 ;;
        *) die "blkid -p $1 failed (exit $rc)" ;;
    esac
}

format_data_partition() {
    local p3="$1"
    if (( ! DRY_RUN )) && has_signature "$p3"; then
        die "$p3 is not blank (blkid -p $p3 shows a signature): refusing to format it.
Inspect it with: sudo blkid -p $p3. If it is an old StockTicker data filesystem
(ext4, label '$DATA_LABEL'), just re-run this installer: it will be reused as is.
Only if its content is unwanted: sudo wipefs -a $p3, then re-run."
    fi
    run mkfs.ext4 -L "$DATA_LABEL" -m 1 "$p3"
}

wait_for_node() {
    local node="$1"
    for _ in $(seq 1 20); do
        [[ -b "$node" ]] && return 0
        sleep 0.5
    done
    die "the kernel does not show $node yet. Reboot (sudo reboot) and re-run the installer:
the new partition is in the table and will then be formatted."
}

setup_data_partition() {
    log "Data partition ($DATA_MNT, ext4, label $DATA_LABEL)"
    local p2 p3
    p2="$(part_dev "$DISK" 2)"
    p3="$(part_dev "$DISK" 3)"

    if (( DRY_RUN )) && { [[ "$(uname -s 2>/dev/null || true)" != "Linux" ]] || [[ ! -b "$DISK" ]] || [[ "$(id -u)" -ne 0 ]]; }; then
        info "cannot inspect $DISK here (not root / not the Pi). On the Pi the installer will:"
        info "  1. refuse unless / is $p2 and $DISK has exactly: p1 FAT boot, p2 ext4 root [, p3 ext4 label '$DATA_LABEL']"
        info "  2. if $p3 exists with label '$DATA_LABEL': reuse it untouched (never reformatted)"
        info "  3. otherwise, if the root already fills the card: abort (see README: cmdline.txt before first boot)"
        info "  4. otherwise (after --yes / typed YES):"
        info "       sfdisk --dump $DISK > /root/stockticker-ptable-<date>.sfdisk"
        info "       echo '<p2 start>,<${ROOT_SIZE_GIB} GiB in sectors>,83' | sfdisk --no-reread --wipe never --wipe-partitions never -N 2 $DISK"
        info "       echo '<p3 start>,<rest of card>,83' | sfdisk --no-reread --wipe never --wipe-partitions never --append $DISK"
        info "       partx -u $DISK; resize2fs $p2; mkfs.ext4 -L $DATA_LABEL -m 1 $p3 (only if blank)"
        add_fstab_and_mount "$p3"
        return 0
    fi

    # Root must be partition 2 of exactly this disk: this is what stops a
    # wrong --disk (say, a USB stick) from ever being touched.
    local root_src
    root_src="$(findmnt -no SOURCE /)"
    [[ "$root_src" == "$p2" ]] || die "/ is mounted from '$root_src', not $p2. Refusing to touch $DISK.
(--disk must name the card that holds the running root filesystem.)"
    [[ "$(lsblk -dno TYPE "$DISK")" == "disk" ]] || die "$DISK is not a whole disk"

    inspect_disk
    describe_disk

    if (( NPARTS == 3 )); then
        local label type
        label="$(blkid -p -o value -s LABEL "$p3" 2>/dev/null || true)"
        type="$(blkid -p -o value -s TYPE "$p3" 2>/dev/null || true)"
        if [[ "$label" == "$DATA_LABEL" && "$type" == "ext4" ]]; then
            info "$p3 is the existing data partition: reusing it untouched"
        elif [[ -z "$label$type" ]] && ! has_signature "$p3" \
            && (( P3_START >= P2_START + P2_SIZE )) && (( P3_START + P3_SIZE >= DISK_SECTORS - ALIGN )); then
            # A blank partition 3 filling the rest of the card: left by an
            # earlier run that stopped (e.g. kernel did not see it until reboot).
            info "$p3 is blank and fills the rest of the card (earlier interrupted run)"
            info "plan: resize2fs $p2; mkfs.ext4 -L $DATA_LABEL -m 1 $p3"
            confirm_disk_change
            run resize2fs "$p2"
            format_data_partition "$p3"
        else
            die "$p3 exists but is not an ext4 filesystem labelled '$DATA_LABEL' (label='$label' type='$type').
Refusing to touch it. Inspect with: sudo blkid -p $p3"
        fi
        add_fstab_and_mount "$p3"
        return 0
    fi

    # Two partitions: plan growing root to ROOT_SIZE_GIB and p3 in the rest.
    local target new_p2_size p3_start p3_size free_after min_data
    target=$(( ROOT_SIZE_GIB * 1024 * 1024 * 2 ))               # sectors
    min_data=$(( MIN_DATA_GIB * 1024 * 1024 * 2 ))
    free_after=$(( DISK_SECTORS - (P2_START + P2_SIZE) ))
    if (( P2_SIZE >= target )); then
        new_p2_size=$P2_SIZE
        info "root is already $((P2_SIZE / 2048)) MiB (>= ${ROOT_SIZE_GIB} GiB): it is not resized"
    else
        new_p2_size=$(( (target + ALIGN - 1) / ALIGN * ALIGN ))
    fi
    p3_start=$(( (P2_START + new_p2_size + ALIGN - 1) / ALIGN * ALIGN ))
    p3_size=$(( DISK_SECTORS - p3_start ))
    if (( free_after < min_data )) && (( P2_SIZE >= target )); then
        die "the root partition already fills the card ($((free_after / 2048)) MiB free after it):
Raspberry Pi OS expanded it on the first boot, so there is no room for $DATA_MNT.
Re-flash the card and, BEFORE the first boot, remove the token
    init=/usr/lib/raspberrypi-sys-mods/firstboot
from cmdline.txt on the boot partition (see deploy/README.md), then re-run."
    fi
    (( p3_size >= min_data )) || die "only $((p3_size / 2048)) MiB would be left for $DATA_MNT (minimum ${MIN_DATA_GIB} GiB); use a bigger card or a smaller --root-size"

    local backup
    backup="/root/stockticker-ptable-$(date +%Y%m%d-%H%M%S).sfdisk"
    info "plan for $DISK (sectors of 512 bytes):"
    info "  root $p2: start $P2_START, size $P2_SIZE -> $new_p2_size ($((new_p2_size / 2048)) MiB)"
    info "  data $p3: start $p3_start, size $p3_size ($((p3_size / 2048)) MiB), ext4 label '$DATA_LABEL'"
    info "commands:"
    info "  sfdisk --dump $DISK > $backup"
    if (( new_p2_size > P2_SIZE )); then
        info "  echo '$P2_START,$new_p2_size,83' | sfdisk --no-reread --wipe never --wipe-partitions never -N 2 $DISK"
    fi
    info "  echo '$p3_start,$p3_size,83' | sfdisk --no-reread --wipe never --wipe-partitions never --append $DISK"
    info "  partx -u $DISK; udevadm settle; resize2fs $p2"
    info "  mkfs.ext4 -L $DATA_LABEL -m 1 $p3   (only if blkid finds nothing on it)"
    confirm_disk_change

    if (( DRY_RUN )); then
        info "[dry-run] (the commands above would run now)"
    else
        sfdisk --dump "$DISK" >"$backup"
        info "partition table backup: $backup (restore: sfdisk --no-reread $DISK < $backup)"
        if (( new_p2_size > P2_SIZE )); then
            printf '%s,%s,83\n' "$P2_START" "$new_p2_size" | sfdisk --no-reread --wipe never --wipe-partitions never -N 2 "$DISK" \
                || die "sfdisk could not grow partition 2 (backup: $backup)"
        fi
        printf '%s,%s,83\n' "$p3_start" "$p3_size" | sfdisk --no-reread --wipe never --wipe-partitions never --append "$DISK" \
            || die "sfdisk could not add partition 3 (backup: $backup); reboot and re-run"
        partx -u "$DISK" || warn "partx -u $DISK failed; the kernel may need a reboot to see the changes"
        udevadm settle || true
        resize2fs "$p2" || warn "resize2fs $p2 failed: reboot, then run: sudo resize2fs $p2"
        wait_for_node "$p3"
        format_data_partition "$p3"
    fi
    add_fstab_and_mount "$p3"
}

add_fstab_and_mount() {
    local p3="$1" fs_uuid="<uuid of $1>"
    if (( ! DRY_RUN )); then
        fs_uuid="$(blkid -p -o value -s UUID "$p3")"
        [[ -n "$fs_uuid" ]] || die "cannot read the filesystem UUID of $p3"
    fi
    # UUID (not LABEL=data): a USB stick that happens to be labelled "data"
    # must never be mounted as /data at boot.
    # nofail: if /data is missing the Pi still boots (SSH works for repair)
    # instead of hanging in emergency mode with no keyboard attached;
    # stockticker.service Requires=data.mount, so the app does not start without it.
    local line="UUID=$fs_uuid  $DATA_MNT  ext4  defaults,noatime,commit=30,nofail  0  2"
    if (( ! DRY_RUN )) && awk '$1 !~ /^#/ && $2 == "'"$DATA_MNT"'" {found=1} END {exit !found}' /etc/fstab; then
        info "/etc/fstab already has an entry for $DATA_MNT (kept as is):"
        info "  $(awk '$1 !~ /^#/ && $2 == "'"$DATA_MNT"'"' /etc/fstab)"
    elif (( DRY_RUN )); then
        info "[dry-run] add to /etc/fstab (if no $DATA_MNT entry): $line"
    else
        # Pristine copy, from before this installer changed anything in fstab.
        cp -p /etc/fstab /etc/fstab.stockticker-data.bak
        printf '%s\n' "$line" >>/etc/fstab
        sync /etc/fstab
        info "added to /etc/fstab: $line (old file: /etc/fstab.stockticker-data.bak)"
    fi
    if [[ -L "$DATA_MNT" || ! -e "$DATA_MNT" ]]; then
        root_dir "$DATA_MNT" 0755 root      # the mount point (dies on a symlink)
    fi
    run systemctl daemon-reload
    if (( DRY_RUN )); then
        info "[dry-run] mount $DATA_MNT (via data.mount) if not mounted"
    elif ! mountpoint -q "$DATA_MNT"; then
        run mount "$DATA_MNT"
    fi
    if (( ! DRY_RUN )); then
        local src
        src="$(findmnt -no SOURCE "$DATA_MNT")"
        [[ "$src" == "$p3" ]] || die "$DATA_MNT is mounted from '$src', expected $p3; fix /etc/fstab"
    fi
}

# root_dir PATH MODE GROUP: create or fix one ROOT-owned directory on /data.
# /data is writable by the app's group, so the app user could have put a
# symlink or its own directory where root's directory is expected: refuse
# both instead of following or adopting them. A missing directory is made
# with mkdir (fails instead of following a symlink created in the meantime);
# once it is root's, the sticky bit on /data stops the app user from
# replacing it, so the chown/chmod after it hit the directory just checked.
root_dir() {
    local path="$1" mode="$2" group="$3" uid
    if [[ -L "$path" ]]; then
        die "$path is a symlink: refusing to touch it as root. Check what it points to, remove it, re-run."
    fi
    if [[ -e "$path" ]]; then
        [[ -d "$path" ]] || die "$path exists but is not a directory: refusing to touch it. Check it, remove it, re-run."
        uid="$(stat -c %u "$path")"
        [[ "$uid" == 0 ]] || die "$path is not owned by root (uid $uid): refusing to take it over.
       Check what is in it, remove it (or move it away), re-run."
    else
        run mkdir -m "$mode" "$path" || die "cannot create $path (did something else just create it?). Re-run."
    fi
    run chown -h "root:$group" "$path"
    run chmod "$mode" "$path"
}

# app_dir PATH: a directory the APP USER owns. Root never creates, chowns or
# chmods it (that would race with the app user, who can write in /data): the
# app user makes it itself. One that exists must already be the app user's.
app_dir() {
    local path="$1" owner
    if [[ -L "$path" ]]; then
        die "$path is a symlink: refusing to use it. Check what it points to, remove it, re-run."
    fi
    if [[ -e "$path" ]]; then
        [[ -d "$path" ]] || die "$path exists but is not a directory. Check it, remove it, re-run."
        owner="$(stat -c %U "$path")"
        [[ "$owner" == "$APP_USER" ]] || die "$path is not owned by $APP_USER (owner: $owner).
       The installer does not take it over as root. Check what is in it, then remove it
       (or move it away) and re-run; the app user then creates it fresh."
        return 0
    fi
    run runuser -u "$APP_USER" -- mkdir -p -m 0755 "$path" || die "$APP_USER could not create $path"
}

# Ownership on /data (see deploy/README.md, "How it fits together"):
#   /data                      root:stockticker 1775 (see below)
#   /data/app                  root (releases, current, pending.json, .lock: the updater's)
#   /data/update, /data/cache  stockticker, made by stockticker (request.json / quote cache)
#   /data/network/...          root 0700 (Wi-Fi secrets, setup_networkmanager)
#   settings.json(.bak), touch-calibration*.conf: created by the app user itself
# Root only ever creates or fixes its own directories (through root_dir); it
# never creates, chowns, chmods or writes any other path directly in /data.
setup_data_dirs() {
    log "Data directories in $DATA_MNT"
    # The app replaces settings.json atomically (temp file + rename in /data),
    # so its group may create files in /data. The sticky bit means it can only
    # rename or delete its OWN files there, never root's app/ (the code the root
    # updater runs) or network/ (Wi-Fi secrets).
    root_dir "$DATA_MNT" 1775 "$APP_USER"
    root_dir "$DATA_MNT/app" 0755 root
    root_dir "$DATA_MNT/app/releases" 0755 root
    app_dir "$DATA_MNT/update"
    app_dir "$DATA_MNT/cache"
    # sway.conf includes /data/touch-calibration*.conf: make sure one exists,
    # created by the app user (who rewrites it when calibrating), not by root.
    # touch leaves an existing file's content alone.
    run runuser -u "$APP_USER" -- touch "$DATA_MNT/touch-calibration.conf"
}

# --- configuration ----------------------------------------------------------------
# owner/name from [remote "origin"] in the checkout's .git/config (read directly:
# git as root refuses a repository owned by another user).
detect_repo() {
    local cfg="$SRC_ROOT/.git/config" url
    [[ -r "$cfg" ]] || return 0
    url="$(awk '/^\[remote "origin"\]/ {o = 1; next} /^\[/ {o = 0} o && $1 == "url" {print $3; exit}' "$cfg")"
    if [[ "$url" =~ github\.com[:/]([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)$ ]]; then
        url="${BASH_REMATCH[1]}"
        printf '%s' "${url%.git}"
    fi
}

setup_env_file() {
    log "Environment file $ENV_FILE"
    if (( ! DRY_RUN )) && [[ -f "$ENV_FILE" ]]; then
        info "$ENV_FILE exists: kept (only placeholders are filled in)"
    else
        run install -m 0644 -o root -g root "$SCRIPT_DIR/stockticker.env.example" "$ENV_FILE"
    fi
    run sed -i "s/@STOCKTICKER_UID@/$APP_UID/g" "$ENV_FILE"
    [[ -n "$REPO" ]] || REPO="$(detect_repo)"
    if [[ -n "$REPO" ]] && valid_repo "$REPO"; then
        info "update repository: $REPO (only filled in if STOCKTICKER_REPO is still empty)"
        run sed -i "s#^STOCKTICKER_REPO=\$#STOCKTICKER_REPO=$REPO#" "$ENV_FILE"
    else
        warn "no GitHub repository known: \"Sök efter uppdatering\" says \"Inget repo inställt\".
             Re-run with --repo OWNER/NAME (overlay off), or set STOCKTICKER_REPO in $ENV_FILE."
    fi
}

install_updater() {
    log "Updater -> $UPDATER_DIR (read-only root, system python3)"
    run install -d -m 0755 -o root -g root "$UPDATER_DIR"
    run rsync -a --delete --chown=root:root --chmod=D0755,F0644 --exclude __pycache__ --exclude '*.pyc' \
        "$SRC_ROOT/updater/stockticker_updater/" "$UPDATER_DIR/stockticker_updater/"
    # Compiled now: under the overlay root, bytecode written at run time would only land in RAM.
    run python3 -m compileall -q "$UPDATER_DIR/stockticker_updater"
}

install_keys() {
    log "Release key and deploy level ($ETC_DIR)"
    run install -d -m 0755 -o root -g root "$ETC_DIR"
    if [[ -f "$KEY_SRC" ]]; then
        run install -m 0644 -o root -g root "$KEY_SRC" "$ETC_DIR/release-key.pub"
    else
        # The updater then refuses every download (no key = no valid signature);
        # install-local below does not need it.
        warn "deploy/release-key.pub saknas: Uppdateringar via appen är avstängda tills release-nyckeln finns.
             When the owner has created it (tools/release/keygen.py) and committed the public key:
             overlay off, git pull, re-run install.sh, overlay on (deploy/README.md)."
    fi
    printf '%s\n' "$DEPLOY_LEVEL" | write_file "$ETC_DIR/deploy-level" 0644 root:root
}

install_deploy_files() {
    log "Deploy scripts -> $OPT_DIR/deploy"
    run install -d -m 0755 -o root -g root "$OPT_DIR"
    run rsync -a --delete --chown=root:root --chmod=D0755,F0644 --exclude __pycache__ --exclude '*.pyc' \
        "$SCRIPT_DIR/" "$OPT_DIR/deploy/"
    # Windows checkouts may lose the executable bit.
    run chmod 0755 "$OPT_DIR/deploy/install.sh" "$OPT_DIR/deploy/kiosk.sh" \
        "$OPT_DIR/deploy/overlay.sh" "$OPT_DIR/deploy/touch-calibrate.py"
}

install_units() {
    log "systemd units"
    sed "s/@STOCKTICKER_UID@/$APP_UID/g" "$SCRIPT_DIR/stockticker.service" \
        | write_file /etc/systemd/system/stockticker.service 0644 root:root
    write_file /etc/systemd/system/stockticker-updater.service 0644 root:root \
        <"$SCRIPT_DIR/stockticker-updater.service"
    write_file /etc/systemd/system/stockticker-updater-verify.service 0644 root:root \
        <"$SCRIPT_DIR/stockticker-updater-verify.service"
    run systemctl daemon-reload
    # The updater itself is started only by the app (polkit), never at boot.
    run systemctl enable stockticker.service stockticker-updater-verify.service
}

install_sudoers() {
    # A broken file in /etc/sudoers.d breaks sudo for everyone, and this Pi has
    # no root password: check it with visudo before it goes live. Files with a
    # "." in their name are ignored by sudo, so the staging copy is harmless.
    local stage=/etc/sudoers.d/stockticker.new
    if (( DRY_RUN )); then
        info "[dry-run] visudo -c -f $SCRIPT_DIR/stockticker.sudoers; install -m 0440 -> /etc/sudoers.d/stockticker"
        return 0
    fi
    install -m 0440 -o root -g root "$SCRIPT_DIR/stockticker.sudoers" "$stage"
    if ! visudo -c -q -f "$stage"; then
        rm -f "$stage"
        die "visudo -c rejected deploy/stockticker.sudoers; /etc/sudoers.d left unchanged"
    fi
    mv -f "$stage" /etc/sudoers.d/stockticker
    visudo -c -q || warn "visudo -c reports a problem in the sudoers configuration (not from this installer?)"
    info "installed /etc/sudoers.d/stockticker (0440)"
}

install_system_config() {
    log "System configuration (polkit, sudoers, Chromium policy, journald, swap, time)"
    # Installed as "00-": polkit stops at the first rule that decides, in
    # filename order, and on this hardware a "50-" rule was answered by an
    # earlier stock rule (found with PyroTV). See 50-stockticker.rules.
    run rm -f /etc/polkit-1/rules.d/50-stockticker.rules
    run install -D -m 0644 -o root -g root "$SCRIPT_DIR/50-stockticker.rules" /etc/polkit-1/rules.d/00-stockticker.rules

    install_sudoers

    # Chromium managed policy for the kiosk and the portal window: no password
    # manager or autofill (a hotel login must not be stored on a device in a
    # public place), no translate bubble. Debian's chromium reads
    # /etc/chromium/..., some Raspberry Pi builds /etc/chromium-browser/....
    local dir
    for dir in /etc/chromium/policies/managed /etc/chromium-browser/policies/managed; do
        run install -D -m 0644 -o root -g root "$SCRIPT_DIR/chromium-policy.json" "$dir/stockticker.json"
    done

    # Under the overlay root every write to / lands in RAM: keep the journal
    # in RAM on purpose, and small.
    write_file /etc/systemd/journald.conf.d/50-stockticker.conf 0644 root:root <<'EOF'
# StockTicker: journal in RAM only (the root filesystem is a RAM overlay anyway).
[Journal]
Storage=volatile
RuntimeMaxUse=32M
EOF

    # Swap: a swap FILE cannot live on the overlay root, so use compressed RAM
    # swap (zram) instead of dphys-swapfile.
    if (( DRY_RUN )) || [[ -f /etc/default/zramswap ]]; then
        run sed -i -E 's/^#?[[:space:]]*PERCENT=.*/PERCENT=50/; s/^#?[[:space:]]*ALGO=.*/ALGO=lz4/' /etc/default/zramswap
        run systemctl enable zramswap.service
    else
        warn "/etc/default/zramswap missing (zram-tools not installed?): no swap"
    fi
    if (( ! DRY_RUN )) && systemctl cat dphys-swapfile.service >/dev/null 2>&1; then
        run dphys-swapfile swapoff || true
        run dphys-swapfile uninstall || true
        run systemctl disable dphys-swapfile.service
    elif (( DRY_RUN )); then
        info "[dry-run] disable dphys-swapfile if present (swapoff, uninstall, systemctl disable)"
    fi

    # The system runs in UTC; the app shows the time zone chosen in its settings
    # (/etc/localtime cannot be changed for good on a read-only root).
    run timedatectl set-timezone UTC
    run systemctl enable systemd-timesyncd.service
}

setup_networkmanager() {
    log "NetworkManager: connectivity check, Wi-Fi profiles on $DATA_MNT"
    run install -D -m 0644 -o root -g root "$SCRIPT_DIR/nm-connectivity.conf" \
        /etc/NetworkManager/conf.d/stockticker-connectivity.conf
    root_dir "$DATA_MNT/network" 0755 root
    root_dir "$DATA_MNT/network/system-connections" 0700 root
    local nm_data="$DATA_MNT/network/system-connections"
    # Keep the profiles that exist now (e.g. the install Wi-Fi set in Imager),
    # so the Pi is still on the network after the reboot. (Inside root's own
    # network/ directory, which the app user cannot write.)
    if (( DRY_RUN )); then
        info "[dry-run] copy $NM_ETC_DIR/* to $nm_data (only if that is empty and not yet bind-mounted)"
    elif mountpoint -q "$NM_ETC_DIR"; then
        info "$NM_ETC_DIR is already the bind mount of $nm_data"
    elif [[ -z "$(ls -A "$nm_data")" ]]; then
        cp -a "$NM_ETC_DIR/." "$nm_data/"
        sync
        info "copied the existing profiles to $nm_data: $(ls "$nm_data" | tr '\n' ' ')"
    else
        info "$nm_data already has profiles: kept"
    fi
    # Antaget (PC) -- verifiera på Pi: the bind mount is in place before
    # NetworkManager starts, and profiles saved from the app survive reboots.
    if (( ! DRY_RUN )) && awk '$1 !~ /^#/ && $2 == "'"$NM_ETC_DIR"'" {found=1} END {exit !found}' /etc/fstab; then
        info "/etc/fstab already has an entry for $NM_ETC_DIR (kept as is)"
    elif (( DRY_RUN )); then
        info "[dry-run] add to /etc/fstab: $NM_BIND_LINE"
    else
        # Own name: must not overwrite the pristine fstab.stockticker-data.bak.
        cp -p /etc/fstab /etc/fstab.stockticker-nm.bak
        printf '%s\n' "$NM_BIND_LINE" >>/etc/fstab
        sync /etc/fstab
        info "added to /etc/fstab: $NM_BIND_LINE (active after the reboot; old file: /etc/fstab.stockticker-nm.bak)"
    fi
    run systemctl daemon-reload
    run systemctl enable NetworkManager.service
}

# ssh_path_problem USER PATH: prints why sshd (StrictModes) could refuse PATH
# for USER's key login, or nothing if it looks fine: owned by USER or root and
# not writable by group or others.
ssh_path_problem() {
    local user="$1" path="$2" owner="" mode=""
    read -r owner mode < <(stat -c '%U %a' "$path" 2>/dev/null || true) || true
    if [[ -z "$owner" || -z "$mode" ]]; then
        printf 'cannot read the owner and mode of %s' "$path"
    elif [[ "$owner" != "$user" && "$owner" != "root" ]]; then
        printf '%s is owned by %s (must be %s or root)' "$path" "$owner" "$user"
    elif (( (8#$mode & 8#022) != 0 )); then
        printf '%s is writable by group or others (mode %s; fix: chmod go-w %s)' "$path" "$mode" "$path"
    fi
}

# Key-only SSH, but only if the person installing can still get in afterwards:
# a key ssh-keygen accepts, in a file and directories sshd will read.
setup_ssh() {
    log "SSH: key-only login"
    local user="${SUDO_USER:-}" user_home="" keys path problem
    if [[ -z "$user" || "$user" == "root" ]]; then
        warn "cannot tell which user ran sudo: SSH password login left ON.
             Run the installer as 'sudo ./deploy/install.sh' from your own account."
        return 0
    fi
    user_home="$(getent passwd "$user" | cut -d: -f6 || true)"
    keys="$user_home/.ssh/authorized_keys"
    if [[ -z "$user_home" || -L "$keys" || ! -f "$keys" ]] || ! grep -Eqv '^[[:space:]]*(#|$)' "$keys"; then
        warn "$user has no key in $keys: SSH password login left ON.
             Add your PC's public key there (deploy/README.md, step 1) and re-run the installer."
        return 0
    fi
    if ! ssh-keygen -l -f "$keys" >/dev/null; then
        warn "ssh-keygen finds no valid key in $keys: SSH password login left ON.
             Put your PC's PUBLIC key there (one line, ssh-ed25519 ...) and re-run the installer."
        return 0
    fi
    for path in "$keys" "$user_home/.ssh" "$user_home"; do
        problem="$(ssh_path_problem "$user" "$path")"
        if [[ -n "$problem" ]]; then
            warn "$problem: sshd could refuse the key, so SSH password login is left ON.
             Fix it and re-run the installer."
            return 0
        fi
    done
    info "$user has a valid key in $keys: turning password login off"
    write_file /etc/ssh/sshd_config.d/10-stockticker.conf 0644 root:root <"$SCRIPT_DIR/sshd-keyonly.conf"
    if (( DRY_RUN )); then
        info "[dry-run] sshd -t && systemctl reload ssh.service"
    elif sshd -t; then
        run systemctl reload ssh.service
    else
        rm -f /etc/ssh/sshd_config.d/10-stockticker.conf
        warn "sshd -t rejected the configuration: removed 10-stockticker.conf, SSH password login stays ON"
    fi
}

setup_session() {
    log "Kiosk session: autologin on tty1 -> sway -> Chromium"
    local home="/home/$APP_USER"
    run systemctl set-default multi-user.target

    write_file /etc/systemd/system/getty@tty1.service.d/autologin.conf 0644 root:root <<EOF
# StockTicker: log in user $APP_USER on tty1 without a password; its
# ~/.bash_profile starts sway.
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin $APP_USER --noclear %I \$TERM
EOF

    # Root does no path operation inside the app user's home (the user owns it
    # and could have put symlinks there): the app user copies its own
    # .bash_profile from the root-owned deploy/ directory. That profile starts
    # sway with the root-owned /opt/stockticker/deploy/sway.conf (sway -c).
    run runuser -u "$APP_USER" -- install -m 0644 "$OPT_DIR/deploy/bash_profile" "$home/.bash_profile"
}

set_hostname() {
    log "Host name $NEW_HOSTNAME (ssh <user>@$NEW_HOSTNAME.local)"
    if (( ! DRY_RUN )) && [[ "$(hostname)" == "$NEW_HOSTNAME" ]]; then
        info "already $NEW_HOSTNAME"
    elif (( DRY_RUN )) || have raspi-config; then
        run raspi-config nonint do_hostname "$NEW_HOSTNAME"
    else
        run hostnamectl set-hostname "$NEW_HOSTNAME"
        warn "raspi-config not found: check /etc/hosts has 127.0.1.1 $NEW_HOSTNAME"
    fi
}

set_wifi_country() {
    log "Wi-Fi country $COUNTRY (default at boot; the app can change it)"
    if (( DRY_RUN )) || have raspi-config; then
        # Also unblocks Wi-Fi (rfkill) and persists cfg80211.ieee80211_regdom.
        run raspi-config nonint do_wifi_country "$COUNTRY"
    else
        warn "raspi-config not found: Wi-Fi regulatory country not set"
    fi
}

# version_gt A B: true if semver A > B.
version_gt() {
    [[ "$1" != "$2" && "$(printf '%s\n%s\n' "$1" "$2" | sort -V | tail -n 1)" == "$1" ]]
}

install_app() {
    log "App -> $DATA_MNT/app/releases/<version> (stockticker_updater install-local)"
    local version active=""
    version="$(tr -d '[:space:]' <"$SRC_ROOT/VERSION")"
    if (( ! DRY_RUN )); then
        active="$(readlink "$DATA_MNT/app/current" 2>/dev/null || true)"
        active="${active##*/}"
    fi
    # Re-running the installer for an OS-level change must not downgrade an app
    # that was updated from the screen since this checkout was made.
    if [[ -n "$active" ]] && version_gt "$active" "$version"; then
        warn "the installed app is $active, newer than this checkout ($version): app left as it is.
             (git pull the checkout first if you meant to install it from here.)"
        return 0
    fi
    # Builds releases/<version> with its own venv (pip, hash-locked
    # requirements.lock: needs internet), then switches current to it.
    run env PYTHONPATH="$UPDATER_DIR" PYTHONDONTWRITEBYTECODE=1 \
        python3 -m stockticker_updater install-local --source "$SRC_ROOT" \
        || die "install-local failed (see the lines above); the app was not switched. Fix it and re-run."
}

start_app() {
    log "Starting the app now (it also starts on every boot)"
    run systemctl restart stockticker.service
    if (( ! DRY_RUN )); then
        local n
        for n in $(seq 1 30); do
            if curl -sf -o /dev/null --max-time 2 http://127.0.0.1:8080/api/health; then
                info "the app answers on http://127.0.0.1:8080/ (after ~${n}s)"
                return 0
            fi
            sleep 1
        done
        warn "the app does not answer on 127.0.0.1:8080 yet: journalctl -u stockticker"
    fi
}

enable_overlay() {
    if (( DEV_MODE )); then
        log "--dev: overlay root and read-only boot partition NOT enabled"
        return 0
    fi
    log "Read-only root (overlay) + read-only boot partition: LAST step, so all config above is kept"
    local -a args=(enable)
    if (( DRY_RUN )); then args+=(--dry-run); fi
    bash "$SCRIPT_DIR/overlay.sh" "${args[@]}"
}

# summary RC: the warnings so far (missing release key, SSH password login
# left on, ...) and what to do next. Runs from the EXIT trap, so it also
# shows when a step fails half-way.
summary() {
    local rc="${1:-0}"
    log "Summary"
    if (( ${#WARNINGS[@]} )); then
        local w
        for w in "${WARNINGS[@]}"; do printf '    ! %s\n' "$w"; done
    else
        info "no warnings"
    fi
    if (( rc != 0 )); then
        info "FAILED (exit $rc): the installer stopped at the ERROR above. Do NOT reboot yet:"
        info "fix the problem and run the installer again (it is safe to re-run)."
    elif (( DRY_RUN )); then
        info "dry-run finished: nothing was changed."
    else
        info "done. Reboot now: sudo reboot"
        info "after the reboot: sudo $OPT_DIR/deploy/overlay.sh status   (/data must be ext4, not overlay)"
    fi
}

on_exit() {
    local rc=$?
    set +e
    summary "$rc"
    exit "$rc"
}

main() {
    parse_args "$@"
    trap on_exit EXIT
    preflight "$@"
    # Partition first: with first-boot expansion off, the root partition is still
    # the size of the OS image, too small for the packages until it is grown.
    # Needs only tools that Pi OS Lite already ships.
    setup_data_partition
    install_packages
    create_user
    setup_data_dirs
    setup_env_file
    install_updater
    install_keys
    install_deploy_files
    install_units
    install_system_config
    setup_networkmanager
    setup_ssh
    setup_session
    set_hostname
    set_wifi_country
    install_app
    start_app
    enable_overlay
}

main "$@"
