"""Einstellungen von HydraDL (JSON in ~/.config/hydradl/settings.json)."""

from __future__ import annotations

import dataclasses
import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import paths
from ..i18n import AUTO, LANGUAGES
from .storage import atomic_write_text

log = logging.getLogger(__name__)

FILE_EXISTS_ACTIONS = ("skip", "overwrite", "rename")
OVERWRITE_MODES = ("overwrite", "skip", "rename")
AFTER_EXTRACT_ACTIONS = ("keep", "trash", "delete")


@dataclass
class Settings:
    download_dir: str = field(default_factory=lambda: str(paths.default_download_dir()))
    package_subfolder: bool = True  # pro Paket ein Unterordner
    max_parallel_downloads: int = 3
    max_retries: int = 5
    file_exists_action: str = "skip"  # Datei existiert schon vor dem Download
    auto_extract: bool = True
    extract_subfolder: bool = False  # pro Archiv ein Unterordner
    extract_overwrite: str = "overwrite"
    after_extract: str = "keep"  # Archivteile nach erfolgreichem Entpacken
    passwords: list[str] = field(default_factory=list)  # globale Passwortliste
    autostart_after_import: bool = False  # Container direkt in die Downloadliste übernehmen und starten
    dlc_service_url: str = ""  # Entschlüsselungsdienst für DLC-Container; leer = DLC-Import nicht möglich
    dlc_watch: bool = False  # neue .dlc-Dateien im beobachteten Ordner automatisch übernehmen
    dlc_watch_dir: str = field(default_factory=lambda: str(paths.user_download_dir()))
    resume_on_start: bool = True  # liefen beim Beenden Downloads, beim Start fortsetzen
    speed_limit_kib: int = 0  # 0 = unbegrenzt
    close_to_tray: bool = False  # Fenster schließen = in den Systemabschnitt der Kontrollleiste
    language: str = "auto"  # "auto" (Systemsprache, sonst Englisch) oder ein Kürzel aus i18n.LANGUAGES

    def validate(self) -> "Settings":
        self.max_parallel_downloads = max(1, min(20, int(self.max_parallel_downloads)))
        self.max_retries = max(0, min(50, int(self.max_retries)))
        self.speed_limit_kib = max(0, int(self.speed_limit_kib))
        if self.file_exists_action not in FILE_EXISTS_ACTIONS:
            self.file_exists_action = "skip"
        if self.extract_overwrite not in OVERWRITE_MODES:
            self.extract_overwrite = "overwrite"
        if self.after_extract not in AFTER_EXTRACT_ACTIONS:
            self.after_extract = "keep"
        if self.language != AUTO and self.language not in LANGUAGES:
            self.language = AUTO
        self.passwords = [p for p in dict.fromkeys(str(p) for p in self.passwords) if p]
        self.dlc_service_url = str(self.dlc_service_url or "").strip()
        if self.dlc_service_url and not re.fullmatch(r"https?://[^\s/]+(/\S*)?", self.dlc_service_url, re.I):
            log.warning("Ignoring invalid DLC service address")
            self.dlc_service_url = ""
        if not self.download_dir:
            self.download_dir = str(paths.default_download_dir())
        self.dlc_watch = bool(self.dlc_watch)
        self.dlc_watch_dir = str(self.dlc_watch_dir or "").strip() or str(paths.user_download_dir())
        return self

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Settings":
        known = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in known}).validate()


def settings_path() -> Path:
    return paths.config_dir() / "settings.json"


def load_settings(path: Path | None = None) -> Settings:
    path = path or settings_path()
    try:
        return Settings.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return Settings()
    except (OSError, ValueError, TypeError) as exc:
        log.warning("Settings %s not readable (%s), using defaults", path, exc)
        return Settings()


def save_settings(settings: Settings, path: Path | None = None) -> None:
    path = path or settings_path()
    atomic_write_text(path, json.dumps(settings.to_dict(), indent=2, ensure_ascii=False))
