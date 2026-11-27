"""Import of container files (.dlc) and link lists (text)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import httpx

from ..i18n import _
from .linkparse import extract_urls

MAX_CONTAINER_SIZE = 20 * 1024 * 1024


class ContainerError(Exception):
    """Container unreadable; carries a user-facing message."""


@dataclass
class ContainerLink:
    url: str
    name: str = ""
    size: int | None = None


@dataclass
class ContainerPackage:
    name: str
    links: list[ContainerLink] = field(default_factory=list)
    passwords: list[str] = field(default_factory=list)
    comment: str = ""


def is_container(path: Path) -> bool:
    return path.suffix.lower() == ".dlc"


async def read_container(path: Path, client: httpx.AsyncClient, dlc_service_url: str = "") -> list[ContainerPackage]:
    try:
        if path.stat().st_size > MAX_CONTAINER_SIZE:
            raise ContainerError(_("{name}: file is too large for a container").format(name=path.name))
        raw = path.read_bytes()
    except OSError as exc:
        raise ContainerError(f"{path.name}: {exc.strerror or exc}") from exc

    if is_container(path):
        from .dlc import decrypt_dlc

        packages = await decrypt_dlc(raw, client, dlc_service_url)
        for pkg in packages:
            if not pkg.name:
                pkg.name = path.stem
        return [p for p in packages if p.links]

    urls = extract_urls(raw.decode("utf-8", "replace"))
    if not urls:
        raise ContainerError(_("{name}: no links found").format(name=path.name))
    # empty name: after the link check the engine names the package from the file names
    return [ContainerPackage(name="", links=[ContainerLink(u) for u in urls])]
