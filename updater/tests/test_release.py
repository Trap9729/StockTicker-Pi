import json
import os
import tarfile

import pytest
from conftest import as_archive, make_tarball

from stockticker_updater import release
from stockticker_updater.release import BuildError, PackageError
from stockticker_updater.versions import is_newer, parse_version


# --- versions ---------------------------------------------------------------------------------

@pytest.mark.parametrize("s,expected", [("0.1.0", (0, 1, 0)), ("1.20.300", (1, 20, 300)), ("0.0.0", (0, 0, 0))])
def test_parse_version_strict_ok(s, expected):
    assert parse_version(s) == expected


@pytest.mark.parametrize("s", [
    "v0.1.0", "0.1", "0.1.0.0", "0.1.0\n", " 0.1.0", "01.1.0", "0.1.0-rc1", "../0.1.0", "0.1.0/..",
    "0.1.0/../../etc", "", None, 1, "٠.١.٠", "0.1.0 ", "1234567.0.0",
])
def test_parse_version_rejects(s):
    assert parse_version(s) is None


def test_is_newer():
    assert is_newer("0.10.0", "0.9.9")
    assert not is_newer("0.2.0", "0.2.0")
    assert not is_newer("0.1.0", "0.2.0")
    assert not is_newer("bad", "0.1.0")
    assert is_newer("0.1.0", None)


# --- fetch ------------------------------------------------------------------------------------

def test_fetch_downloads_the_main_branch():
    got = []
    assert release.fetch("o/r", lambda url: got.append(url) or b"T") == b"T"
    assert got == ["https://github.com/o/r/archive/refs/heads/main.tar.gz"]


@pytest.mark.parametrize("repo", ["", "o", "o/r/x", "o/r?x=1", "o/.."])
def test_fetch_validates_the_repo_before_any_request(repo):
    def http_get(url):
        raise AssertionError("must not be called")

    with pytest.raises(ValueError):
        release.fetch(repo, http_get)


# --- repack -----------------------------------------------------------------------------------

def test_repack_keeps_only_the_app(tmp_path):
    long_name = "backend/" + "d" * 90 + "/" + "f" * 90 + ".py"  # needs a pax header
    release.unpack(release.repack(as_archive(make_tarball("0.3.0", extra=[(long_name, b"x")]))), tmp_path / "d")
    assert {p.name for p in (tmp_path / "d").iterdir()} == release.EXPECTED_TOP
    assert (tmp_path / "d" / "VERSION").read_text() == "0.3.0\n"
    assert (tmp_path / "d" / long_name).read_bytes() == b"x"
    if os.name != "nt":
        assert os.stat(tmp_path / "d" / "frontend" / "run.sh").st_mode & 0o111


@pytest.mark.parametrize("extra", [
    [("backend/../../evil", b"x")],
    [("backend/link", None, tarfile.SYMTYPE, "/etc/passwd")],
    [("VERSION", b"0.3.0\n")],
])
def test_repack_does_not_hide_bad_members_from_the_checks(extra):
    with pytest.raises(PackageError):
        release.peek_manifest(release.repack(as_archive(make_tarball(extra=extra))))


def test_repack_rejects_garbage_and_several_roots():
    with pytest.raises(PackageError):
        release.repack(b"not a tarball")
    with pytest.raises(PackageError):
        release.repack(make_tarball())


# --- unpack -----------------------------------------------------------------------------------

def test_unpack_extracts_expected_tree(tmp_path):
    dest = tmp_path / "0.3.0.partial"
    release.unpack(make_tarball("0.3.0"), dest)
    assert sorted(p.name for p in dest.iterdir()) == ["VERSION", "backend", "frontend", "release.json", "requirements.lock"]
    assert (dest / "backend" / "stockticker" / "__init__.py").is_file()
    if os.name != "nt":
        assert os.stat(dest / "frontend" / "run.sh").st_mode & 0o111


@pytest.mark.parametrize("extra", [
    [("../evil", b"x")],
    [("backend/../../evil", b"x")],
    [("/etc/evil", b"x")],
    [("backend/link", None, tarfile.SYMTYPE, "/etc/passwd")],
    [("backend/hard", None, tarfile.LNKTYPE, "VERSION")],
    [("backend/dev", None, tarfile.CHRTYPE, "")],
    [("backend/fifo", None, tarfile.FIFOTYPE, "")],
    [("extra.txt", b"x")],  # unexpected top-level entry
    [("VERSION", b"0.3.0\n")],  # duplicate member: a later copy would silently win
    [("backend\\..\\evil", b"x")],
    [("./backend/x", b"x")],
])
def test_unpack_rejects_bad_members_and_leaves_dest_untouched(tmp_path, extra):
    dest = tmp_path / "0.3.0.partial"
    with pytest.raises(ValueError):
        release.unpack(make_tarball("0.3.0", extra=extra), dest)
    assert not dest.exists()
    assert not (tmp_path / "evil").exists()


def test_unpack_rejects_traversal(tmp_path):
    dest = tmp_path / "0.3.0.partial"
    with pytest.raises(ValueError):
        release.unpack(make_tarball(extra=[("../evil", b"x")]), dest)
    assert not dest.exists() and not (tmp_path / "evil").exists()


@pytest.mark.parametrize("missing", ["VERSION", "release.json", "requirements.lock", "backend", "frontend"])
def test_unpack_requires_exact_top_level(tmp_path, missing):
    with pytest.raises(PackageError):
        release.unpack(make_tarball(skip={missing}), tmp_path / "d")


def test_unpack_rejects_version_as_directory(tmp_path):
    tar = make_tarball(skip={"VERSION"}, extra=[("VERSION", None, tarfile.DIRTYPE, "")])
    with pytest.raises(PackageError):
        release.unpack(tar, tmp_path / "d")


def test_unpack_rejects_garbage(tmp_path):
    with pytest.raises(PackageError):
        release.unpack(b"not a tarball", tmp_path / "d")
    with pytest.raises(PackageError):
        release.unpack(make_tarball()[:200], tmp_path / "d")  # truncated download
    assert not (tmp_path / "d").exists()


def test_unpack_refuses_existing_dest(tmp_path):
    dest = tmp_path / "d"
    dest.mkdir()
    with pytest.raises(PackageError):
        release.unpack(make_tarball(), dest)


def test_unpack_without_data_filter_falls_back_to_safe_manual_extraction(tmp_path, monkeypatch):
    # Bookworm's python3.11 may predate the tarfile filter backport (3.11.4).
    monkeypatch.delattr(tarfile, "data_filter", raising=False)
    dest = tmp_path / "d"
    release.unpack(make_tarball("0.3.0"), dest)
    assert (dest / "VERSION").read_text() == "0.3.0\n"
    assert (dest / "frontend" / "index.html").read_bytes() == b"<!doctype html>"
    if os.name != "nt":
        assert os.stat(dest / "frontend" / "run.sh").st_mode & 0o777 == 0o755
        assert os.stat(dest / "VERSION").st_mode & 0o777 == 0o644


def test_unpack_failure_midway_removes_dest(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(tarfile.TarFile, "extractall", boom)
    monkeypatch.setattr(release, "_extract_manually", boom)
    dest = tmp_path / "d"
    with pytest.raises(OSError):
        release.unpack(make_tarball(), dest)
    assert not dest.exists()


# --- manifest ---------------------------------------------------------------------------------

def test_read_manifest(tmp_path):
    release.unpack(make_tarball("0.3.0", deploy_level=2), tmp_path / "d")
    assert release.read_manifest(tmp_path / "d") == {"version": "0.3.0", "deploy_level": 2}


def test_peek_manifest_reads_from_memory():
    assert release.peek_manifest(make_tarball("0.4.1", deploy_level=3)) == {"version": "0.4.1", "deploy_level": 3}


@pytest.mark.parametrize("version_text,release_json", [
    ("0.3", {"deploy_level": 1}), ("0.3.0", {}), ("0.3.0", {"deploy_level": "1"}),
    ("0.3.0", {"deploy_level": True}), ("0.3.0", {"deploy_level": -1}), ("0.3.0", []),
])
def test_read_manifest_rejects_bad_content(tmp_path, version_text, release_json):
    d = tmp_path / "d"
    d.mkdir()
    (d / "VERSION").write_text(version_text)
    (d / "release.json").write_text(json.dumps(release_json))
    with pytest.raises(PackageError):
        release.read_manifest(d)


# --- build ------------------------------------------------------------------------------------

def test_build_venv_installs_only_hash_locked_deps_then_smoke_checks(tmp_path):
    calls = []
    d = tmp_path / "0.3.0"

    def run(args, cwd=None):
        calls.append((args, cwd))
        return 0, "", ""

    release.build_venv(d, run, tmp_path / "cache")
    venv = d / "venv" / "bin"
    assert calls == [
        (["python3", "-m", "venv", str(d / "venv")], None),
        ([str(venv / "pip"), "install", "--require-hashes", "-r", str(d / "requirements.lock"),
          "--cache-dir", str(tmp_path / "cache")], None),
        # The backend package is NOT pip-installed (no unpinned setuptools build step): systemd
        # runs uvicorn --app-dir <release>/backend, so the smoke check imports from there too.
        ([str(venv / "python"), "-c", "import stockticker.main"], str(d / "backend")),
    ]


@pytest.mark.parametrize("failing", ["--require-hashes", "import stockticker.main", "venv"])
def test_build_venv_failure_raises(tmp_path, failing):
    def run(args, cwd=None):
        return (1, "", "boom") if failing in args or (failing == "venv" and args[:3] == ["python3", "-m", "venv"]) \
            else (0, "", "")

    with pytest.raises(BuildError):
        release.build_venv(tmp_path / "d", run, tmp_path / "cache")
