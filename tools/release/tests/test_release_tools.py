import base64
import io
import json
import os
import tarfile

import keygen
import make_release as mr
import pytest
from cryptography.hazmat.primitives import serialization

from stockticker_updater import release as updater_release
from stockticker_updater.sign import verify

SHA = "0123456789abcdef0123456789abcdef01234567"


# --- keygen -----------------------------------------------------------------------------------

def test_keygen_writes_private_and_public_key(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    out = tmp_path / "home" / ".stockticker" / "release-key"
    pub_file = repo / "deploy" / "release-key.pub"
    pub = keygen.generate(out, pub_file, repo_root=repo)
    assert pub_file.read_bytes() == (pub + "\n").encode()
    assert len(base64.b64decode(pub)) == 32
    if os.name != "nt":
        assert os.stat(out).st_mode & 0o777 == 0o600
    key = serialization.load_pem_private_key(out.read_bytes(), password=None)
    assert verify(pub, b"data", key.sign(b"data"))  # the updater accepts what this key signs


def test_keygen_refuses_private_key_inside_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    with pytest.raises(keygen.KeygenError):
        keygen.generate(repo / "secret" / "key", repo / "deploy" / "release-key.pub", repo_root=repo)
    assert not (repo / "secret").exists()


def test_keygen_never_overwrites(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    out = tmp_path / "key"
    out.write_text("existing")
    with pytest.raises(keygen.KeygenError):
        keygen.generate(out, repo / "release-key.pub", repo_root=repo)
    assert out.read_text() == "existing"
    pub_file = repo / "release-key.pub"
    pub_file.write_text("trusted\n")
    with pytest.raises(keygen.KeygenError):
        keygen.generate(tmp_path / "key2", pub_file, repo_root=repo)
    assert pub_file.read_text() == "trusted\n" and not (tmp_path / "key2").exists()


# --- fakes for make_release -------------------------------------------------------------------

def git_archive(version="0.1.0", extra=()):
    """Shaped like `git archive --format=tar HEAD`: pax global header, everything tracked."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT, pax_headers={"comment": SHA}) as tf:
        def add(name, data=None, mode=0o644, kind=tarfile.REGTYPE, linkname=""):
            info = tarfile.TarInfo(name)
            info.mtime = 1_766_000_000
            info.uid, info.uname = 1000, "ivan"
            info.type, info.linkname = kind, linkname
            if kind == tarfile.REGTYPE:
                info.mode = mode
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
            else:
                info.mode = 0o775
                tf.addfile(info)

        add(".gitignore", b"dist/\n")
        add("README.md", b"# readme\n")
        add("VERSION", f"{version}\n".encode())
        add("release.json", json.dumps({"deploy_level": 1}).encode())
        add("requirements.lock", b"x==1 --hash=sha256:00\n")
        add("backend/", kind=tarfile.DIRTYPE)
        add("backend/pyproject.toml", b"[project]\n")
        add("backend/stockticker/", kind=tarfile.DIRTYPE)
        add("backend/stockticker/__init__.py", b"")
        add("docs/", kind=tarfile.DIRTYPE)
        add("docs/spec.md", b"spec")
        add("frontend/", kind=tarfile.DIRTYPE)
        add("frontend/index.html", b"<!doctype html>")
        add("tools/release/make_release.py", b"#!/usr/bin/env python\n", mode=0o755)
        add("updater/stockticker_updater/__init__.py", b"")
        for e in extra:
            add(*e)
    return buf.getvalue()


class FakeGit:
    def __init__(self, archive=None, porcelain=b"", tags=b"", lock_status=b""):
        self.archive = archive if archive is not None else git_archive()
        self.porcelain, self.tags, self.lock_status = porcelain, tags, lock_status
        self.calls = []

    def __call__(self, args):
        self.calls.append(args)
        if args[:3] == ["git", "status", "--porcelain"]:
            return 0, (self.lock_status if "--" in args else self.porcelain), b""
        if args[:2] == ["git", "tag"]:
            return 0, self.tags, b""
        if args[:3] == ["uv", "pip", "compile"]:
            return 0, b"", b""
        if args[:2] == ["git", "archive"]:
            return 0, self.archive, b""
        if args[:2] == ["git", "rev-parse"]:
            return 0, (SHA + "\n").encode(), b""
        if args[:3] == ["gh", "release", "create"]:
            return 0, b"", b""
        raise AssertionError(f"unexpected command {args}")


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    (root / "deploy").mkdir(parents=True)
    (root / "VERSION").write_text("0.1.0\n")
    key = tmp_path / "keys" / "release-key"
    pub = keygen.generate(key, root / "deploy" / "release-key.pub", repo_root=root)
    return root, key, pub


# --- make_release -----------------------------------------------------------------------------

def test_dirty_tree_is_refused(repo):
    root, key, _ = repo
    git = FakeGit(porcelain=b" M backend/stockticker/app.py\n")
    with pytest.raises(mr.ReleaseError, match="dirty"):
        mr.make_release(root, key, git, dry_run=True, echo=lambda s: None)
    assert not any(c[:2] == ["git", "archive"] for c in git.calls)
    assert not (root / "dist").exists()


def test_existing_tag_is_refused(repo):
    root, key, _ = repo
    git = FakeGit(tags=b"v0.1.0\n")
    with pytest.raises(mr.ReleaseError, match="tag"):
        mr.make_release(root, key, git, dry_run=True, echo=lambda s: None)
    assert not (root / "dist").exists()


def test_lock_that_changes_is_refused(repo):
    root, key, _ = repo
    git = FakeGit(lock_status=b" M requirements.lock\n")
    with pytest.raises(mr.ReleaseError, match="requirements.lock"):
        mr.make_release(root, key, git, dry_run=True, echo=lambda s: None)
    assert mr.LOCK_CMD in git.calls
    assert not (root / "dist").exists()


def test_lock_command_is_the_documented_one():
    assert mr.LOCK_CMD == ["uv", "pip", "compile", "backend/pyproject.toml", "--generate-hashes", "--python-version",
                           "3.11", "--python-platform", "aarch64-unknown-linux-gnu", "-o", "requirements.lock"]


def test_tarball_has_exactly_the_release_members_and_the_updater_accepts_it(tmp_path):
    tar = mr.build_tarball(git_archive("0.1.0"), "0.1.0")
    with tarfile.open(fileobj=io.BytesIO(tar), mode="r:gz") as tf:
        names = tf.getnames()
        assert {n.split("/")[0] for n in names} == mr.EXPECTED_TOP
        assert all(m.uid == 0 and m.uname == "" for m in tf.getmembers())
    assert "README.md" not in names and not any(n.startswith(("docs", "tools", "updater")) for n in names)
    assert tar == mr.build_tarball(git_archive("0.1.0"), "0.1.0")  # reproducible
    assert updater_release.peek_manifest(tar) == {"version": "0.1.0", "deploy_level": 1}
    updater_release.unpack(tar, tmp_path / "0.1.0.partial")
    assert (tmp_path / "0.1.0.partial" / "backend" / "stockticker" / "__init__.py").is_file()


def test_tarball_refuses_links(tmp_path):
    archive = git_archive(extra=[("frontend/link", None, 0o777, tarfile.SYMTYPE, "../VERSION")])
    with pytest.raises(mr.ReleaseError, match="link"):
        mr.build_tarball(archive, "0.1.0")


def test_tarball_refuses_version_mismatch():
    with pytest.raises(mr.ReleaseError, match="VERSION"):
        mr.build_tarball(git_archive("0.1.0"), "0.2.0")


def test_dry_run_signs_the_tarball_bytes_and_only_prints_gh(repo):
    root, key, pub = repo
    git = FakeGit()
    printed = []
    cmd = mr.make_release(root, key, git, dry_run=True, echo=printed.append)
    tar = (root / "dist" / "stockticker-0.1.0.tar.gz").read_bytes()
    sig = (root / "dist" / "stockticker-0.1.0.tar.gz.sig").read_bytes()
    assert len(sig) == 64
    assert verify(pub, tar, sig)
    assert not verify(pub, tar + b"x", sig)
    assert not any(c[0] == "gh" for c in git.calls)
    assert cmd[:4] == ["gh", "release", "create", "v0.1.0"]
    assert cmd[-2:] == ["--target", SHA]
    assert "--notes-file" in cmd and "--title" in cmd
    assert any("dry run" in p and "gh release create v0.1.0" in p for p in printed)


def test_real_run_invokes_gh_through_the_runner(repo):
    root, key, _ = repo
    git = FakeGit()
    notes = root / "notes.md"
    notes.write_text("Nytt: grafer")
    mr.make_release(root, key, git, notes_file=notes, echo=lambda s: None)
    gh = [c for c in git.calls if c[0] == "gh"]
    assert len(gh) == 1 and gh[0][gh[0].index("--notes-file") + 1] == str(notes)


def test_wrong_key_is_refused(repo, tmp_path):
    root, _, _ = repo
    other = tmp_path / "other-key"
    keygen.generate(other, tmp_path / "other.pub", repo_root=root)
    with pytest.raises(mr.ReleaseError, match="does not match"):
        mr.make_release(root, other, FakeGit(), dry_run=True, echo=lambda s: None)


def test_missing_public_key_is_refused(repo):
    root, key, _ = repo
    (root / "deploy" / "release-key.pub").unlink()
    with pytest.raises(mr.ReleaseError, match="missing"):
        mr.make_release(root, key, FakeGit(), dry_run=True, echo=lambda s: None)
