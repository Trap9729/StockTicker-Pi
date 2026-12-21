"""Strict X.Y.Z versions.

Duplicated from the app on purpose (a broken app release must never break the updater), and
stricter: the version comes from request.json, written by an unprivileged process, and ends up
in URLs and paths under /data/app. Only ASCII digits, no leading zeros, no prefix, nothing else.
"""

from __future__ import annotations

import re

_STRICT = re.compile(r"(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})")


def parse_version(s: object) -> tuple[int, int, int] | None:
    if not isinstance(s, str):
        return None
    m = _STRICT.fullmatch(s)  # fullmatch: "$" would accept a trailing newline
    return (int(m[1]), int(m[2]), int(m[3])) if m else None


def is_newer(candidate: object, active: str | None) -> bool:
    """True when `candidate` is a valid version strictly newer than `active` (None: nothing active)."""
    c = parse_version(candidate)
    if c is None:
        return False
    if active is None:
        return True
    a = parse_version(active)
    return a is None or c > a
