"""Plugin-Verzeichnis: ordnet URLs dem passenden Hoster-Plugin zu."""

from __future__ import annotations

from .base import HosterPlugin

# Reihenfolge = Priorität; DirectHTTP fängt als letztes alles übrige ab.
# Multi-Hoster werden in dieser Reihenfolge gefragt, wenn ein Link ohne eigenes Konto lädt.
_MODULES = (
    ("ddownload", "DDownload"),
    ("rapidgator", "Rapidgator"),
    ("onefichier", "OneFichier"),
    ("nitroflare", "Nitroflare"),
    ("realdebrid", "RealDebrid"),
    ("alldebrid", "AllDebrid"),
    ("premiumize", "Premiumize"),
    ("torbox", "TorBox"),
)
_PLUGIN_CLASSES: list[type[HosterPlugin]] = []


def _load() -> None:
    import importlib
    import logging

    from .direct import DirectHTTP

    found: list[type[HosterPlugin]] = []
    for module, cls in _MODULES:
        try:
            found.append(getattr(importlib.import_module(f"{__name__}.{module}"), cls))
        except (ImportError, AttributeError) as exc:
            logging.getLogger(__name__).error("Cannot load plugin %s: %s", module, exc)
    _PLUGIN_CLASSES[:] = [*found, DirectHTTP]


_instances: dict[str, HosterPlugin] = {}


def plugins() -> list[HosterPlugin]:
    if not _PLUGIN_CLASSES:
        _load()
    for cls in _PLUGIN_CLASSES:
        if cls.name not in _instances:
            _instances[cls.name] = cls()
    return [_instances[c.name] for c in _PLUGIN_CLASSES]


def plugin_for(url: str) -> HosterPlugin | None:
    for plugin in plugins():
        if not plugin.multi_hoster and plugin.matches(url):
            return plugin
    return None


def multi_hosters() -> list[HosterPlugin]:
    """Multi-Hoster (Debrid-Dienste) in Prioritätsreihenfolge."""
    return [p for p in plugins() if p.multi_hoster]


def plugin_by_name(name: str) -> HosterPlugin | None:
    return next((p for p in plugins() if p.name == name), None)


def account_plugins() -> list[HosterPlugin]:
    """Plugins, für die man Konten anlegen kann: erst Hoster, dann Multi-Hoster."""
    return sorted((p for p in plugins() if p.account_fields), key=lambda p: p.multi_hoster)
