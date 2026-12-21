"""Ed25519 release signatures.

The key file holds the raw 32-byte public key, base64. The `.sig` asset is the raw 64-byte
signature over the exact tarball bytes. A checksum shipped in the same release would only catch a
broken download; a signature also rejects a forged release served over a hostile hotel network.
"""

from __future__ import annotations

import base64
import binascii

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


def verify(pubkey_b64: str, data: bytes, sig: bytes) -> bool:
    """True only for a valid signature by that key. Never raises: anything odd is a rejection."""
    try:
        raw = base64.b64decode((pubkey_b64 or "").strip(), validate=True)
    except (binascii.Error, ValueError):
        return False
    if len(raw) != 32 or not isinstance(sig, (bytes, bytearray)) or len(sig) != 64:
        return False
    try:
        Ed25519PublicKey.from_public_bytes(raw).verify(bytes(sig), data)
    except (InvalidSignature, ValueError):
        return False
    except Exception:  # noqa: BLE001 - a crypto backend surprise must still mean "not verified"
        return False
    return True
