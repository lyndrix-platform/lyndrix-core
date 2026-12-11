"""Paths below a fixed base directory — or a refusal.

Every file path built from a request value (theme id, user name, mount target)
goes through here, so the check that keeps it inside its base directory sits in
one place instead of being repeated, and slightly differently, at each call site.

The base is resolved first and the result is compared against it as a string
(``realpath`` + ``startswith``): symlinks are followed, ``..`` and absolute parts
are collapsed, and a result outside the base is refused.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable, Optional, Union

PathLike = Union[str, "os.PathLike[str]"]


def resolve_within(base: PathLike, *parts: str) -> Path:
    """``base`` joined with ``parts``, resolved; ``ValueError`` if it leaves ``base``.

    ``resolve_within(base)`` is the resolved base itself. Nothing needs to exist.
    """
    root = os.path.realpath(base)
    target = os.path.realpath(os.path.join(root, *parts))
    if target != root and not target.startswith(root.rstrip(os.sep) + os.sep):
        raise ValueError("path escapes its base directory")
    return Path(target)


def resolve_within_any(path: PathLike, roots: Iterable[PathLike]) -> Optional[Path]:
    """``path`` resolved, if it is one of ``roots`` or below one; otherwise ``None``."""
    target = os.path.realpath(path)
    for base in roots:
        root = os.path.realpath(base)
        if target == root:
            return Path(root)
        if target.startswith(root.rstrip(os.sep) + os.sep):
            return Path(target)
    return None
