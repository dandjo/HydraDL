"""Qt-Modelle für QML: Paketbaum (Paket → Links) und Kontenliste."""

from __future__ import annotations

import itertools
import time
from typing import Any

from PySide6.QtCore import (QAbstractItemModel, QAbstractListModel, QByteArray, QModelIndex, QPersistentModelIndex,
                            Qt, Property, Signal, Slot)

from ..i18n import N_, _
from . import fmt

COLUMNS = {
    "queue": [("name", N_("Name")), ("size", N_("Size")), ("hoster", N_("Hoster")), ("progress", N_("Progress")),
              ("speed", N_("Speed")), ("eta", N_("Time Left")), ("status", N_("Status"))],
    "collector": [("name", N_("Name")), ("size", N_("Size")), ("hoster", N_("Hoster")), ("status", N_("Status"))],
}
# Spalten mit Zahlen: rechtsbündig (Inhalt und Kopf)
RIGHT_ALIGNED = frozenset({"size", "speed", "eta"})
COLLECTOR_COUNTS = (("online", N_("{count} online")), ("offline", N_("{count} offline")),
                    ("unknown", N_("{count} unknown")), ("checking", N_("{count} being checked")),
                    ("unchecked", N_("{count} not checked")))

KIND_ROLE = Qt.UserRole + 1
ID_ROLE = Qt.UserRole + 2
PROGRESS_ROLE = Qt.UserRole + 3
STATE_ROLE = Qt.UserRole + 4
ICON_ROLE = Qt.UserRole + 5
COLUMN_KEY_ROLE = Qt.UserRole + 6
PACKAGE_ID_ROLE = Qt.UserRole + 7

_ROLE_NAMES = {
    Qt.DisplayRole: b"display",
    Qt.ToolTipRole: b"toolTip",
    KIND_ROLE: b"kind",
    ID_ROLE: b"itemId",
    PROGRESS_ROLE: b"progress",
    STATE_ROLE: b"itemState",
    ICON_ROLE: b"iconName",
    COLUMN_KEY_ROLE: b"columnKey",
    PACKAGE_ID_ROLE: b"packageId",
}


class _PackageNode:
    __slots__ = ("key", "data", "links")

    def __init__(self, key: int, data: dict[str, Any]) -> None:
        self.key = key
        self.links: list[dict[str, Any]] = list(data.get("links", []))
        self.data = {k: v for k, v in data.items() if k != "links"}


class PackageTreeModel(QAbstractItemModel):
    """Zwei Ebenen: Pakete (oben) und ihre Links (Kinder)."""

    linkCountChanged = Signal()
    packageCountChanged = Signal()

    def __init__(self, stage: str, parent=None) -> None:
        super().__init__(parent)
        self.stage = stage
        self._columns = COLUMNS[stage]
        self._packages: list[_PackageNode] = []
        self._by_key: dict[int, _PackageNode] = {}
        self._row_of: dict[str, int] = {}
        self._keys = itertools.count(1)

    # -- Qt-Schnittstelle --------------------------------------------------
    def roleNames(self) -> dict[int, QByteArray]:
        return {k: QByteArray(v) for k, v in _ROLE_NAMES.items()}

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(self._columns)

    def rowCount(self, parent=QModelIndex()) -> int:
        if not parent.isValid():
            return len(self._packages)
        if parent.internalId() == 0 and parent.column() == 0:
            return len(self._packages[parent.row()].links)
        return 0

    def index(self, row: int, column: int, parent=QModelIndex()) -> QModelIndex:
        if column < 0 or column >= len(self._columns) or row < 0:
            return QModelIndex()
        if not parent.isValid():
            return self.createIndex(row, column, 0) if row < len(self._packages) else QModelIndex()
        if parent.internalId() != 0:
            return QModelIndex()
        node = self._packages[parent.row()]
        return self.createIndex(row, column, node.key) if row < len(node.links) else QModelIndex()

    def parent(self, index=QModelIndex()) -> QModelIndex:  # type: ignore[override]
        if not index.isValid() or index.internalId() == 0:
            return QModelIndex()
        node = self._by_key.get(index.internalId())
        if node is None:
            return QModelIndex()
        return self.createIndex(self._row_of[node.data["id"]], 0, 0)

    def hasChildren(self, parent=QModelIndex()) -> bool:
        return self.rowCount(parent) > 0

    def headerData(self, section: int, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole and 0 <= section < len(self._columns):
            return _(self._columns[section][1])
        return None

    @Slot(int, result=str)
    def columnKey(self, section: int) -> str:
        return self._columns[section][0] if 0 <= section < len(self._columns) else ""

    @Slot(int, result=bool)
    def isRightAligned(self, section: int) -> bool:
        return self.columnKey(section) in RIGHT_ALIGNED

    def retranslate(self) -> None:
        """Nach einem Sprachwechsel alle Texte neu anfordern (ohne Reset, damit Auf-/Zuklappen bleibt)."""
        last = len(self._columns) - 1
        self.headerDataChanged.emit(Qt.Horizontal, 0, last)
        for row, node in enumerate(self._packages):
            self.dataChanged.emit(self.createIndex(row, 0, 0), self.createIndex(row, last, 0))
            if node.links:
                self.dataChanged.emit(self.createIndex(0, 0, node.key),
                                      self.createIndex(len(node.links) - 1, last, node.key))

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole) -> Any:
        if not index.isValid():
            return None
        key = self._columns[index.column()][0]
        if index.internalId() == 0:
            node = self._packages[index.row()]
            return self._package_data(node, key, role)
        node = self._by_key.get(index.internalId())
        if node is None or index.row() >= len(node.links):
            return None
        return self._link_data(node, node.links[index.row()], key, role)

    # -- Darstellung ---------------------------------------------------------
    def _package_data(self, node: _PackageNode, key: str, role: int) -> Any:
        p = node.data
        if role == KIND_ROLE:
            return "package"
        if role in (ID_ROLE, PACKAGE_ID_ROLE):
            return p["id"]
        if role == COLUMN_KEY_ROLE:
            return key
        if role == STATE_ROLE:
            return p.get("extract_state", "none")
        if role == ICON_ROLE:
            return {"done": "archive-extract", "running": "archive-extract", "failed": "dialog-warning",
                    "password": "dialog-password"}.get(p.get("extract_state"), "package-x-generic")
        if role == PROGRESS_ROLE:
            if p.get("extract_state") == "running":
                return float(p.get("extract_progress", 0))
            total = p.get("total_size")
            return min(1.0, p.get("total_downloaded", 0) / total) if total else -1.0
        if role == Qt.ToolTipRole:
            tip = [p.get("name", "")]
            if p.get("extract_message"):
                tip.append(p["extract_message"])
            if p.get("comment"):
                tip.append(p["comment"])
            if p.get("source"):
                tip.append(_("Source: {source}").format(source=p["source"]))
            return "\n".join(tip)
        if role != Qt.DisplayRole:
            return None
        if key == "name":
            return p.get("name", "")
        if key == "size":
            return fmt.size(p.get("total_size"))
        if key == "hoster":
            return ", ".join(sorted({l.get("hoster") or "?" for l in node.links}))
        if key == "progress":
            total = p.get("total_size")
            if p.get("extract_state") == "running":
                return fmt.percent(float(p.get("extract_progress", 0)))
            return fmt.percent(p.get("total_downloaded", 0) / total) if total else ""
        if key == "speed":
            return fmt.speed(p.get("total_speed"))
        if key == "eta":
            total = p.get("total_size")
            remaining = (total - p.get("total_downloaded", 0)) if total else None
            return fmt.eta(remaining, p.get("total_speed", 0))
        if key == "status":
            if self.stage == "collector":
                states = [l.get("state") for l in node.links]
                parts = [_(label).format(count=states.count(s)) for s, label in COLLECTOR_COUNTS
                         if states.count(s)]
                return ", ".join(parts)
            return fmt.package_status(p)
        return ""

    def _link_data(self, node: _PackageNode, l: dict[str, Any], key: str, role: int) -> Any:
        if role == KIND_ROLE:
            return "link"
        if role == ID_ROLE:
            return l["id"]
        if role == PACKAGE_ID_ROLE:
            return node.data["id"]
        if role == COLUMN_KEY_ROLE:
            return key
        if role == STATE_ROLE:
            return l.get("state", "")
        if role == ICON_ROLE:
            return fmt.LINK_STATE_ICON.get(l.get("state", ""), "question")
        if role == PROGRESS_ROLE:
            if l.get("state") in ("finished", "skipped"):
                return 1.0
            return min(1.0, l.get("downloaded", 0) / l["size"]) if l.get("size") else -1.0
        if role == Qt.ToolTipRole:
            via = _("Loaded via {service}").format(service=l["via"]) if l.get("via") else ""
            return "\n".join(x for x in (l.get("name"), l.get("url"), via, l.get("message")) if x)
        if role != Qt.DisplayRole:
            return None
        if key == "name":
            return l.get("name") or l.get("url", "")
        if key == "size":
            return fmt.size(l.get("size"))
        if key == "hoster":
            hoster = l.get("hoster") or "?"
            return _("{hoster} via {service}").format(hoster=hoster, service=l["via"]) if l.get("via") else hoster
        if key == "progress":
            if l.get("state") in ("finished", "skipped"):
                return fmt.percent(1.0)
            return fmt.percent(l.get("downloaded", 0) / l["size"]) if l.get("size") else ""
        if key == "speed":
            return fmt.speed(l.get("speed"))
        if key == "eta":
            if l.get("state") != "downloading" or not l.get("size"):
                return ""
            return fmt.eta(l["size"] - l.get("downloaded", 0), l.get("speed", 0))
        if key == "status":
            return fmt.link_status(l)
        return ""

    # -- Aktualisierung aus Engine-Ereignissen --------------------------------
    def _reindex(self) -> None:
        self._row_of = {n.data["id"]: i for i, n in enumerate(self._packages)}

    def _counts_changed(self) -> None:
        self.linkCountChanged.emit()
        self.packageCountChanged.emit()

    def reset(self, packages: list[dict[str, Any]]) -> None:
        self.beginResetModel()
        self._packages = [_PackageNode(next(self._keys), p) for p in packages if p.get("stage") == self.stage]
        self._by_key = {n.key: n for n in self._packages}
        self._reindex()
        self.endResetModel()
        self._counts_changed()

    def has_package(self, pid: str) -> bool:
        return pid in self._row_of

    def add_package(self, pkg: dict[str, Any]) -> None:
        if pkg.get("stage") != self.stage or pkg["id"] in self._row_of:
            return
        row = len(self._packages)
        self.beginInsertRows(QModelIndex(), row, row)
        node = _PackageNode(next(self._keys), pkg)
        self._packages.append(node)
        self._by_key[node.key] = node
        self._row_of[pkg["id"]] = row
        self.endInsertRows()
        self._counts_changed()

    def remove_package(self, pid: str) -> bool:
        row = self._row_of.get(pid)
        if row is None:
            return False
        self.beginRemoveRows(QModelIndex(), row, row)
        node = self._packages.pop(row)
        self._by_key.pop(node.key, None)
        self._reindex()
        self.endRemoveRows()
        self._counts_changed()
        return True

    def update_package(self, pkg: dict[str, Any]) -> bool:
        row = self._row_of.get(pkg["id"])
        if row is None:
            return False
        node = self._packages[row]
        node.data.update({k: v for k, v in pkg.items() if k != "links"})
        self.dataChanged.emit(self.createIndex(row, 0, 0), self.createIndex(row, len(self._columns) - 1, 0))
        return True

    def _link_row(self, node: _PackageNode, lid: str) -> int:
        return next((i for i, l in enumerate(node.links) if l["id"] == lid), -1)

    def update_link(self, pid: str, link: dict[str, Any]) -> bool:
        row = self._row_of.get(pid)
        if row is None:
            return False
        node = self._packages[row]
        lrow = self._link_row(node, link["id"])
        if lrow < 0:
            return False
        node.links[lrow] = link
        self.dataChanged.emit(self.createIndex(lrow, 0, node.key),
                              self.createIndex(lrow, len(self._columns) - 1, node.key))
        return True

    def remove_link(self, pid: str, lid: str) -> bool:
        row = self._row_of.get(pid)
        if row is None:
            return False
        node = self._packages[row]
        lrow = self._link_row(node, lid)
        if lrow < 0:
            return False
        self.beginRemoveRows(self.createIndex(row, 0, 0), lrow, lrow)
        node.links.pop(lrow)
        self.endRemoveRows()
        self._counts_changed()
        return True

    def refresh_waiting(self) -> None:
        """Countdown der wartenden Links aktualisieren (jede Sekunde)."""
        col = next((i for i, column in enumerate(self._columns) if column[0] == "status"), None)
        if col is None:
            return
        for node in self._packages:
            for lrow, link in enumerate(node.links):
                if link.get("state") == "waiting":
                    idx = self.createIndex(lrow, col, node.key)
                    self.dataChanged.emit(idx, idx, [Qt.DisplayRole])

    # -- Abfragen aus QML ------------------------------------------------------
    def _get_link_count(self) -> int:
        return sum(len(n.links) for n in self._packages)

    def _get_package_count(self) -> int:
        return len(self._packages)

    linkCount = Property(int, _get_link_count, notify=linkCountChanged)
    packageCount = Property(int, _get_package_count, notify=packageCountChanged)

    @Slot(result="QStringList")
    def packageIds(self) -> list[str]:
        return [n.data["id"] for n in self._packages]

    @Slot("QVariantList", result="QStringList")
    def idsForIndexes(self, indexes: list) -> list[str]:
        """Eindeutige Item-IDs (Paket oder Link) zu ausgewählten Indizes, in Reihenfolge."""
        out: dict[str, None] = {}
        for idx in indexes:
            if isinstance(idx, QPersistentModelIndex):
                idx = QModelIndex(idx)
            if isinstance(idx, QModelIndex) and idx.isValid():
                value = self.data(idx, ID_ROLE)
                if value:
                    out.setdefault(value, None)
        return list(out)

    @Slot("QStringList", result="QStringList")
    def packageIdsFor(self, item_ids: list[str]) -> list[str]:
        """Paket-IDs zu Paket- oder Link-IDs."""
        wanted = set(item_ids)
        out: dict[str, None] = {}
        for node in self._packages:
            if node.data["id"] in wanted or any(l["id"] in wanted for l in node.links):
                out.setdefault(node.data["id"], None)
        return list(out)

    @Slot("QStringList", result="QStringList")
    def linkIdsFor(self, item_ids: list[str]) -> list[str]:
        """Link-IDs zu Paket- oder Link-IDs (Pakete werden zu all ihren Links)."""
        wanted = set(item_ids)
        out: dict[str, None] = {}
        for node in self._packages:
            whole = node.data["id"] in wanted
            for l in node.links:
                if whole or l["id"] in wanted:
                    out.setdefault(l["id"], None)
        return list(out)

    @Slot(str, result="QVariantMap")
    def packageInfo(self, pid: str) -> dict[str, Any]:
        row = self._row_of.get(pid)
        if row is None:
            return {}
        d = dict(self._packages[row].data)
        d["passwordsText"] = "\n".join(d.get("passwords") or [])
        return d

    def find_package(self, pid: str) -> dict[str, Any] | None:
        row = self._row_of.get(pid)
        return self._packages[row].data if row is not None else None


class AccountsModel(QAbstractListModel):
    ROLES = {
        Qt.UserRole + 1: b"accountId", Qt.UserRole + 2: b"hoster", Qt.UserRole + 3: b"label",
        Qt.UserRole + 4: b"accountEnabled", Qt.UserRole + 5: b"valid", Qt.UserRole + 6: b"premium",
        Qt.UserRole + 7: b"statusText", Qt.UserRole + 8: b"detailText", Qt.UserRole + 9: b"canLogin",
        Qt.UserRole + 10: b"title", Qt.UserRole + 11: b"multiHoster",
    }

    countChanged = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._items: list[dict[str, Any]] = []

    def roleNames(self) -> dict[int, QByteArray]:
        return {k: QByteArray(v) for k, v in self.ROLES.items()}

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._items)

    def set_accounts(self, items: list[dict[str, Any]]) -> None:
        self.beginResetModel()
        self._items = list(items)
        self.endResetModel()
        self.countChanged.emit()

    def retranslate(self) -> None:
        if self._items:
            self.dataChanged.emit(self.index(0), self.index(len(self._items) - 1))

    count = Property(int, lambda self: len(self._items), notify=countChanged)

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole) -> Any:
        if not index.isValid() or index.row() >= len(self._items):
            return None
        a = self._items[index.row()]
        name = self.ROLES.get(role)
        if name == b"accountId":
            return a["id"]
        if name == b"hoster":
            return a["hoster"]
        if name in (b"label", None) and role == Qt.DisplayRole:
            return a["label"]
        if name == b"label":
            return a["label"]
        if name == b"accountEnabled":
            return a["enabled"]
        if name == b"valid":
            return a["valid"] is not False
        if name == b"premium":
            return bool(a["premium"])
        if name in (b"canLogin", b"title", b"multiHoster"):
            from .. import hosters

            plugin = hosters.plugin_by_name(a["hoster"])
            if name == b"title":
                return plugin.display_name() if plugin else a["hoster"]
            if name == b"multiHoster":
                return bool(plugin and plugin.multi_hoster)
            return bool(plugin and plugin.login_url)
        if name == b"statusText":
            if not a["enabled"]:
                return _("Disabled")
            if a["valid"] is None:
                return _("Not checked yet")
            if a["valid"] is False:
                return a["message"] or _("Invalid")
            if a.get("blocked_until", 0) > time.time():
                return _("Limit reached – paused until {time}").format(time=fmt.clock(a["blocked_until"]))
            return _("Premium") if a["premium"] else (a["message"] or _("Free account"))
        if name == b"detailText":
            parts = []
            if a.get("expires"):
                parts.append(_("valid until {date}").format(date=fmt.date(a["expires"])))
            if a.get("traffic_left") is not None:
                parts.append(_("traffic left: {size}").format(size=fmt.size(a["traffic_left"])))
            if a.get("checked_at"):
                parts.append(_("checked {time}").format(time=fmt.date_time(a["checked_at"])))
            if a.get("valid") and a.get("premium") and a.get("message"):
                parts.append(a["message"])  # z. B. Fair-Use-Stand
            return " · ".join(parts)
        return None
