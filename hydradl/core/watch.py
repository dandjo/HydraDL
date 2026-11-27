"""Watch a folder for new DLC files, e.g. the browser's download folder."""

from __future__ import annotations

import os
from pathlib import Path

SUFFIX = ".dlc"

Signature = tuple[int, int]  # (modification time in ns, size)


class FolderWatch:
    """Reports .dlc files exactly once, as soon as they are complete in the folder.

    * Files already present when watching starts count as known and are left untouched.
    * A file counts as complete when it is non-empty and its size and modification time stay the same
      across two polls. Firefox, for example, first creates an empty placeholder file and replaces it
      at the end; Chromium renames a ``.crdownload`` file.
    * If a known file changes or a deleted one reappears, it counts as new again.
    * If the folder is (temporarily) unreadable, nothing changes about what is known - otherwise all
      existing files would show up at once after it returns.

    The files themselves are only read, never moved or deleted.
    """

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._seen: dict[str, Signature] = self._scan() or {}
        self._pending: dict[str, Signature] = {}

    def _scan(self) -> dict[str, Signature] | None:
        found: dict[str, Signature] = {}
        try:
            with os.scandir(self.folder) as entries:
                for entry in entries:
                    if not entry.name.lower().endswith(SUFFIX):
                        continue
                    try:
                        if not entry.is_file():
                            continue
                        st = entry.stat()
                    except OSError:
                        continue
                    found[entry.name] = (st.st_mtime_ns, st.st_size)
        except OSError:
            return None
        return found

    def poll(self) -> list[Path]:
        """New, completely written files since the last poll (sorted)."""
        current = self._scan()
        if current is None:
            return []
        ready: list[Path] = []
        pending: dict[str, Signature] = {}
        for name, sig in current.items():
            if self._seen.get(name) == sig:
                continue
            if sig[1] > 0 and self._pending.get(name) == sig:
                self._seen[name] = sig
                ready.append(self.folder / name)
            else:
                pending[name] = sig
        self._pending = pending
        for name in [n for n in self._seen if n not in current]:
            del self._seen[name]  # deleted: a new file of the same name counts again
        return sorted(ready)
