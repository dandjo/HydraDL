"""Brücke zwischen QML und Engine (als Kontext-Property ``hydra``)."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Property, Signal, Slot
from PySide6.QtGui import QDesktopServices, QGuiApplication

from .. import __version__, hosters, paths
from ..core.engine import Engine
from ..core.storage import atomic_write_text
from ..i18n import AUTO, LANGUAGES, _
from . import fmt
from .models import AccountsModel, PackageTreeModel

log = logging.getLogger(__name__)


def _to_path(value: Any) -> str:
    if isinstance(value, QUrl):
        return value.toLocalFile() if value.isLocalFile() else value.toString()
    text = str(value)
    if text.startswith("file:"):
        return QUrl(text).toLocalFile()
    return text


class Bridge(QObject):
    _eventsPosted = Signal(object)

    notification = Signal(str, str)  # level, text
    runningChanged = Signal()
    statsChanged = Signal()
    settingsChanged = Signal()
    showWindowRequested = Signal()
    languageRequested = Signal(str)  # Einstellung geändert: "auto" oder Kürzel
    languageChanged = Signal()  # Übersetzungen getauscht, Texte neu holen

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.engine: Engine | None = None
        self._downloads = PackageTreeModel("queue", self)
        self._collector = PackageTreeModel("collector", self)
        self._accounts = AccountsModel(self)
        self._running = False
        self._stats: dict[str, Any] = {"speed": 0, "active": 0, "queued": 0}
        self._settings: dict[str, Any] = {}
        self._eventsPosted.connect(self._apply, Qt.QueuedConnection)
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._downloads.refresh_waiting)
        self._timer.start()

    def attach(self, engine: Engine) -> None:
        self.engine = engine
        self._settings = engine.settings.to_dict()
        self.settingsChanged.emit()

    # Wird im Engine-Thread aufgerufen.
    def post_events(self, ops: list[tuple]) -> None:
        self._eventsPosted.emit(ops)

    @Slot(object)
    def _apply(self, ops: list[tuple]) -> None:
        for op in ops:
            kind = op[0]
            try:
                if kind == "reset":
                    self._downloads.reset(op[1])
                    self._collector.reset(op[1])
                elif kind == "package_added":
                    (self._downloads if op[1].get("stage") == "queue" else self._collector).add_package(op[1])
                elif kind == "package_removed":
                    self._downloads.remove_package(op[1]) or self._collector.remove_package(op[1])
                elif kind == "package":
                    self._downloads.update_package(op[1]) or self._collector.update_package(op[1])
                elif kind == "link":
                    self._downloads.update_link(op[1], op[2]) or self._collector.update_link(op[1], op[2])
                elif kind == "link_removed":
                    self._downloads.remove_link(op[1], op[2]) or self._collector.remove_link(op[1], op[2])
                elif kind == "running":
                    if self._running != op[1]:
                        self._running = op[1]
                        self.runningChanged.emit()
                elif kind == "stats":
                    self._stats = op[1]
                    self.statsChanged.emit()
                elif kind == "accounts":
                    self._accounts.set_accounts(op[1])
                elif kind == "notify":
                    self.notification.emit(op[1], op[2])
                elif kind == "settings":
                    old = self._settings.get("language")
                    self._settings = op[1]
                    self.settingsChanged.emit()
                    if op[1].get("language") != old:
                        self.languageRequested.emit(op[1].get("language") or AUTO)
                elif kind == "login":
                    self.loginAccount(op[1])
            except Exception:  # pragma: no cover
                log.exception("Cannot apply event %s", kind)

    def retranslate(self) -> None:
        """Nach dem Tausch der Übersetzer: Modelle und Eigenschaften neu anzeigen."""
        self._downloads.retranslate()
        self._collector.retranslate()
        self._accounts.retranslate()
        self.languageChanged.emit()
        self.statsChanged.emit()

    # -- Eigenschaften -------------------------------------------------------
    @Property(QObject, constant=True)
    def downloads(self) -> PackageTreeModel:
        return self._downloads

    @Property(QObject, constant=True)
    def collector(self) -> PackageTreeModel:
        return self._collector

    @Property(QObject, constant=True)
    def accounts(self) -> AccountsModel:
        return self._accounts

    @Property(str, constant=True)
    def version(self) -> str:
        return __version__

    @Property(QUrl, constant=True)
    def logoUrl(self) -> QUrl:
        return QUrl.fromLocalFile(str(Path(__file__).resolve().parent / "icons" / "hydradl-small.svg"))

    @Property(bool, notify=runningChanged)
    def running(self) -> bool:
        return self._running

    @Property(str, notify=statsChanged)
    def speedText(self) -> str:
        return fmt.speed(self._stats.get("speed")) or "0 B/s"

    @Property(int, notify=statsChanged)
    def activeCount(self) -> int:
        return int(self._stats.get("active", 0))

    @Property(int, notify=statsChanged)
    def queuedCount(self) -> int:
        return int(self._stats.get("queued", 0))

    @Property("QVariantMap", notify=settingsChanged)
    def settings(self) -> dict[str, Any]:
        return dict(self._settings)

    @Property(bool, constant=True)
    def keyringAvailable(self) -> bool:
        return bool(self.engine and self.engine.accounts.keyring_available)

    @Property(bool, notify=settingsChanged)
    def trayAvailable(self) -> bool:
        """Gibt es einen Systemabschnitt (Tray)? Reines GNOME hat keinen, Ubuntu-GNOME schon (AppIndicator)."""
        from PySide6.QtWidgets import QSystemTrayIcon

        return QSystemTrayIcon.isSystemTrayAvailable()

    @Property("QVariantList", notify=languageChanged)
    def accountTypes(self) -> list[dict[str, Any]]:
        out = []
        for p in hosters.account_plugins():
            title = p.display_name()
            if p.multi_hoster:
                title = _("{service} (multi-hoster)").format(service=title)
            out.append({"name": p.name, "login": bool(p.login_url), "multi": p.multi_hoster,
                        "hint": _(p.account_hint) if p.account_hint else "", "title": title,
                        "fields": [{"key": f.key, "label": _(f.label), "secret": f.secret}
                                   for f in p.account_fields]})
        return out

    @Property("QVariantList", notify=languageChanged)
    def languages(self) -> list[dict[str, str]]:
        """Auswahl für die Einstellungen: zuerst Automatisch, dann die Sprachen in ihrer eigenen Schreibweise."""
        return [{"code": AUTO, "name": _("Automatic (system language)")},
                *({"code": code, "name": name} for code, name in LANGUAGES.items())]

    @Property("QVariantList", notify=languageChanged)
    def hosterNames(self) -> list[str]:
        """Namen der Hoster und Multi-Hoster mit Konto (für Erklärtexte)."""
        return [p.display_name() for p in hosters.account_plugins()]

    @Property(bool, constant=True)
    def browserLoginAvailable(self) -> bool:
        from .login import webengine_available

        return webengine_available()

    # -- Hinzufügen ------------------------------------------------------------
    @Slot("QVariantList")
    def importFiles(self, urls: list) -> None:
        paths = [_to_path(u) for u in urls]
        paths = [p for p in paths if p and Path(p).is_file()]
        if paths and self.engine:
            self.engine.import_files(paths)

    @Slot(str, str)
    def addLinks(self, text: str, package_name: str) -> None:
        if self.engine:
            self.engine.add_links(text, package_name)

    @Slot(result=str)
    def clipboardText(self) -> str:
        return QGuiApplication.clipboard().text()

    # -- Linksammler -------------------------------------------------------------
    @Slot("QStringList", bool)
    def confirmItems(self, item_ids: list[str], start: bool) -> None:
        if self.engine:
            self.engine.confirm_packages(self._collector.packageIdsFor(item_ids), start)

    @Slot(bool)
    def confirmAll(self, start: bool) -> None:
        if self.engine:
            self.engine.confirm_packages(self._collector.packageIds(), start)

    @Slot()
    def removeOffline(self) -> None:
        if self.engine:
            self.engine.remove_offline()

    # -- Gemeinsam ---------------------------------------------------------------
    def _model(self, stage: str) -> PackageTreeModel:
        return self._downloads if stage == "queue" else self._collector

    @Slot(str, "QStringList", bool)
    def removeItems(self, stage: str, item_ids: list[str], delete_files: bool) -> None:
        if not self.engine or not item_ids:
            return
        model = self._model(stage)
        packages = set(model.packageIds()) & set(item_ids)
        links = [l for l in model.linkIdsFor([i for i in item_ids if i not in packages])]
        if packages:
            self.engine.remove_packages(sorted(packages), delete_files)
        if links:
            self.engine.remove_links(links, delete_files)

    @Slot(str, "QStringList")
    def retryItems(self, stage: str, item_ids: list[str]) -> None:
        if self.engine:
            self.engine.retry_links(self._model(stage).linkIdsFor(item_ids))

    @Slot(str, "QStringList", result=bool)
    def hasFinished(self, stage: str, item_ids: list[str]) -> bool:
        """Ob unter den gewählten Einträgen fertige Dateien sind (für die Lösch-Nachfrage)."""
        if stage != "queue":
            return False
        wanted = set(self._downloads.linkIdsFor(item_ids))
        for pid in self._downloads.packageIds():
            node = self._downloads._packages[self._downloads._row_of[pid]]
            if any(l["id"] in wanted and l.get("state") in ("finished", "skipped") for l in node.links):
                return True
        return False

    # -- Downloads -----------------------------------------------------------------
    @Slot()
    def startDownloads(self) -> None:
        if self.engine:
            self.engine.start_downloads()

    @Slot()
    def stopDownloads(self) -> None:
        if self.engine:
            self.engine.stop_downloads()

    @Slot("QStringList")
    def pauseItems(self, item_ids: list[str]) -> None:
        if self.engine:
            self.engine.pause_links(self._downloads.linkIdsFor(item_ids))

    @Slot("QStringList")
    def resumeItems(self, item_ids: list[str]) -> None:
        if self.engine:
            self.engine.resume_links(self._downloads.linkIdsFor(item_ids))

    @Slot(str)
    def extractPackage(self, package_id: str) -> None:
        if self.engine:
            self.engine.extract_package(package_id)

    @Slot(str, result="QVariantMap")
    def packageInfo(self, package_id: str) -> dict[str, Any]:
        info = self._downloads.packageInfo(package_id) or self._collector.packageInfo(package_id)
        if info and self.engine:
            info["effectiveFolder"] = self.engine.package_folder(package_id)
        return info

    @Slot(str, "QVariantMap")
    def updatePackage(self, package_id: str, values: dict[str, Any]) -> None:
        if not self.engine:
            return
        changes: dict[str, Any] = {}
        if "name" in values:
            changes["name"] = values["name"]
        if "passwordsText" in values:
            changes["passwords"] = [p.strip() for p in str(values["passwordsText"]).splitlines() if p.strip()]
        if "comment" in values:
            changes["comment"] = values["comment"]
        if values.get("folder"):
            changes["folder"] = _to_path(values["folder"])
        self.engine.update_package(package_id, **changes)

    @Slot(str)
    def openFolder(self, package_id: str) -> None:
        folder = self.engine.package_folder(package_id) if self.engine else ""
        if folder:
            Path(folder).mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    @Slot()
    def openDownloadDir(self) -> None:
        folder = Path(self._settings.get("download_dir", "")).expanduser()
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    # -- Einstellungen ---------------------------------------------------------
    @Slot("QVariantMap")
    def saveSettings(self, values: dict[str, Any]) -> None:
        if not self.engine:
            return
        values = dict(values)
        for key in ("download_dir", "dlc_watch_dir"):
            if key in values:
                values[key] = _to_path(values[key])
        if "passwordsText" in values:
            values["passwords"] = [p.strip() for p in str(values.pop("passwordsText")).splitlines() if p.strip()]
        future = self.engine.update_settings(values)
        future.add_done_callback(lambda f: self._eventsPosted.emit([("settings", f.result())])
                                 if not f.exception() else None)

    # -- Oberflächenzustand (Spaltenbreiten) ------------------------------------
    def _ui_state(self) -> dict[str, Any]:
        if not hasattr(self, "_ui_cache"):
            try:
                data = json.loads((paths.config_dir() / "ui.json").read_text(encoding="utf-8"))
                self._ui_cache = data if isinstance(data, dict) else {}
            except (OSError, ValueError):
                self._ui_cache = {}
        return self._ui_cache

    @Slot(str, result="QVariantList")
    def columnWidths(self, key: str) -> list[int]:
        widths = self._ui_state().get("columns", {}).get(key, [])
        return [int(w) for w in widths if isinstance(w, (int, float))]

    @Slot(str, "QVariantList")
    def saveColumnWidths(self, key: str, widths: list) -> None:
        state = self._ui_state()
        state.setdefault("columns", {})[key] = [max(-1, int(w)) for w in widths]
        try:
            atomic_write_text(paths.config_dir() / "ui.json", json.dumps(state, indent=1))
        except OSError as exc:
            log.warning("Column widths not saved: %s", exc)

    @Slot(str, result=str)
    def urlToPath(self, url: str) -> str:
        return _to_path(url)

    @Slot(str, result=QUrl)
    def pathToUrl(self, path: str) -> QUrl:
        return QUrl.fromLocalFile(str(Path(path).expanduser()))

    # -- Konten ------------------------------------------------------------------
    @Slot(str, "QVariantMap")
    def addAccount(self, hoster: str, values: dict[str, Any]) -> None:
        plugin = hosters.plugin_by_name(hoster)
        if not plugin or not self.engine:
            return
        fields, secrets = {}, {}
        for f in plugin.account_fields:
            value = str(values.get(f.key, "")).strip()
            (secrets if f.secret else fields)[f.key] = value
        future = self.engine.add_account(hoster, fields, secrets)
        if plugin.login_url:
            # nach dem Anlegen gleich das Login-Fenster öffnen
            future.add_done_callback(
                lambda f: self._eventsPosted.emit([("login", f.result())]) if not f.exception() else None)

    @Slot(str)
    def loginAccount(self, account_id: str) -> None:
        if not self.engine:
            return
        account = self.engine.accounts.get(account_id)
        plugin = hosters.plugin_by_name(account.hoster) if account else None
        if not account or not plugin or not plugin.login_url:
            return
        from .login import BrowserLogin, webengine_available

        if not webengine_available():
            self.notification.emit("error", _("Login window not available: {command}").format(
                command="sudo apt install python3-pyside6.qtwebenginecore python3-pyside6.qtwebenginewidgets"))
            return
        title = _("Sign In to {service} – HydraDL").format(service=plugin.display_name())
        login = BrowserLogin(account_id, title, plugin.login_url, plugin.login_domain, plugin.login_cookie, self)
        login.finished.connect(self._login_finished)
        login.show()

    @Slot(str, bool, str, str, str)
    def _login_finished(self, account_id: str, ok: bool, cookies: str, user_agent: str, message: str) -> None:
        if not ok:
            self.notification.emit("info", message)
            return
        if self.engine:
            self.engine.update_account(account_id, fields={"user_agent": user_agent}, secrets={"cookies": cookies})
        self.notification.emit("success", _("Signed in – checking the account…"))

    @Slot(str)
    def removeAccount(self, account_id: str) -> None:
        if self.engine:
            self.engine.remove_account(account_id)

    @Slot(str, bool)
    def setAccountEnabled(self, account_id: str, enabled: bool) -> None:
        if self.engine:
            self.engine.update_account(account_id, enabled=enabled)

    @Slot()
    def checkAccounts(self) -> None:
        if self.engine:
            self.engine.check_accounts()
