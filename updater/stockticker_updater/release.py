"""Fetching, unpacking and building one version of the app.

The source is GitHub's tarball of the repository's main branch. Only VERSION, release.json,
requirements.lock, backend/ and frontend/ are taken from it. There is no signature: the trust is
HTTPS to github.com plus whoever may push to main (the owner's choice).
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import tarfile
import zlib
from collections.abc import Callable
from pathlib import Path

from .versions import parse_version

EXPECTED_TOP = frozenset({"VERSION", "release.json", "requirements.lock", "backend", "frontend"})
TOP_FILES = frozenset({"VERSION", "release.json", "requirements.lock"})
BRANCH = "main"
_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9_.-]{1,100}")

RunFn = Callable[..., tuple[int, str, str]]  # run(args: list[str], cwd: str | None = None)


class PackageError(ValueError):
    """The tarball or its manifest is malformed or unsafe."""


class BuildError(RuntimeError):
    """Creating the venv or installing into it failed."""


def archive_url(repo: str) -> str:
    if not isinstance(repo, str) or not _REPO.fullmatch(repo) or repo.split("/")[1] in (".", ".."):
        raise ValueError(f"invalid repo {repo!r}")
    return f"https://github.com/{repo}/archive/refs/heads/{BRANCH}.tar.gz"


def fetch(repo: str, http_get: Callable[[str], bytes]) -> bytes:
    return http_get(archive_url(repo))  # validates before any request


def repack(archive: bytes) -> bytes:
    """GitHub's archive (everything under one `<repo>-main/` directory) -> a tarball with only the
    app's own entries at the top level. What is kept is checked by _validated_members as usual."""
    out = io.BytesIO()
    try:
        with _open(archive) as src, tarfile.open(fileobj=out, mode="w:gz", compresslevel=1) as dst:
            roots: set[str] = set()
            for m in src:
                root, _, name = m.name.partition("/")
                roots.add(root)
                if name.split("/")[0] not in EXPECTED_TOP:
                    continue  # docs/, deploy/, updater/, ...: not part of the app
                info = tarfile.TarInfo(name)
                info.type, info.mode, info.mtime, info.linkname = m.type, m.mode, m.mtime, m.linkname
                info.size = m.size if m.isreg() else 0
                dst.addfile(info, src.extractfile(m) if m.isreg() else None)
    except (tarfile.TarError, EOFError, zlib.error, OSError) as e:
        raise PackageError(f"corrupt archive: {e}") from e
    if len(roots) != 1:
        raise PackageError(f"expected one top-level directory, got {sorted(roots)[:5]}")
    return out.getvalue()


# --- tarball ----------------------------------------------------------------------------------

def _open(tar: bytes) -> tarfile.TarFile:
    try:
        return tarfile.open(fileobj=io.BytesIO(tar), mode="r:gz")
    except (tarfile.TarError, EOFError, zlib.error, OSError) as e:
        raise PackageError(f"not a gzip tarball: {e}") from e


def _validated_members(tf: tarfile.TarFile) -> list[tarfile.TarInfo]:
    """Every member checked before anything is written: only plain files and directories, no
    absolute paths, no `..`, no links or devices, no duplicates, exactly the expected top level."""
    try:
        members = tf.getmembers()
    except (tarfile.TarError, EOFError, zlib.error, OSError) as e:
        raise PackageError(f"corrupt tarball: {e}") from e
    seen: set[str] = set()
    tops: set[str] = set()
    for m in members:
        name = m.name
        if not name or "\\" in name or "\x00" in name or name.startswith("/"):
            raise PackageError(f"unsafe member name {name!r}")
        parts = name.rstrip("/").split("/")
        if any(p in ("", ".", "..") for p in parts):
            raise PackageError(f"unsafe member name {name!r}")
        if not (m.isreg() or m.isdir()):
            raise PackageError(f"member {name!r} is not a regular file or directory")
        key = "/".join(parts)
        if key in seen:
            raise PackageError(f"duplicate member {name!r}")
        seen.add(key)
        top = parts[0]
        if top not in EXPECTED_TOP:
            raise PackageError(f"unexpected top-level entry {top!r}")
        if top in TOP_FILES:
            if len(parts) != 1 or not m.isreg():
                raise PackageError(f"{top} must be a file")
        elif len(parts) == 1 and not m.isdir():
            raise PackageError(f"{top} must be a directory")
        tops.add(top)
    if tops != EXPECTED_TOP:
        raise PackageError(f"missing top-level entries: {sorted(EXPECTED_TOP - tops)}")
    return members


def unpack(tar: bytes, dest: Path) -> None:
    """Extract into `dest` (which must not exist). Validates first: a rejected tarball leaves no
    trace; a failure during extraction removes `dest` again."""
    dest = Path(dest)
    if os.path.lexists(dest):
        raise PackageError(f"{dest} already exists")
    with _open(tar) as tf:
        members = _validated_members(tf)
        dest.mkdir()
        try:
            if hasattr(tarfile, "data_filter"):
                tf.extractall(dest, members=members, filter="data")
            else:  # python3.11 < 3.11.4 (Bookworm may ship one): same checks done by hand
                _extract_manually(tf, members, dest)
        except tarfile.TarError as e:
            shutil.rmtree(dest, ignore_errors=True)
            raise PackageError(f"extraction refused: {e}") from e
        except BaseException:
            shutil.rmtree(dest, ignore_errors=True)
            raise


def _extract_manually(tf: tarfile.TarFile, members: list[tarfile.TarInfo], dest: Path) -> None:
    for m in members:
        target = dest.joinpath(*m.name.rstrip("/").split("/"))
        if m.isdir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        src = tf.extractfile(m)
        if src is None:
            raise PackageError(f"cannot read {m.name!r}")
        with src, open(target, "xb") as f:
            if hasattr(os, "fchmod"):  # via the fd, never by path; like filter="data": no setuid, no o+w
                os.fchmod(f.fileno(), 0o755 if m.mode & 0o100 else 0o644)
            shutil.copyfileobj(src, f)


# --- manifest ---------------------------------------------------------------------------------

def _parse_manifest(version_text: str, release_json_text: str) -> dict:
    version = version_text.strip()
    if parse_version(version) is None:
        raise PackageError(f"bad VERSION {version_text!r}")
    try:
        data = json.loads(release_json_text)
    except ValueError as e:
        raise PackageError(f"release.json is not JSON: {e}") from e
    level = data.get("deploy_level") if isinstance(data, dict) else None
    if type(level) is not int or level < 0:  # type(): bool is an int subclass
        raise PackageError(f"bad deploy_level {level!r}")
    return {"version": version, "deploy_level": level}


def read_manifest(directory: Path) -> dict:
    """{"version": str, "deploy_level": int} from an unpacked release's VERSION + release.json."""
    d = Path(directory)
    try:
        return _parse_manifest((d / "VERSION").read_text("utf-8"), (d / "release.json").read_text("utf-8"))
    except (OSError, UnicodeDecodeError) as e:
        raise PackageError(f"cannot read manifest: {e}") from e


def peek_manifest(tar: bytes) -> dict:
    """The manifest straight from the repacked tarball, before anything touches disk."""
    with _open(tar) as tf:
        members = {m.name: m for m in _validated_members(tf)}

        def text(name: str) -> str:
            f = tf.extractfile(members[name])
            if f is None:
                raise PackageError(f"cannot read {name}")
            try:
                return f.read().decode("utf-8")
            except UnicodeDecodeError as e:
                raise PackageError(f"{name} is not UTF-8") from e

        return _parse_manifest(text("VERSION"), text("release.json"))


# --- build ------------------------------------------------------------------------------------

SMOKE_CHECK = "import stockticker.main"


def build_venv(directory: Path, run: RunFn, pip_cache: Path) -> None:
    """Create directory/venv with ONLY the hash-locked dependencies, then smoke-check the app.

    Runs in the release's FINAL path (releases/<v>): venv scripts hard-code absolute paths.

    Contract with the app unit (Task 15): the backend package itself is never pip-installed
    (installing it, even editable, would make pip fetch setuptools from PyPI without a hash pin).
    systemd starts the app from the release's source tree:

        /data/app/current/venv/bin/uvicorn --app-dir /data/app/current/backend \\
            stockticker.main:app --factory ...

    so stockticker/config.py's Path(__file__).parents[2] is the release directory and finds
    VERSION and frontend/ there. The smoke check imports the app the same way (cwd = backend/),
    which also proves every locked dependency imports on this device. Any failure raises
    BuildError; the caller deletes the release and never writes venv/.complete.
    """
    d = Path(directory)
    venv = d / "venv"
    steps: list[tuple[list[str], str | None]] = [
        (["python3", "-m", "venv", str(venv)], None),
        ([str(venv / "bin" / "pip"), "install", "--require-hashes", "-r", str(d / "requirements.lock"),
          "--cache-dir", str(pip_cache)], None),
        ([str(venv / "bin" / "python"), "-c", SMOKE_CHECK], str(d / "backend")),
    ]
    for args, cwd in steps:
        rc, _out, err = run(args, cwd=cwd)
        if rc != 0:
            raise BuildError(f"{' '.join(args[:3])} failed ({rc}): {err.strip()[-2000:]}")
