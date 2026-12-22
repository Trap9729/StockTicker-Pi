#!/usr/bin/env bash
# StockTicker kiosk browser loop, started by sway (`exec /opt/stockticker/deploy/kiosk.sh`).
#
# Waits for the backend, then runs Chromium (an --app window filling the
# touchscreen; deliberately not fullscreen, see main) and
# restarts it (after a short delay) whenever it exits or crashes. If the backend
# is not up within BACKEND_WAIT_S, Chromium shows the static offline page
# (deploy/offline.html), which switches to the app by itself once it answers.
# Output goes to sway's stdout, i.e. the journal (`journalctl -t sway`).
#
# UNVERIFIED on hardware: the Chromium flags must be checked on the real Pi.
# The translate bubble, password manager and autofill are switched off by the
# managed policy installed by install.sh (deploy/chromium-policy.json).
set -euo pipefail

readonly URL="http://127.0.0.1:8080/"          # loopback IP + port: the app's Host allowlist
readonly HEALTH_URL="http://127.0.0.1:8080/api/health"
readonly OFFLINE_URL="file:///opt/stockticker/deploy/offline.html"
readonly BACKEND_WAIT_S=90
readonly ENV_FILE="/etc/stockticker.env"
readonly PROFILE_DIR="/tmp/chromium-kiosk"
readonly CACHE_DIR="/tmp/chromium-kiosk-cache"
readonly RESTART_DELAY=2

log() { printf 'kiosk: %s\n' "$*"; }
die() { log "ERROR: $*"; exit 1; }

# Read one KEY=value from the env file without sourcing it (it is also a
# systemd EnvironmentFile; surrounding double quotes are stripped).
env_value() {
    local key="$1" line value
    [[ -r "$ENV_FILE" ]] || return 0
    line="$(grep -E "^${key}=" "$ENV_FILE" | tail -n 1 || true)"
    value="${line#*=}"
    value="${value#\"}"
    value="${value%\"}"
    printf '%s' "$value"
}

find_chromium() {
    local c
    for c in chromium-browser chromium; do
        if command -v "$c" >/dev/null 2>&1; then
            command -v "$c"
            return 0
        fi
    done
    return 1
}

# Returns 0 once the backend answers, 1 after about BACKEND_WAIT_S seconds.
wait_for_backend() {
    local n=0 deadline=$((SECONDS + BACKEND_WAIT_S))
    until curl -sf -o /dev/null --max-time 2 "$HEALTH_URL"; do
        if (( SECONDS >= deadline )); then
            log "backend not up after ${BACKEND_WAIT_S}s (journalctl -u stockticker); showing the offline page"
            return 1
        fi
        n=$((n + 1))
        if (( n % 30 == 0 )); then
            log "still waiting for the backend at $HEALTH_URL (journalctl -u stockticker)"
        fi
        sleep 1
    done
}

# The page Chromium should open: the app, or the offline page if the backend
# does not come up (that page retries and switches to the app on its own).
start_page() {
    # Its log lines go to stderr: stdout is the page URL (command substitution).
    if wait_for_backend >&2; then
        printf '%s' "$URL"
    else
        printf '%s' "$OFFLINE_URL"
    fi
}

main() {
    local chromium extra
    chromium="$(find_chromium)" || die "no chromium / chromium-browser binary found"

    extra="$(env_value STOCKTICKER_CHROMIUM_EXTRA_FLAGS)"
    local -a extra_flags=()
    if [[ -n "$extra" ]]; then
        read -r -a extra_flags <<<"$extra"
    fi

    # NOT --kiosk: that makes the window fullscreen, and sway does not draw the
    # floating captive-portal window over a fullscreen one. --app gives a window
    # without tabs or address bar; as the only tiled window on workspace 1 (no
    # bar, borders or gaps in sway.conf) it fills the 1280x800 screen anyway.
    # Antaget (PC) -- verifiera på Pi: no title bar is drawn around it.
    local -a flags=(
        # Own Wayland app_id, so sway's kiosk rule never matches the captive-portal
        # window (started by the app with --class=stockticker-portal).
        --class=stockticker-kiosk
        --ozone-platform=wayland
        --noerrdialogs
        --disable-session-crashed-bubble
        --disable-infobars
        --disable-pinch
        --overscroll-history-navigation=0
        --disable-features=TranslateUI
        --password-store=basic
        --no-first-run
        --user-data-dir="$PROFILE_DIR"
        --disk-cache-dir="$CACHE_DIR"
        --disk-cache-size=33554432
        --check-for-update-interval=31536000
        # One local site: few renderers are needed; no background services, sync,
        # extensions or component updates.
        --renderer-process-limit=2
        --disable-extensions
        --disable-sync
        --disable-background-networking
        --disable-component-update
        --disable-default-apps
    )

    local page
    page="$(start_page)"
    log "starting $chromium on $page"

    while true; do
        # A fresh profile each start: no "restore pages?" bubble after a crash.
        # /tmp lives in RAM under the overlay root, so keep it small.
        rm -rf -- "$PROFILE_DIR" "$CACHE_DIR"
        set +e
        "$chromium" "${flags[@]}" "${extra_flags[@]}" --app="$page"
        local rc=$?
        set -e
        log "chromium exited with status $rc; restarting in ${RESTART_DELAY}s"
        sleep "$RESTART_DELAY"
        page="$(start_page)"
    done
}

main "$@"
