"""Where the programs of this user leave word for each other about a console."""

from __future__ import annotations

import os
from pathlib import Path


def place(address: str, kind: str, port: int | None = None) -> Path:
    """A file of this user about a console, which its programs find by its address."""
    base = os.environ.get("XDG_RUNTIME_DIR")
    if base is None:
        base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    name = address if port is None else f"{address}-{port}"
    return Path(base) / "rc3ds" / f"{name}.{kind}"


def make_private(directory: Path) -> None:
    """Has a directory of this user exist, which nobody else can look into."""
    directory.mkdir(parents=True, exist_ok=True)
    directory.chmod(0o700)
