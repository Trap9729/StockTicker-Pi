"""Checks of the Pi deployment files in deploy/ (Task 15).

Nothing here runs on a Pi or changes this machine: the unit files, rules and configs are read
as text, and the shell functions that are exercised run with every system command stubbed out
(DRY_RUN=1 and `run`/`write_file`/`install` replaced by `echo`).
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DEPLOY = ROOT / "deploy"
INSTALL = DEPLOY / "install.sh"


def read(name: str) -> str:
    return (DEPLOY / name).read_text(encoding="utf-8")


def unit_values(text: str, key: str) -> list[str]:
    """Values of every `key=` line of a systemd unit (any section), in order."""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith(key + "="):
            out.append(line.split("=", 1)[1].strip())
    return out


def unit_seconds(value: str) -> float:
    """systemd time span ("180", "120s", "3min", "30min", "1h") in seconds."""
    total = 0.0
    for num, unit in re.findall(r"(\d+)\s*(h|min|s|)", value):
        total += int(num) * {"h": 3600, "min": 60, "s": 1, "": 1}[unit]
    return total


def code_lines(text: str, comment: str = "#") -> list[str]:
    return [l.strip() for l in text.splitlines() if l.strip() and not l.strip().startswith(comment)]


def find_bash() -> str | None:
    """Git Bash on Windows (its bin/bash.exe puts the coreutils on PATH), never a WSL
    launcher (System32\\bash.exe, WindowsApps\\bash.exe)."""
    if os.name != "nt":
        return shutil.which("bash")
    candidates = [r"C:\Program Files\Git\bin\bash.exe", shutil.which("bash")]
    for c in candidates:
        if c and Path(c).exists() and not any(s in c.lower() for s in ("system32", "windowsapps")):
            return c
    return None


def run_install_functions(tmp_path: Path, stubs: str) -> subprocess.CompletedProcess:
    """install.sh without its final `main "$@"`, followed by `stubs`, run with bash in tmp_path."""
    bash = find_bash()
    if bash is None:
        pytest.skip("needs bash")
    body = INSTALL.read_text(encoding="utf-8").rstrip()
    assert body.endswith('main "$@"')
    guard = """
DRY_RUN=1
run() { echo "RUN $*"; }
write_file() { cat >/dev/null; echo "WRITE $1"; }
install() { echo "INSTALL $*"; }
chown() { echo "CHOWN $*"; }
chmod() { echo "CHMOD $*"; }
systemctl() { echo "SYSTEMCTL $*"; }
"""
    script = body.removesuffix('main "$@"') + guard + stubs
    # SCRIPT_DIR becomes tmp_path: give it the deploy files (but never a release key).
    for path in DEPLOY.iterdir():
        if path.is_file() and path.name not in ("install.sh", "release-key.pub"):
            shutil.copyfile(path, tmp_path / path.name)
    (tmp_path / "run.sh").write_bytes(script.encode("utf-8"))
    return subprocess.run([bash, "run.sh"], cwd=tmp_path, capture_output=True, text=True,
                          encoding="utf-8", timeout=60)


# --- stockticker.service -------------------------------------------------------------------


def test_app_binds_loopback_only_with_app_dir():
    unit = read("stockticker.service")
    (exec_start,) = unit_values(unit, "ExecStart")
    assert exec_start.startswith("/data/app/current/venv/bin/uvicorn ")
    assert "--app-dir /data/app/current/backend" in exec_start
    assert "stockticker.main:app --factory" in exec_start
    assert "--host 127.0.0.1" in exec_start
    assert "--port 8080" in exec_start
    assert "--timeout-graceful-shutdown 3" in exec_start
    assert "0.0.0.0" not in unit


def test_app_unit_basics():
    unit = read("stockticker.service")
    assert unit_values(unit, "User") == ["stockticker"]
    assert unit_values(unit, "EnvironmentFile") == ["/etc/stockticker.env"]
    assert unit_values(unit, "RuntimeDirectory") == ["stockticker"]
    assert unit_values(unit, "WorkingDirectory") == ["/data/app/current"]
    assert unit_values(unit, "Restart") == ["always"]
    assert unit_values(unit, "RestartSec") == ["2"]
    assert "data.mount" in " ".join(unit_values(unit, "Requires"))
    # The app runs `sudo -n /usr/sbin/iw reg set CC`; NoNewPrivileges would make sudo fail.
    assert unit_values(unit, "NoNewPrivileges") in ([], ["false"])


def test_app_unit_turns_the_screen_back_on_after_it_stops():
    unit = read("stockticker.service")
    posts = unit_values(unit, "ExecStopPost")
    assert any(p.startswith("-") and "swaymsg" in p and "power on" in p for p in posts), posts


def test_main_docstring_matches_the_unit():
    doc = (ROOT / "backend" / "stockticker" / "main.py").read_text(encoding="utf-8")
    assert "0.0.0.0" not in doc
    assert "--app-dir /data/app/current/backend" in doc


# --- updater units -------------------------------------------------------------------------


def test_updater_unit_is_a_root_oneshot_independent_of_the_app():
    unit = read("stockticker-updater.service")
    assert unit_values(unit, "Type") == ["oneshot"]
    assert unit_values(unit, "ExecStart") == ["/usr/bin/python3 -m stockticker_updater install"]
    assert any("PYTHONPATH=/opt/stockticker-updater" in v for v in unit_values(unit, "Environment"))
    assert unit_values(unit, "User") in ([], ["root"])
    # It restarts the app itself: being bound to the app would kill it mid-install.
    assert not unit_values(unit, "PartOf")
    assert not unit_values(unit, "BindsTo")
    (timeout,) = unit_values(unit, "TimeoutStartSec")
    assert unit_seconds(timeout) >= 20 * 60
    assert "[Install]" not in code_lines(unit)  # started only by the app (polkit), never at boot


def test_verify_unit_runs_at_boot_after_app_and_kiosk_session():
    unit = read("stockticker-updater-verify.service")
    assert unit_values(unit, "Type") == ["oneshot"]
    (exec_start,) = unit_values(unit, "ExecStart")
    assert exec_start == "/usr/bin/python3 -m stockticker_updater verify-pending"
    assert any("PYTHONPATH=/opt/stockticker-updater" in v for v in unit_values(unit, "Environment"))
    (timeout,) = unit_values(unit, "TimeoutStartSec")
    assert unit_seconds(timeout) >= 120  # it waits up to 90 s for the UI to report healthy
    after = " ".join(unit_values(unit, "After")).split()
    assert "stockticker.service" in after
    assert "getty@tty1.service" in after  # the kiosk session (autologin on tty1)
    # It must also run when the app does not start: that is when it has to roll back.
    assert "stockticker.service" not in " ".join(unit_values(unit, "Requires") + unit_values(unit, "BindsTo"))
    assert unit_values(unit, "WantedBy") == ["multi-user.target"]


# --- polkit, sudoers, ssh ------------------------------------------------------------------


def test_polkit_rule_allows_only_starting_the_updater_unit():
    rule = read("50-stockticker.rules")
    code = "\n".join(code_lines(rule, "//"))
    assert re.search(r'subject\.user\s*[!=]=\s*"stockticker"', code)
    assert "org.freedesktop.systemd1.manage-units" in code
    assert set(re.findall(r"[\w@.-]+\.service", code)) == {"stockticker-updater.service"}
    assert '"start"' in code
    for verb in ("restart", "stop", "reload", "reload-or-restart", "try-restart"):
        assert f'"{verb}"' not in code
    for action in ("settings.modify.system", "settings.modify.own", "network-control",
                   "enable-disable-wifi", "wifi.scan"):
        assert f'"org.freedesktop.NetworkManager.{action}"' in code
    assert "wifi.share" not in code  # no hotspot on this device


# Runs the rules file the way polkitd does: polkit.addRule() collects the functions, and for
# each request they are asked in order until one returns something other than NOT_HANDLED
# (null in polkit's JavaScript). Prints the decision for each case.
POLKIT_HARNESS = r"""
const fs = require("fs");
const rules = [];
const polkit = {
  Result: {NO: "no", YES: "yes", AUTH_SELF: "auth_self", AUTH_SELF_KEEP: "auth_self_keep",
           AUTH_ADMIN: "auth_admin", AUTH_ADMIN_KEEP: "auth_admin_keep", NOT_HANDLED: null},
  addRule: (f) => rules.push(f),
  addAdminRule: () => {},
  log: () => {},
};
new Function("polkit", fs.readFileSync(process.argv[2], "utf8"))(polkit);
const cases = JSON.parse(fs.readFileSync(0, "utf8"));
const out = cases.map((c) => {
  const details = c.details || {};
  const action = {id: c.id, lookup: (k) => details[k]};
  const subject = {user: c.user, local: false, active: false, isInGroup: () => false};
  for (const rule of rules) {
    const v = rule(action, subject);
    if (v !== null && v !== undefined) return v;
  }
  return null;
});
process.stdout.write(JSON.stringify(out));
"""

NM_ACTIONS = ["settings.modify.system", "settings.modify.own", "network-control",
              "enable-disable-wifi", "wifi.scan"]


def _polkit_decisions(tmp_path, cases):
    node = shutil.which("node")
    if node is None:
        pytest.skip("needs node")
    (tmp_path / "harness.js").write_text(POLKIT_HARNESS, encoding="utf-8")
    out = subprocess.run([node, "harness.js", str(DEPLOY / "50-stockticker.rules")], cwd=tmp_path,
                         input=json.dumps(cases), capture_output=True, text=True, encoding="utf-8",
                         timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _unit(user, unit, verb):
    return {"user": user, "id": "org.freedesktop.systemd1.manage-units",
            "details": {"unit": unit, "verb": verb}}


def test_polkit_rule_decisions(tmp_path):
    yes = [_unit("stockticker", "stockticker-updater.service", "start")]
    yes += [{"user": "stockticker", "id": f"org.freedesktop.NetworkManager.{a}"} for a in NM_ACTIONS]
    not_yes = [_unit("stockticker", "stockticker-updater.service", v)
               for v in ("restart", "stop", "reload", "reload-or-restart", "try-restart", "kill")]
    not_yes += [_unit("stockticker", u, "start")
                for u in ("stockticker.service", "ssh.service", "stockticker-updater-verify.service")]
    not_yes += [_unit("stockticker", "stockticker-updater.service", None)]
    not_yes += [_unit(u, "stockticker-updater.service", "start") for u in ("pi", "owner", "root")]
    not_yes += [{"user": u, "id": f"org.freedesktop.NetworkManager.{a}"}
                for u in ("pi", "owner") for a in NM_ACTIONS]
    not_yes += [{"user": "stockticker", "id": a} for a in (
        "org.freedesktop.NetworkManager.wifi.share.protected",
        "org.freedesktop.NetworkManager.wifi.share.open",
        "org.freedesktop.login1.reboot",
        "org.freedesktop.systemd1.manage-unit-files",
    )]
    decisions = _polkit_decisions(tmp_path, yes + not_yes)
    assert decisions[: len(yes)] == ["yes"] * len(yes), list(zip(yes, decisions))
    for case, decision in zip(not_yes, decisions[len(yes):]):
        assert decision != "yes", case


def test_sudoers_allows_exactly_the_regulatory_domain_call():
    assert code_lines(read("stockticker.sudoers")) == [
        "stockticker ALL=(root) NOPASSWD: /usr/sbin/iw reg set [A-Z][A-Z]"
    ]
    install = INSTALL.read_text(encoding="utf-8")
    assert "visudo -c" in install
    assert "/etc/sudoers.d/stockticker" in install
    assert "0440" in install


def test_sshd_dropin_turns_off_password_login():
    lines = code_lines(read("sshd-keyonly.conf"))
    assert "PasswordAuthentication no" in lines
    assert "KbdInteractiveAuthentication no" in lines
    assert "/etc/ssh/sshd_config.d/10-stockticker.conf" in INSTALL.read_text(encoding="utf-8")


# The home directory is given relative to tmp_path (the script's cwd): a Windows path
# would put a ":" into the passwd line. ssh-keygen and stat are stubbed: ssh-keygen accepts
# the file when KEYGEN_OK=1; stat reports OWNER and MODE for every path it is asked about.
def ssh_stubs(keygen_ok: bool = True, owner: str = "owner", mode: str = "700") -> str:
    return f"""
SUDO_USER=owner
KEYGEN_OK={int(keygen_ok)}
OWNER={owner}
MODE={mode}
getent() {{ echo "owner:x:1000:1000::home:/bin/bash"; }}
sshd() {{ echo "SSHD $*"; }}
ssh-keygen() {{
    echo "SSH-KEYGEN $*" >&2
    if (( KEYGEN_OK )); then echo "256 SHA256:abc owner@pc (ED25519)"; else echo "not a public key file" >&2; return 255; fi
}}
stat() {{
    case "$*" in
        *%U*%a*) echo "$OWNER $MODE" ;;
        *%U*) echo "$OWNER" ;;
        *%a*) echo "$MODE" ;;
        *) echo "unexpected stat $*" >&2; return 1 ;;
    esac
}}
setup_ssh
"""


def _key_file(tmp_path, text="ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExample owner@pc\n"):
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "authorized_keys").write_text(text, encoding="utf-8")


def test_password_login_stays_on_without_an_authorized_key(tmp_path):
    _key_file(tmp_path, "# no keys yet\n\n")
    out = run_install_functions(tmp_path, ssh_stubs(keygen_ok=False))
    assert out.returncode == 0, out.stdout + out.stderr
    assert "10-stockticker.conf" not in out.stdout
    assert "authorized_keys" in out.stderr  # the warning says why


def test_password_login_stays_on_without_a_key_file(tmp_path):
    out = run_install_functions(tmp_path, ssh_stubs())
    assert out.returncode == 0, out.stdout + out.stderr
    assert "10-stockticker.conf" not in out.stdout


def test_password_login_stays_on_with_a_garbage_key(tmp_path):
    _key_file(tmp_path, "this is not a key\n")
    out = run_install_functions(tmp_path, ssh_stubs(keygen_ok=False))
    assert out.returncode == 0, out.stdout + out.stderr
    assert "SSH-KEYGEN -l -f home/.ssh/authorized_keys" in out.stderr
    assert "10-stockticker.conf" not in out.stdout
    assert "no valid key" in out.stderr


@pytest.mark.parametrize("mode", ["775", "757", "620", "666"])
def test_password_login_stays_on_when_the_key_is_writable_by_others(tmp_path, mode):
    _key_file(tmp_path)
    out = run_install_functions(tmp_path, ssh_stubs(mode=mode))
    assert out.returncode == 0, out.stdout + out.stderr
    assert "10-stockticker.conf" not in out.stdout
    assert "writable" in out.stderr


def test_password_login_stays_on_when_the_key_belongs_to_someone_else(tmp_path):
    _key_file(tmp_path)
    out = run_install_functions(tmp_path, ssh_stubs(owner="mallory"))
    assert out.returncode == 0, out.stdout + out.stderr
    assert "10-stockticker.conf" not in out.stdout
    assert "mallory" in out.stderr


@pytest.mark.parametrize("owner,mode", [("owner", "700"), ("owner", "600"), ("root", "755"), ("owner", "644")])
def test_password_login_is_turned_off_with_a_valid_key(tmp_path, owner, mode):
    _key_file(tmp_path)
    out = run_install_functions(tmp_path, ssh_stubs(owner=owner, mode=mode))
    assert out.returncode == 0, out.stdout + out.stderr
    assert "/etc/ssh/sshd_config.d/10-stockticker.conf" in out.stdout
    assert "SSH-KEYGEN -l -f home/.ssh/authorized_keys" in out.stderr


# --- install.sh ------------------------------------------------------------------------------


def test_install_checks_bookworm_and_installs_the_checkout():
    install = INSTALL.read_text(encoding="utf-8")
    assert 'readonly ALLOWED_CODENAMES="bookworm"' in install
    assert "VERSION_CODENAME" in install
    assert re.search(r"preflight\(\) \{.*?check_os", install, re.S)
    assert "-m stockticker_updater install-local --source" in install
    for flag in ("--dry-run", "--yes", "--dev"):
        assert f"{flag})" in install
    assert '"YES"' in install  # typed confirmation before the partition table is changed
    for gone in ("mpv", "ffmpeg", "pipewire", "hotspot", "pactl", "dnsmasq", "media/usb"):
        assert gone not in install.lower(), gone


def test_install_order_overlay_is_last():
    install = INSTALL.read_text(encoding="utf-8")
    main = install[install.index("\nmain() {"):]
    steps = re.findall(r"^\s{4}([a-z_]+)(?:\s|$)", main, re.M)
    assert steps.index("install_app") < steps.index("start_app") < steps.index("enable_overlay")
    assert steps[-1] == "enable_overlay"
    assert "overlayroot=tmpfs:recurse=0" in read("overlay.sh")


def test_summary_is_printed_from_an_exit_trap():
    install = INSTALL.read_text(encoding="utf-8")
    main = install[install.index("\nmain() {"):]
    lines = [l.strip() for l in main.strip().splitlines()]
    # Set right after the arguments are read (so --help prints no summary), before any step.
    assert lines[:3] == ["main() {", 'parse_args "$@"', "trap on_exit EXIT"]
    assert "summary" not in re.findall(r"^\s{4}([a-z_]+)(?:\s|$)", main, re.M)


def test_summary_shows_the_warnings_when_a_later_step_fails(tmp_path):
    out = run_install_functions(tmp_path, 'trap on_exit EXIT\nwarn "no release key"\ndie "boom"\necho NOT-REACHED\n')
    assert out.returncode == 1, out.stdout + out.stderr
    assert "NOT-REACHED" not in out.stdout
    summary = out.stdout[out.stdout.index("Summary"):]
    assert "! no release key" in summary
    assert "FAILED" in summary
    assert "Reboot now" not in summary


def test_summary_after_a_good_run(tmp_path):
    out = run_install_functions(tmp_path, 'trap on_exit EXIT\nwarn "ssh left on"\ntrue\n')
    assert out.returncode == 0, out.stdout + out.stderr
    summary = out.stdout[out.stdout.index("Summary"):]
    assert "! ssh left on" in summary
    assert "FAILED" not in summary
    assert "dry-run finished" in summary


def test_fstab_backups_have_distinct_names():
    install = INSTALL.read_text(encoding="utf-8")
    backups = re.findall(r"cp -p /etc/fstab (\S+)", install)
    assert len(backups) == 2 and len(set(backups)) == 2, backups


def test_install_packages():
    install = INSTALL.read_text(encoding="utf-8")
    block = install[install.index("install_packages() {"):]
    block = block[: block.index("\n}\n")]
    for pkg in ("sway", "wvkbd", "network-manager", "python3-venv", "python3-cryptography", "rsync",
                "parted", "e2fsprogs", "zram-tools", "overlayroot", "fonts-dejavu-core", "polkitd", "iw", "curl"):
        assert re.search(rf"(^|\s|\(){re.escape(pkg)}(\s|\)|$)", block), pkg
    assert "chromium" in block


def test_app_user_groups_include_input():
    install = INSTALL.read_text(encoding="utf-8")
    m = re.search(r"for g in ([a-z ]+); do", install)
    assert m and m.group(1).split() == ["video", "render", "input", "netdev"]
    assert 'loginctl enable-linger "$APP_USER"' in install


def _install_code_lines() -> list[str]:
    return code_lines(INSTALL.read_text(encoding="utf-8"))


def _function_body(name: str) -> str:
    install = INSTALL.read_text(encoding="utf-8")
    body = install[install.index(f"\n{name}() {{"):]
    return body[: body.index("\n}\n")]


APP_OWNED = ('"$DATA_MNT/update"', '"$DATA_MNT/cache"')


def test_data_ownership():
    lines = _install_code_lines()
    root_dirs = {l.split()[1]: l.split()[2:4] for l in lines if l.startswith('root_dir "$DATA_MNT')}
    app_dirs = {l.split()[1] for l in lines if l.startswith('app_dir "$DATA_MNT')}
    # Settings are replaced atomically (temp file + rename in /data), so the app's group may
    # create files in /data; the sticky bit stops it from renaming root's app/ and network/.
    assert root_dirs['"$DATA_MNT"'] == ["1775", '"$APP_USER"']
    assert root_dirs['"$DATA_MNT/app"'] == ["0755", "root"]
    assert root_dirs['"$DATA_MNT/app/releases"'] == ["0755", "root"]
    assert root_dirs['"$DATA_MNT/network"'] == ["0755", "root"]
    assert root_dirs['"$DATA_MNT/network/system-connections"'] == ["0700", "root"]
    # The app's own directories are made by the app user, never chowned by root.
    assert app_dirs == set(APP_OWNED)
    assert not set(APP_OWNED) & set(root_dirs)
    assert not [l for l in lines if l.startswith("data_dir ")]  # the old helper is gone


def test_root_dir_only_makes_root_owned_dirs():
    body = _function_body("root_dir")
    assert '[[ -L "$path" ]]' in body
    assert body.index('[[ -L "$path" ]]') < body.index("mkdir")
    assert "stat -c %u" in body  # an existing directory must already be root's
    assert re.search(r'chown -h "root:\$group"', body)
    assert "install -d" not in body  # install -d follows a symlink put there in the meantime


def test_app_dir_is_made_by_the_app_user():
    body = _function_body("app_dir")
    assert '[[ -L "$path" ]]' in body
    assert 'runuser -u "$APP_USER" -- mkdir -p -m 0755 "$path"' in body
    assert "stat -c %U" in body
    for root_op in ("chown", "chmod", "install"):
        assert not re.search(rf"\b{root_op}\b", body), root_op


# Paths in /data a root-run step may name: the top-level directories (and the root-only
# subdirectories inside them), plus read-only uses. Ruling: root never creates, chowns,
# chmods or writes any other path directly in /data.
ALLOWED_DATA_PATHS = {
    '"$DATA_MNT"', '"$DATA_MNT/app"', '"$DATA_MNT/app/releases"',
    '"$DATA_MNT/network"', '"$DATA_MNT/network/system-connections"',
}


def test_root_never_touches_other_paths_in_data():
    for line in _install_code_lines():
        for token in re.findall(r'"\$DATA_MNT[^"\s]*"', line):
            if token in ALLOWED_DATA_PATHS:
                continue
            if token == '"$DATA_MNT/app/current"':
                assert line.split("=", 1)[-1].lstrip('"$(').startswith("readlink "), line
            elif token == '"$DATA_MNT/touch-calibration.conf"':
                # Created by the app user, never by root.
                assert 'runuser -u "$APP_USER" -- touch' in line, line
            elif token in APP_OWNED:
                assert line.startswith("app_dir "), line
            else:
                raise AssertionError(f"root-run step names {token}: {line}")
        assert not ("chown" in line and "DATA_MNT" in line), line
        assert not re.search(r'\bfind "\$DATA_MNT', line), line
        # Directories on /data are only made through root_dir/app_dir, which refuse symlinks.
        assert not re.search(r'(install -d|mkdir).*"\$DATA_MNT', line), line
        assert not re.search(r'^(root_dir|data_dir) "\$DATA_MNT/(update|cache)', line), line


def test_root_never_touches_the_app_users_home():
    # Ruling: no root path operation inside the app user's home. The sway config stays
    # root-owned in /opt (sway -c), and .bash_profile is copied there by the app user itself.
    install = INSTALL.read_text(encoding="utf-8")
    assert ".config" not in install
    for line in _install_code_lines():
        if "$home" not in line and "/home/" not in line:
            continue
        if line.startswith('local home="/home/$APP_USER"'):
            continue
        assert line.startswith('run runuser -u "$APP_USER" -- '), line
    assert ('run runuser -u "$APP_USER" -- install -m 0644 "$OPT_DIR/deploy/bash_profile" '
            '"$home/.bash_profile"') in _install_code_lines()
    # bash_profile reaches /opt/stockticker/deploy before the session is set up.
    main = install[install.index("\nmain() {"):]
    assert main.index("install_deploy_files") < main.index("setup_session")


def test_bash_profile_starts_sway_with_the_root_owned_config():
    profile = read("bash_profile")
    assert b"\r\n" not in (DEPLOY / "bash_profile").read_bytes()
    code = code_lines(profile)
    assert 'export SWAYSOCK="/run/user/$(id -u)/sway-ipc.sock"' in code
    assert code.index('export SWAYSOCK="/run/user/$(id -u)/sway-ipc.sock"') < code.index('rm -f "$SWAYSOCK"')
    assert "exec systemd-cat --identifier=sway sway -c /opt/stockticker/deploy/sway.conf" in code
    bash = find_bash()
    if bash is not None:
        out = subprocess.run([bash, "-n", "bash_profile"], cwd=DEPLOY, capture_output=True, text=True, timeout=60)
        assert out.returncode == 0, out.stderr


def test_root_dir_dies_on_a_symlink(tmp_path):
    (tmp_path / "real").mkdir()
    try:
        os.symlink(tmp_path / "real", tmp_path / "link", target_is_directory=True)
    except OSError:
        pytest.skip("cannot create symlinks here")
    out = run_install_functions(tmp_path, 'root_dir "$PWD/link" 0755 root\necho END\n')
    if "END" in out.stdout and "RUN mkdir" in out.stdout:
        pytest.skip("this bash does not see Windows symlinks as symlinks")
    assert out.returncode != 0
    assert "RUN" not in out.stdout
    assert "symlink" in out.stderr


def test_root_dir_creates_a_missing_dir(tmp_path):
    out = run_install_functions(tmp_path, 'root_dir "$PWD/new" 0700 root\necho END\n')
    assert out.returncode == 0, out.stdout + out.stderr
    run_lines = [l for l in out.stdout.splitlines() if l.startswith("RUN")]
    assert run_lines[0].startswith("RUN mkdir -m 0700 ") and run_lines[0].endswith("/new")
    assert any(l.startswith("RUN chown -h root:root ") for l in run_lines)
    assert "END" in out.stdout


def test_root_dir_dies_on_a_dir_someone_else_owns(tmp_path):
    (tmp_path / "taken").mkdir()
    stubs = 'stat() { echo 1001; }\nroot_dir "$PWD/taken" 0755 root\necho END\n'
    out = run_install_functions(tmp_path, stubs)
    assert out.returncode != 0
    assert "RUN" not in out.stdout
    assert "not owned by root" in out.stderr


def test_root_dir_fixes_its_own_existing_dir(tmp_path):
    (tmp_path / "mine").mkdir()
    out = run_install_functions(tmp_path, 'stat() { echo 0; }\nroot_dir "$PWD/mine" 1775 stockticker\n')
    assert out.returncode == 0, out.stdout + out.stderr
    assert "RUN mkdir" not in out.stdout
    assert "RUN chown -h root:stockticker" in out.stdout
    assert "RUN chmod 1775" in out.stdout


def test_app_dir_creates_a_missing_dir_as_the_app_user(tmp_path):
    out = run_install_functions(tmp_path, 'app_dir "$PWD/update"\n')
    assert out.returncode == 0, out.stdout + out.stderr
    assert re.search(r"^RUN runuser -u stockticker -- mkdir -p -m 0755 \S+/update$", out.stdout, re.M)
    assert "CHOWN" not in out.stdout and "RUN chown" not in out.stdout
    assert "INSTALL" not in out.stdout


def test_app_dir_leaves_the_app_users_existing_dir_alone(tmp_path):
    (tmp_path / "cache").mkdir()
    out = run_install_functions(tmp_path, 'stat() { echo stockticker; }\napp_dir "$PWD/cache"\n')
    assert out.returncode == 0, out.stdout + out.stderr
    assert "RUN" not in out.stdout


def test_app_dir_dies_on_a_dir_someone_else_owns(tmp_path):
    (tmp_path / "cache").mkdir()
    out = run_install_functions(tmp_path, 'stat() { echo root; }\napp_dir "$PWD/cache"\necho END\n')
    assert out.returncode != 0
    assert "RUN" not in out.stdout
    assert "not owned by stockticker" in out.stderr


def test_calibration_file_is_created_by_the_app_user():
    lines = _install_code_lines()
    assert any('runuser -u "$APP_USER" -- touch "$DATA_MNT/touch-calibration.conf"' in l for l in lines)


def test_overlay_script_only_reads_data():
    for line in code_lines(read("overlay.sh")):
        if "/data" in line:
            assert "findmnt" in line or line.startswith(("log ", "warn ")), line


def test_updater_only_uses_its_own_data_dirs():
    pkg = ROOT / "updater" / "stockticker_updater"
    for path in pkg.glob("*.py"):
        for literal in re.findall(r'Path\("(/data[^"]*)"\)', path.read_text(encoding="utf-8")):
            assert literal in ("/data/app", "/data/update"), (path.name, literal)


def test_missing_release_key_is_only_a_warning(tmp_path):
    out = run_install_functions(tmp_path, 'KEY_SRC="$PWD/no-such-key.pub"\ninstall_keys\necho END\n')
    assert out.returncode == 0, out.stdout + out.stderr
    assert "END" in out.stdout
    assert "release-key.pub" not in out.stdout.replace("no-such-key.pub", "")
    assert "Uppdateringar via appen är avstängda tills release-nyckeln finns" in out.stderr
    assert "WRITE /etc/stockticker/deploy-level" in out.stdout


def test_present_release_key_is_installed(tmp_path):
    (tmp_path / "key.pub").write_text("AAAA\n", encoding="utf-8")
    out = run_install_functions(tmp_path, 'KEY_SRC="$PWD/key.pub"\ninstall_keys\n')
    assert out.returncode == 0, out.stdout + out.stderr
    assert "/etc/stockticker/release-key.pub" in out.stdout
    assert "avstängda" not in out.stderr


def test_deploy_level_is_one():
    install = INSTALL.read_text(encoding="utf-8")
    assert re.search(r"readonly DEPLOY_LEVEL=1\b", install)
    assert json.loads((ROOT / "release.json").read_text(encoding="utf-8"))["deploy_level"] <= 1


def test_nm_profiles_live_on_data():
    install = INSTALL.read_text(encoding="utf-8")
    assert ("/data/network/system-connections /etc/NetworkManager/system-connections none "
            "bind,nofail,x-systemd.before=NetworkManager.service 0 0") in install
    conf = read("nm-connectivity.conf")
    assert "[connectivity]" in conf
    assert "uri=http://nmcheck.gnome.org/check_network_status.txt" in code_lines(conf)
    assert "interval=300" in code_lines(conf)
    assert "/etc/NetworkManager/conf.d/" in install


def test_chromium_policy():
    policy = json.loads(read("chromium-policy.json"))
    assert policy["PasswordManagerEnabled"] is False
    assert policy["AutofillAddressEnabled"] is False
    assert policy["AutofillCreditCardEnabled"] is False
    assert policy["TranslateEnabled"] is False
    install = INSTALL.read_text(encoding="utf-8")
    assert "/etc/chromium/policies/managed" in install
    assert "/etc/chromium-browser/policies/managed" in install


# --- env file --------------------------------------------------------------------------------


def _env() -> dict[str, str]:
    out = {}
    for line in code_lines(read("stockticker.env.example")):
        key, value = line.split("=", 1)
        out[key] = value
    return out


def test_env_example_has_the_session_and_app_settings():
    env = _env()
    assert env["STOCKTICKER_DATA_DIR"] == "/data"
    assert env["STOCKTICKER_STATIC"] == "/data/app/current/frontend"
    assert env["STOCKTICKER_RUN_DIR"] == "/run/stockticker"
    assert env["STOCKTICKER_CALIBRATE"] == "/opt/stockticker/deploy/touch-calibrate.py"
    assert env["STOCKTICKER_SWAY_OUTPUT"] == "HDMI-A-1"
    assert "STOCKTICKER_REPO" in env
    assert env["LANG"] == "C.UTF-8"
    assert env["XDG_RUNTIME_DIR"] == "/run/user/@STOCKTICKER_UID@"
    assert env["WAYLAND_DISPLAY"] == "wayland-1"
    assert env["SWAYSOCK"] == "/run/user/@STOCKTICKER_UID@/sway-ipc.sock"
    # sway only uses $SWAYSOCK if it is set when sway starts: .bash_profile sets the same path.
    assert 'SWAYSOCK="/run/user/$(id -u)/sway-ipc.sock"' in read("bash_profile")


def test_env_example_names_are_read_by_the_app():
    known = set(re.findall(r'"(STOCKTICKER_[A-Z_]+)"', (ROOT / "backend/stockticker/config.py").read_text("utf-8")))
    known.add("STOCKTICKER_CHROMIUM_EXTRA_FLAGS")  # read by kiosk.sh
    env_text = read("stockticker.env.example")
    names = set(re.findall(r"^#?\s*(STOCKTICKER_[A-Z_]+)=", env_text, re.M))
    assert names and names <= known, names - known
    assert "STOCKTICKER_CHROMIUM_EXTRA_FLAGS" in read("kiosk.sh")


# --- kiosk, sway, offline page ---------------------------------------------------------------


def _criteria(line: str) -> list[str]:
    return re.findall(r'app_id="([^"]*)"', line)


def test_sway_conf():
    conf = read("sway.conf")
    lines = code_lines(conf)
    assert "include /data/touch-calibration*.conf" in lines
    assert any(l.startswith("output HDMI-A-1") and "1280x800" in l for l in lines)
    assert "default_border none" in lines
    assert "xwayland disable" in lines
    assert "exec /opt/stockticker/deploy/kiosk.sh" in lines
    portal = 'for_window [app_id="^stockticker-portal$"] floating enable, resize set 1280 720, move position 0 80'
    assert portal in lines
    i = conf.index(portal)
    assert "Antaget (PC) — verifiera på Pi" in conf[max(0, i - 600): i]


def test_kiosk_rules_never_match_the_portal_window():
    lines = code_lines(read("sway.conf"))
    kiosk_rules = [l for l in lines if l.startswith(("assign", "for_window")) and "portal" not in l]
    assert kiosk_rules
    for line in kiosk_rules:
        for pattern in _criteria(line):
            assert re.search(pattern, "stockticker-kiosk"), line
            assert not re.search(pattern, "stockticker-portal"), line
            assert not re.search(pattern, "chromium"), line


def test_kiosk_window_is_never_fullscreen():
    # sway does not draw floating windows (the portal) over a fullscreen one: the kiosk is a
    # plain tiled window that fills the screen (no bar, borders or gaps).
    lines = code_lines(read("sway.conf"))
    assert not [l for l in lines if "fullscreen enable" in l]
    kiosk_rules = [l for l in lines if 'app_id="^stockticker-kiosk$"' in l]
    assert kiosk_rules and not any("fullscreen" in l for l in kiosk_rules)
    for needed in ("default_border none", "gaps inner 0", "gaps outer 0"):
        assert needed in lines
    assert not [l for l in lines if l.startswith("bar")]
    conf = read("sway.conf")
    i = conf.index('for_window [app_id="^stockticker-kiosk$"]')
    assert "Antaget (PC) — verifiera på Pi" in conf[max(0, i - 700): i]


def test_kiosk_script():
    kiosk = read("kiosk.sh")
    assert 'readonly URL="http://127.0.0.1:8080/"' in kiosk
    code = "\n".join(code_lines(kiosk))
    assert "--kiosk" not in code
    assert "--start-fullscreen" not in code
    assert '--app="$page"' in code
    for flag in ("--class=stockticker-kiosk", "--noerrdialogs", "--disable-session-crashed-bubble",
                 "--disable-infobars", "--disable-pinch", "--overscroll-history-navigation=0",
                 "--disable-features=TranslateUI", "--no-first-run", '--user-data-dir="$PROFILE_DIR"'):
        assert flag in code, flag
    assert "file:///opt/stockticker/deploy/offline.html" in kiosk
    assert "/etc/stockticker.env" in kiosk
    offline = read("offline.html")
    assert 'const APP = "http://127.0.0.1:8080/";' in offline
    assert "pyrotv" not in (kiosk + offline).lower()


# --- shell scripts ---------------------------------------------------------------------------


SCRIPTS = sorted(DEPLOY.glob("*.sh"))


def test_expected_scripts_exist():
    assert {p.name for p in SCRIPTS} == {"install.sh", "kiosk.sh", "overlay.sh"}


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_shell_syntax(script):
    data = script.read_bytes()
    assert b"\r\n" not in data, "CRLF line endings break bash on the Pi"
    assert data.startswith(b"#!/usr/bin/env bash\n")
    bash = find_bash()
    if bash is None:
        pytest.skip("needs bash")
    out = subprocess.run([bash, "-n", script.name], cwd=DEPLOY, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr


def test_no_pyrotv_leftovers():
    # Prose may say where a file was copied from ("PyroTV"); no pyrotv names, paths or users.
    for path in DEPLOY.iterdir():
        if path.is_file():
            assert "pyrotv" not in path.read_text(encoding="utf-8"), path.name


# --- touch-calibrate.py ----------------------------------------------------------------------


@pytest.fixture(scope="module")
def cal():
    spec = importlib.util.spec_from_file_location("touch_calibrate", DEPLOY / "touch-calibrate.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def apply(matrix, point):
    a, b, c, d, e, f = matrix
    x, y = point
    return a * x + b * y + c, d * x + e * y + f


def test_corner_order_matches_the_frontend(cal):
    assert cal.CORNERS == ("TOP-LEFT", "TOP-RIGHT", "BOTTOM-RIGHT", "BOTTOM-LEFT")
    js = (ROOT / "frontend/js/views/calibrate.js").read_text(encoding="utf-8")
    assert 'CORNER_CLASSES = ["tl", "tr", "br", "bl"]' in js


def test_progress_lines(cal):
    assert json.loads(cal.corner_line(0)) == {"corner": 0}
    assert json.loads(cal.corner_line(3)) == {"corner": 3}
    assert json.loads(cal.done_line()) == {"done": True}
    line = cal.error_line("Ingen pekskärm hittades")
    assert json.loads(line) == {"error": "Ingen pekskärm hittades"}
    for text in (cal.corner_line(1), cal.done_line(), line):
        assert "\n" not in text


def test_cross_targets_match_the_css(cal):
    css = (ROOT / "frontend/css/settings.css").read_text(encoding="utf-8")
    size = int(re.search(r"\.calibrate-cross \{[^}]*width: (\d+)px", css).group(1))
    inset = int(re.search(r"\.calibrate-cross\.tl \{ left: (\d+)px; top: (\d+)px", css).group(1))
    assert cal.CROSS_CENTER_PX == inset + size // 2
    tl, tr, br, bl = cal.cross_targets(1280, 800)
    assert tl == pytest.approx((60 / 1280, 60 / 800))
    assert tr == pytest.approx((1220 / 1280, 60 / 800))
    assert br == pytest.approx((1220 / 1280, 740 / 800))
    assert bl == pytest.approx((60 / 1280, 740 / 800))


def test_matrix_is_identity_when_taps_hit_the_targets(cal):
    targets = cal.cross_targets(1280, 800)
    assert cal.compute_matrix(targets, targets) == pytest.approx((1, 0, 0, 0, 1, 0))


def test_matrix_maps_a_shifted_touch_area_onto_the_screen(cal):
    # The visible screen covers only the top-right quarter of the touch area.
    targets = cal.cross_targets(1280, 800)
    taps = [(0.5 + x / 2, y / 2) for x, y in targets]
    m = cal.compute_matrix(taps, targets)
    for tap, target in zip(taps, targets):
        assert apply(m, tap) == pytest.approx(target)
    assert apply(m, (0.5, 0.0)) == pytest.approx((0.0, 0.0))
    assert apply(m, (1.0, 0.5)) == pytest.approx((1.0, 1.0))


def test_matrix_with_corner_targets(cal):
    taps = [(0.1, 0.2), (0.9, 0.2), (0.9, 0.8), (0.1, 0.8)]
    m = cal.compute_matrix(taps, cal.CORNER_TARGETS)
    assert apply(m, (0.1, 0.2)) == pytest.approx((0.0, 0.0))
    assert apply(m, (0.9, 0.8)) == pytest.approx((1.0, 1.0))


def test_taps_in_the_wrong_order_are_refused(cal):
    targets = cal.cross_targets(1280, 800)
    with pytest.raises(cal.CalibrationError):
        cal.compute_matrix([targets[1], targets[0], targets[3], targets[2]], targets)


def test_a_stray_tap_is_refused(cal):
    # E.g. the "Avbryt" button in the middle of the screen pressed instead of the last cross.
    targets = cal.cross_targets(1280, 800)
    with pytest.raises(cal.CalibrationError):
        cal.compute_matrix([targets[0], targets[1], targets[2], (0.5, 0.5)], targets)


def test_config_text(cal):
    text = cal.config_text(["1:2:Touch", "1:2:Touch_Mouse"], (1, 0, 0, 0, 1, 0))
    assert 'input "1:2:Touch" calibration_matrix 1.000000 0.000000 0.000000 0.000000 1.000000 0.000000' in text
    assert text.count("calibration_matrix") == 2
    assert text.startswith("#")


class FakeDevice:
    def __init__(self, cal, monkeypatch, taps, out_path):
        self.swaymsgs = []
        it = iter(taps)
        monkeypatch.setattr(cal, "find_touch_device", lambda path=None: ("/dev/input/event0", "Touch", 0x35, 0x36))
        monkeypatch.setattr(cal, "open_device", lambda path: 7)
        monkeypatch.setattr(cal, "close_device", lambda fd: None)
        monkeypatch.setattr(cal, "abs_range", lambda fd, code: (0, 1000))
        monkeypatch.setattr(cal, "wait_for_tap", lambda fd, xc, yc, timeout=None: next(it))
        monkeypatch.setattr(cal, "sway_socket", lambda: "/run/user/1000/sway-ipc.sock")
        monkeypatch.setattr(cal, "matching_inputs", lambda sock, name: ["1:2:Touch"])
        monkeypatch.setattr(cal, "output_size", lambda sock, name: (1280, 800))
        monkeypatch.setattr(cal, "swaymsg", self.fake_swaymsg)
        self.out_path = out_path

    def fake_swaymsg(self, sock, *args):
        self.swaymsgs.append(args)
        return subprocess.CompletedProcess(["swaymsg"], 0, "", "")


def run_main(cal, argv):
    buf = io.StringIO()
    with redirect_stdout(buf):
        try:
            rc = cal.main(argv)
        except SystemExit as e:
            rc = e.code
    return rc, [json.loads(l) for l in buf.getvalue().splitlines()]


def test_progress_run_reports_each_corner_then_done(cal, monkeypatch, tmp_path):
    out = tmp_path / "touch-calibration.conf"
    out.write_text("# old\n", encoding="utf-8")
    targets = cal.cross_targets(1280, 800)
    raw = [(round(x * 1000), round(y * 1000)) for x, y in targets]
    dev = FakeDevice(cal, monkeypatch, raw, out)
    rc, lines = run_main(cal, ["--progress", "--out", str(out)])
    assert rc == 0
    assert lines == [{"corner": 0}, {"corner": 1}, {"corner": 2}, {"corner": 3}, {"done": True}]
    assert "calibration_matrix" in out.read_text(encoding="utf-8")
    assert any("calibration_matrix" in " ".join(a) for a in dev.swaymsgs)


def test_progress_run_with_bad_taps_reports_an_error_and_keeps_the_old_file(cal, monkeypatch, tmp_path):
    out = tmp_path / "touch-calibration.conf"
    out.write_text("# old\n", encoding="utf-8")
    FakeDevice(cal, monkeypatch, [(500, 500)] * 4, out)
    rc, lines = run_main(cal, ["--progress", "--out", str(out)])
    assert rc != 0
    assert lines[:4] == [{"corner": 0}, {"corner": 1}, {"corner": 2}, {"corner": 3}]
    assert list(lines[4]) == ["error"]
    assert len(lines) == 5
    assert out.read_text(encoding="utf-8") == "# old\n"


def test_progress_run_reports_a_timeout(cal, monkeypatch, tmp_path):
    out = tmp_path / "touch-calibration.conf"
    FakeDevice(cal, monkeypatch, [None], out)
    rc, lines = run_main(cal, ["--progress", "--out", str(out)])
    assert rc != 0
    assert lines == [{"corner": 0}, {"error": cal.MSG_TIMEOUT}]
    assert not out.exists()


def test_progress_run_without_a_touchscreen(cal, monkeypatch):
    monkeypatch.setattr(cal, "find_touch_device", lambda path=None: None)
    rc, lines = run_main(cal, ["--progress"])
    assert rc != 0
    assert lines == [{"error": cal.MSG_NO_DEVICE}]


def test_save_replaces_the_file_whole(cal, tmp_path):
    out = tmp_path / "touch-calibration.conf"
    out.write_text("x" * 5000, encoding="utf-8")
    cal.save_conf(str(out), "# new\n")
    assert out.read_text(encoding="utf-8") == "# new\n"
    assert [p.name for p in tmp_path.iterdir()] == ["touch-calibration.conf"]


def test_calibrator_imports_on_this_machine(cal):
    # The app starts it with its own interpreter: standard library only.
    src = (DEPLOY / "touch-calibrate.py").read_text(encoding="utf-8")
    imports = set(re.findall(r"^(?:import|from) (\w+)", src, re.M))
    assert imports <= set(sys.stdlib_module_names), imports - set(sys.stdlib_module_names)
