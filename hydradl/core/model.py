"""Datenmodell: Pakete mit Links, ihre Zustände und die (De-)Serialisierung.

Die Objekte gehören der Engine (eigener Thread). Die Oberfläche bekommt nur
Momentaufnahmen als dict (``to_dict``), nie die Objekte selbst.
"""

from __future__ import annotations

import enum
import time
import uuid
from dataclasses import dataclass, field
from typing import Any


def new_id() -> str:
    return uuid.uuid4().hex[:12]


class Stage(str, enum.Enum):
    COLLECTOR = "collector"  # Linksammler: geprüft, noch nicht gestartet
    QUEUE = "queue"  # Downloadliste


class LinkState(str, enum.Enum):
    # Linksammler
    UNCHECKED = "unchecked"
    CHECKING = "checking"
    ONLINE = "online"
    OFFLINE = "offline"
    UNKNOWN = "unknown"  # Prüfung nicht möglich (kein Plugin, Fehler)
    # Downloadliste
    QUEUED = "queued"
    STARTING = "starting"  # Hoster-Plugin ermittelt den Direktlink
    DOWNLOADING = "downloading"
    WAITING = "waiting"  # vorübergehender Fehler, neuer Versuch ab retry_at
    PAUSED = "paused"  # vom Nutzer gestoppt
    FINISHED = "finished"
    SKIPPED = "skipped"  # Datei existierte bereits
    FAILED = "failed"


#: Zustände, in denen der Link fertig auf der Platte liegt.
DONE_STATES = frozenset({LinkState.FINISHED, LinkState.SKIPPED})
#: Zustände, in denen gerade ein Download-Task läuft.
ACTIVE_STATES = frozenset({LinkState.STARTING, LinkState.DOWNLOADING})


class ExtractState(str, enum.Enum):
    NONE = "none"  # (noch) nichts zu entpacken
    PENDING = "pending"  # wartet auf Entpack-Warteschlange
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    PASSWORD = "password"  # kein bekanntes Passwort passt


@dataclass
class Link:
    url: str
    id: str = field(default_factory=new_id)
    name: str = ""  # Dateiname (aus Container, Online-Prüfung oder Download)
    size: int | None = None
    hoster: str = ""
    state: LinkState = LinkState.UNCHECKED
    message: str = ""  # Status-/Fehlertext für die Anzeige
    downloaded: int = 0
    attempts: int = 0
    retry_at: float = 0.0
    via: str = ""  # Multi-Hoster, über den geladen wird/wurde (z. B. "Real-Debrid")
    # nur zur Laufzeit, nicht gespeichert
    speed: float = 0.0

    _PERSIST = ("url", "id", "name", "size", "hoster", "state", "message", "downloaded", "attempts", "retry_at",
                "via")

    def to_dict(self) -> dict[str, Any]:
        d = {k: getattr(self, k) for k in self._PERSIST}
        d["state"] = self.state.value
        d["speed"] = self.speed
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Link":
        kwargs = {k: d[k] for k in cls._PERSIST if k in d}
        kwargs["state"] = LinkState(kwargs.get("state", LinkState.UNCHECKED))
        return cls(**kwargs)

    @property
    def progress(self) -> float:
        if self.state in DONE_STATES:
            return 1.0
        if self.size:
            return min(1.0, self.downloaded / self.size)
        return 0.0


@dataclass
class Package:
    name: str
    id: str = field(default_factory=new_id)
    stage: Stage = Stage.COLLECTOR
    links: list[Link] = field(default_factory=list)
    passwords: list[str] = field(default_factory=list)
    comment: str = ""
    source: str = ""  # Herkunft, z. B. Name der DLC-Datei
    folder: str = ""  # Zielordner (absolut); leer = Standard aus den Einstellungen
    added: float = field(default_factory=time.time)
    extract_state: ExtractState = ExtractState.NONE
    extract_progress: float = 0.0
    extract_message: str = ""
    extracted: list[str] = field(default_factory=list)  # erste Volumes bereits entpackter Archive
    auto_name: bool = False  # Name nach der Linkprüfung aus den Dateinamen ableiten

    _PERSIST = ("name", "id", "passwords", "comment", "source", "folder", "added",
                "extract_state", "extract_message", "extracted", "auto_name")

    def to_dict(self, with_links: bool = True) -> dict[str, Any]:
        d: dict[str, Any] = {k: getattr(self, k) for k in self._PERSIST}
        d["stage"] = self.stage.value
        d["extract_state"] = self.extract_state.value
        d["extract_progress"] = self.extract_progress
        d.update(self.totals())
        if with_links:
            d["links"] = [link.to_dict() for link in self.links]
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Package":
        kwargs = {k: d[k] for k in cls._PERSIST if k in d}
        kwargs["extract_state"] = ExtractState(kwargs.get("extract_state", ExtractState.NONE))
        pkg = cls(stage=Stage(d.get("stage", Stage.COLLECTOR)), **kwargs)
        pkg.links = [Link.from_dict(x) for x in d.get("links", [])]
        return pkg

    def totals(self) -> dict[str, Any]:
        """Summen für die Paketzeile."""
        size = 0
        size_known = True
        done = 0
        speed = 0.0
        finished = 0
        for link in self.links:
            if link.size is None:
                size_known = False
            else:
                size += link.size
            done += link.size if (link.state in DONE_STATES and link.size) else link.downloaded
            speed += link.speed
            finished += link.state in DONE_STATES
        return {
            "total_size": size if size_known else None,
            "total_downloaded": done,
            "total_speed": speed,
            "links_total": len(self.links),
            "links_finished": finished,
        }
