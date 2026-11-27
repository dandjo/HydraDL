"""URLs aus beliebigem Text ziehen und Paketnamen aus Dateinamen ableiten."""

from __future__ import annotations

import os
import re
from typing import Iterable

from ..i18n import _

_URL = re.compile(r"""https?://[^\s<>"'\]\[{}|\\^`]+""", re.IGNORECASE)
_TRAILING = ".,;:!?)»”’'\""

# Endungen, die beim Paketnamen wegfallen (Multipart-Archive zuerst)
_NAME_SUFFIXES = [
    re.compile(r"\.part\d+\.rar$", re.I),
    re.compile(r"\.(?:zip|7z|rar|tar)\.\d{3}$", re.I),
    re.compile(r"\.(?:z|r)\d{2}$", re.I),
    re.compile(r"\.\d{3}$", re.I),
    re.compile(r"\.(?:tar\.(?:gz|bz2|xz)|tgz)$", re.I),
    re.compile(r"\.[A-Za-z0-9]{1,5}$"),
]


def extract_urls(text: str) -> list[str]:
    """Alle http(s)-URLs in Reihenfolge, ohne Duplikate."""
    found: dict[str, None] = {}
    for m in _URL.finditer(text or ""):
        url = m.group(0).rstrip(_TRAILING)
        # eine schließende Klammer gehört nur dann dazu, wenn auch eine öffnende drin ist
        while url.endswith(")") and url.count("(") < url.count(")"):
            url = url[:-1]
        if len(url) > len("https://x"):
            found.setdefault(url, None)
    return list(found)


def strip_archive_suffix(filename: str) -> str:
    name = filename
    for pattern in _NAME_SUFFIXES:
        new = pattern.sub("", name)
        if new != name:
            return new
    return name


def guess_package_name(names: Iterable[str], fallback: str | None = None) -> str:
    """Gemeinsamer Name der Dateien ohne Volume-/Archivendung."""
    bases = [strip_archive_suffix(n) for n in names if n]
    if not bases:
        return fallback if fallback is not None else _("New package")
    if len(set(bases)) == 1:
        return bases[0]
    prefix = os.path.commonprefix(bases).rstrip(" ._-([")
    return prefix if len(prefix) >= 3 else bases[0]
