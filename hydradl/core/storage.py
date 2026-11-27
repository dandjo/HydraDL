"""Persistence: atomic writing and the saved package list."""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path

from .model import ACTIVE_STATES, LinkState, Package

log = logging.getLogger(__name__)


def atomic_write_text(path: Path, text: str, mode: int = 0o600) -> None:
    """Writes to a temporary file first, then replaces atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def save_packages(path: Path, packages: list[Package], meta: dict | None = None) -> None:
    data = {"version": 1, "meta": meta or {}, "packages": [p.to_dict() for p in packages]}
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=1))


def load_packages(path: Path) -> tuple[list[Package], dict]:
    """Returns (packages, metadata)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [], {}
    except (OSError, ValueError) as exc:
        log.error("Package list %s not readable: %s", path, exc)
        backup = path.with_suffix(".broken")
        try:
            os.replace(path, backup)
            log.error("Broken package list moved to %s", backup)
        except OSError:
            pass
        return [], {}
    packages = []
    for raw in data.get("packages", []):
        try:
            pkg = Package.from_dict(raw)
        except (KeyError, ValueError, TypeError) as exc:
            log.warning("Package skipped (%s): %r", exc, raw.get("name"))
            continue
        for link in pkg.links:
            # Downloads running at exit are resumed at the next start.
            if link.state in ACTIVE_STATES or link.state == LinkState.WAITING:
                link.state = LinkState.QUEUED
                link.message = ""
            elif link.state == LinkState.CHECKING:
                link.state = LinkState.UNCHECKED
        packages.append(pkg)
    return packages, dict(data.get("meta") or {})
