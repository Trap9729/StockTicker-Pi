"""Generate the Ed25519 release signing key pair (run once, on the owner's PC).

    python tools/release/keygen.py --out %USERPROFILE%\\.stockticker\\release-key

The private key (PEM, PKCS#8) goes to --out, which must be outside the repository, and is never
overwritten. The public key (raw 32 bytes, base64) goes to deploy/release-key.pub; install.sh
copies it to /etc/stockticker/release-key.pub on the read-only root, where the updater reads it.
Losing the private key means devices can only be updated over SSH again; leaking it means anyone
can push code that runs as root on the device. Keep a backup somewhere offline.
"""

from __future__ import annotations

import argparse
import base64
import os
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PUB = REPO_ROOT / "deploy" / "release-key.pub"


class KeygenError(Exception):
    pass


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def public_b64(priv: Ed25519PrivateKey) -> str:
    raw = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode("ascii")


def generate(out: Path, pub_out: Path = DEFAULT_PUB, repo_root: Path = REPO_ROOT, force_pub: bool = False) -> str:
    """Write a new private key to `out` (0600) and its public key to `pub_out`. Returns the public key."""
    out = Path(out).expanduser()
    pub_out = Path(pub_out)
    if _inside(out, repo_root):
        raise KeygenError(f"refusing to write the private key inside the repository: {out}")
    if out.exists():
        raise KeygenError(f"{out} already exists; refusing to overwrite a private key")
    if pub_out.exists() and not force_pub:
        raise KeygenError(f"{pub_out} already exists; pass --force-pub to replace the trusted key")
    priv = Ed25519PrivateKey.generate()
    pem = priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    out.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(pem)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(out, 0o600)  # on Windows this only sets read/write; the profile folder's ACL protects it
    pub = public_b64(priv)
    pub_out.parent.mkdir(parents=True, exist_ok=True)
    with open(pub_out, "w", encoding="ascii", newline="\n") as f:
        f.write(pub + "\n")
    return pub


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", required=True, type=Path, help="private key path, outside the repository")
    p.add_argument("--pub", type=Path, default=DEFAULT_PUB, help="public key file (default: deploy/release-key.pub)")
    p.add_argument("--force-pub", action="store_true", help="replace an existing public key file")
    args = p.parse_args(argv)
    try:
        pub = generate(args.out, args.pub, force_pub=args.force_pub)
    except KeygenError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"private key: {args.out}  (keep it secret, back it up offline)")
    print(f"public key:  {args.pub}")
    print(pub)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
