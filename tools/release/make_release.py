"""Build, sign and publish a StockTicker release from a clean checkout (owner's PC).

    python tools/release/make_release.py --key %USERPROFILE%\\.stockticker\\release-key [--notes-file notes.md] [--dry-run]

Refuses when the working tree is dirty, when VERSION already has a tag, or when regenerating
requirements.lock changes it (commit the new lock first). Builds dist/stockticker-<v>.tar.gz from
`git archive HEAD` with exactly VERSION, release.json, requirements.lock, backend/ and frontend/
at the top level, signs it (raw Ed25519 over the tarball bytes → .sig), checks the signature
against deploy/release-key.pub, then runs `gh release create` (or only prints it with --dry-run).
"""

from __future__ import annotations

import argparse
import base64
import gzip
import io
import re
import shlex
import subprocess
import sys
import tarfile
from collections.abc import Callable
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

REPO_ROOT = Path(__file__).resolve().parents[2]
EXPECTED_TOP = frozenset({"VERSION", "release.json", "requirements.lock", "backend", "frontend"})
TOP_FILES = frozenset({"VERSION", "release.json", "requirements.lock"})
LOCK_CMD = [
    "uv", "pip", "compile", "backend/pyproject.toml", "--generate-hashes",
    "--python-version", "3.11", "--python-platform", "aarch64-unknown-linux-gnu", "-o", "requirements.lock",
]
_VERSION = re.compile(r"(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})")

Run = Callable[[list[str]], tuple[int, bytes, bytes]]


class ReleaseError(Exception):
    pass


def subprocess_runner(cwd: Path) -> Run:
    def run(args: list[str]) -> tuple[int, bytes, bytes]:
        p = subprocess.run(args, cwd=cwd, capture_output=True)
        return p.returncode, p.stdout, p.stderr

    return run


def _ok(run: Run, args: list[str]) -> bytes:
    rc, out, err = run(args)
    if rc != 0:
        raise ReleaseError(f"{shlex.join(args)} failed ({rc}): {err.decode('utf-8', 'replace').strip()}")
    return out


def read_version(root: Path) -> str:
    v = (root / "VERSION").read_text("utf-8").strip()
    if not _VERSION.fullmatch(v):
        raise ReleaseError(f"VERSION {v!r} is not X.Y.Z")
    return v


def check_clean(run: Run) -> None:
    if _ok(run, ["git", "status", "--porcelain"]).strip():
        raise ReleaseError("the working tree is dirty: commit or stash first")


def check_tag_absent(run: Run, version: str) -> None:
    if _ok(run, ["git", "tag", "--list", f"v{version}"]).strip():
        raise ReleaseError(f"tag v{version} already exists: bump VERSION")


def refresh_lock(run: Run) -> None:
    _ok(run, LOCK_CMD)
    if _ok(run, ["git", "status", "--porcelain", "--", "requirements.lock"]).strip():
        raise ReleaseError("requirements.lock changed when regenerated: review it, commit it, run again")


def build_tarball(archive: bytes, version: str) -> bytes:
    """Repack `git archive --format=tar` output into the release tarball: only the expected top
    level, only files and directories, normalised owners/modes, gzip without timestamp, so the
    same commit gives the same bytes."""
    members: list[tuple[tarfile.TarInfo, bytes | None]] = []
    tops: set[str] = set()
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as src:
        for m in src.getmembers():
            name = m.name.rstrip("/")
            top = name.split("/")[0]
            if top not in EXPECTED_TOP:
                continue
            if not (m.isreg() or m.isdir()):
                raise ReleaseError(f"{name} is a link or special file; releases may only contain files and directories")
            info = tarfile.TarInfo(name)
            info.mtime = m.mtime
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            data = None
            if m.isdir():
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
            else:
                f = src.extractfile(m)
                data = f.read() if f else b""
                info.size = len(data)
                info.mode = 0o755 if m.mode & 0o100 else 0o644
            members.append((info, data))
            tops.add(top)
    if tops != EXPECTED_TOP:
        raise ReleaseError(f"git archive lacks {sorted(EXPECTED_TOP - tops)}")
    version_member = next(d for i, d in members if i.name == "VERSION")
    if (version_member or b"").decode("utf-8").strip() != version:
        raise ReleaseError("VERSION in HEAD differs from the working tree")
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as out:
            for info, data in sorted(members, key=lambda x: x[0].name):
                out.addfile(info, io.BytesIO(data) if data is not None else None)
    return buf.getvalue()


def load_private_key(path: Path) -> Ed25519PrivateKey:
    key = serialization.load_pem_private_key(Path(path).read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ReleaseError(f"{path} is not an Ed25519 private key")
    return key


def sign_release(key: Ed25519PrivateKey, pub_file: Path, data: bytes) -> bytes:
    """Sign, after making sure the key matches the public key devices trust, and self-verify."""
    try:
        trusted = base64.b64decode(Path(pub_file).read_text("ascii").strip(), validate=True)
    except FileNotFoundError:
        raise ReleaseError(f"{pub_file} is missing: generate the key with tools/release/keygen.py") from None
    ours = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    if ours != trusted:
        raise ReleaseError(f"the private key does not match {pub_file}: devices would reject this release")
    sig = key.sign(data)
    try:
        Ed25519PublicKey.from_public_bytes(trusted).verify(sig, data)
    except InvalidSignature:
        raise ReleaseError("self-check of the signature failed") from None
    return sig


def make_release(root: Path, key_path: Path, run: Run, notes_file: Path | None = None,
                 dry_run: bool = False, echo: Callable[[str], None] = print) -> list[str]:
    root = Path(root)
    version = read_version(root)
    check_clean(run)
    check_tag_absent(run, version)
    refresh_lock(run)
    archive = _ok(run, ["git", "archive", "--format=tar", "HEAD"])
    tar = build_tarball(archive, version)
    sig = sign_release(load_private_key(key_path), root / "deploy" / "release-key.pub", tar)
    dist = root / "dist"
    dist.mkdir(exist_ok=True)
    tar_path = dist / f"stockticker-{version}.tar.gz"
    sig_path = dist / f"stockticker-{version}.tar.gz.sig"
    tar_path.write_bytes(tar)
    sig_path.write_bytes(sig)
    if notes_file is None:
        notes_file = dist / f"notes-{version}.md"
        notes_file.write_text(f"StockTicker {version}\n", "utf-8")
    sha = _ok(run, ["git", "rev-parse", "HEAD"]).decode("ascii").strip()
    cmd = ["gh", "release", "create", f"v{version}", str(tar_path), str(sig_path),
           "--title", f"v{version}", "--notes-file", str(notes_file),
           "--target", sha]  # tag exactly the commit that was archived (HEAD must be pushed)
    echo(f"built {tar_path} ({len(tar)} bytes) and {sig_path.name}")
    if dry_run:
        echo("dry run, would run: " + shlex.join(cmd))
    else:
        _ok(run, cmd)
        echo(f"published v{version}")
    return cmd


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--key", required=True, type=Path, help="private key from keygen.py")
    p.add_argument("--notes-file", type=Path, help="release notes shown in the app (default: a one-liner)")
    p.add_argument("--dry-run", action="store_true", help="build and sign, but only print the gh command")
    args = p.parse_args(argv)
    try:
        make_release(REPO_ROOT, args.key, subprocess_runner(REPO_ROOT), args.notes_file, args.dry_run)
    except ReleaseError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
