"""Data model: packages with links, their states and (de)serialization.

The objects belong to the engine (own thread). The UI only gets
snapshots as dicts (``to_dict``), never the objects themselves.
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
    COLLECTOR = "collector"  # link collector: checked, not yet started
    QUEUE = "queue"  # download list


class LinkState(str, enum.Enum):
    # Link collector
    UNCHECKED = "unchecked"
    CHECKING = "checking"
    ONLINE = "online"
    OFFLINE = "offline"
    UNKNOWN = "unknown"  # check not possible (no plugin, error)
    # download list
    QUEUED = "queued"
    STARTING = "starting"  # hoster plugin resolves the direct link
    DOWNLOADING = "downloading"
    WAITING = "waiting"  # temporary error, retry from retry_at
    PAUSED = "paused"  # stopped by the user
    FINISHED = "finished"
    SKIPPED = "skipped"  # file already existed
    FAILED = "failed"


#: States in which the link is finished on disk.
DONE_STATES = frozenset({LinkState.FINISHED, LinkState.SKIPPED})
#: States in which a download task is currently running.
ACTIVE_STATES = frozenset({LinkState.STARTING, LinkState.DOWNLOADING})


class ExtractState(str, enum.Enum):
    NONE = "none"  # nothing (yet) to extract
    PENDING = "pending"  # waiting in the extraction queue
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    PASSWORD = "password"  # no known password fits


@dataclass
class Link:
    url: str
    id: str = field(default_factory=new_id)
    name: str = ""  # file name (from container, online check or download)
    size: int | None = None
    hoster: str = ""
    state: LinkState = LinkState.UNCHECKED
    message: str = ""  # status/error text for display
    downloaded: int = 0
    attempts: int = 0
    retry_at: float = 0.0
    via: str = ""  # multi-hoster used for the download, now or earlier (e.g. "Real-Debrid")
    # runtime only, not saved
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
    source: str = ""  # origin, e.g. name of the DLC file
    folder: str = ""  # target folder (absolute); empty = default from the settings
    added: float = field(default_factory=time.time)
    extract_state: ExtractState = ExtractState.NONE
    extract_progress: float = 0.0
    extract_message: str = ""
    extracted: list[str] = field(default_factory=list)  # first volumes of already extracted archives
    auto_name: bool = False  # derive the name from the file names after the link check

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
        """Totals for the package row."""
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
