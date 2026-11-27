"""Einen Ordner auf neue DLC-Dateien beobachten, z. B. den Download-Ordner des Browsers."""

from __future__ import annotations

import os
from pathlib import Path

SUFFIX = ".dlc"

Signature = tuple[int, int]  # (Änderungszeit in ns, Größe)


class FolderWatch:
    """Meldet .dlc-Dateien genau einmal, sobald sie im Ordner fertig vorliegen.

    * Dateien, die beim Start der Beobachtung schon da sind, gelten als bekannt und bleiben unberührt.
    * Eine Datei gilt als fertig, wenn sie nicht leer ist und Größe und Änderungszeit über zwei
      Abfragen gleich bleiben. Firefox legt z. B. erst eine leere Platzhalterdatei an und ersetzt sie
      am Ende; Chromium benennt eine ``.crdownload``-Datei um.
    * Ändert sich eine bekannte Datei oder erscheint eine gelöschte wieder, zählt sie erneut als neu.
    * Ist der Ordner (vorübergehend) nicht lesbar, ändert sich nichts am Bekannten – sonst kämen nach
      der Rückkehr alle vorhandenen Dateien auf einmal.

    Die Dateien selbst werden nur gelesen, nie verschoben oder gelöscht.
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
        """Neue, fertig geschriebene Dateien seit der letzten Abfrage (sortiert)."""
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
            del self._seen[name]  # gelöscht: eine neue Datei gleichen Namens zählt wieder
        return sorted(ready)
