"""Download-Engine.

Läuft in einem eigenen Thread mit eigener asyncio-Schleife und besitzt den
gesamten Zustand (Pakete, Links). Die Oberfläche ruft nur die öffentlichen,
thread-sicheren Methoden auf und erhält Änderungen gebündelt (alle 250 ms)
über den Callback ``on_events`` als Liste von Tupeln:

    ("reset", [paket_dict_mit_links, ...])
    ("package_added", paket_dict_mit_links)
    ("package_removed", paket_id)
    ("package", paket_dict_ohne_links)          # Aktualisierung
    ("link_removed", paket_id, link_id)
    ("link", paket_id, link_dict)                # Aktualisierung
    ("running", bool)
    ("stats", {"speed": float, "active": int, "queued": int, "running": bool})
    ("accounts", [account_public_dict, ...])
    ("notify", level, text)                      # level: info|success|warning|error

Der Callback wird im Engine-Thread aufgerufen.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import os
import shutil
import threading
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

import httpx

from .. import hosters
from ..i18n import _
from ..hosters.base import (AccountError, AccountRequiredError, AccountUnavailableError, FileOfflineError,
                            HostUnavailableError, HosterError, HosterPlugin, MultiHosterPlugin, PreparingError,
                            TemporaryError, domain_candidates)
from . import extract as extractor
from .accounts import Account, AccountStore
from .containers import ContainerError, ContainerPackage, read_container
from .http import RateLimiter, download_file, make_client, sanitize_filename, unique_path, PART_SUFFIX
from .linkparse import extract_urls, guess_package_name, strip_archive_suffix
from .model import DONE_STATES, ExtractState, Link, LinkState, Package, Stage
from .settings import Settings, save_settings
from .storage import load_packages, save_packages
from .watch import FolderWatch

log = logging.getLogger(__name__)

EventSink = Callable[[list[tuple]], None]

FLUSH_INTERVAL = 0.25
SAVE_INTERVAL = 10.0
SPEED_WINDOW = 0.5
MAX_BACKOFF = 1800.0
HOSTS_INTERVAL = 300.0  # so oft wird geprüft, ob Hosterlisten der Multi-Hoster veraltet sind
LINK_BLOCK = 3600.0  # so lange wird ein Multi-Hoster für einen Link übergangen, der dort scheiterte
WATCH_INTERVAL = 2.0  # Abfrage des beobachteten Ordners auf neue DLC-Dateien


@dataclass
class _Route:
    """Weg, auf dem ein Link geladen wird."""
    plugin: HosterPlugin  # löst den Link auf (Hoster-Plugin oder Multi-Hoster)
    account: Account | None
    url: str  # an ``plugin.resolve`` übergebener Link
    key: str  # Zähler für ``max_parallel``
    via: str = ""  # Anzeigename des Multi-Hosters
    target: str = ""  # gesperrter Hoster beim Multi-Hoster (Plugin-Name oder Domain)


class Engine:
    def __init__(self, settings: Settings, accounts: AccountStore, queue_path: Path, on_events: EventSink,
                 *, client_factory: Callable[[], httpx.AsyncClient] = make_client,
                 settings_path: Path | None = None) -> None:
        self.settings = settings
        self.accounts = accounts
        self.queue_path = queue_path
        self.settings_path = settings_path
        self._on_events = on_events
        self._client_factory = client_factory

        self.loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self.packages: list[Package] = []
        self._links: dict[str, tuple[Package, Link]] = {}
        self.running = False
        self._tasks: dict[str, asyncio.Task] = {}
        self._task_keys: dict[str, str] = {}  # Link-ID -> Zähler für max_parallel
        self._host_blocks: dict[tuple[str, str], float] = {}  # (Multi-Hoster, Hoster) -> bis
        self._link_blocks: dict[tuple[str, str], float] = {}  # (Link-ID, Multi-Hoster) -> bis
        self._cancel_reason: dict[str, str] = {}
        self._speed: dict[str, tuple[float, int]] = {}
        self._attempt_start: dict[str, int] = {}
        self._ops: list[tuple] = []
        self._dirty_links: dict[str, Package] = {}
        self._dirty_pkgs: set[str] = set()
        self._save_needed = False
        self._shutting_down = False
        self._extract_pending: set[str] = set()
        self._last_stats: dict | None = None

    # ======================================================================
    # Thread-Steuerung (aus dem GUI-Thread)
    # ======================================================================
    def start(self) -> None:
        ready = threading.Event()
        errors: list[BaseException] = []

        def run() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self.loop = loop
            try:
                loop.run_until_complete(self._main(ready))
            except BaseException as exc:  # pragma: no cover
                log.exception("Engine crashed")
                errors.append(exc)
                ready.set()
            finally:
                loop.close()

        self._thread = threading.Thread(target=run, name="hydradl-engine", daemon=True)
        self._thread.start()
        ready.wait()
        if errors:
            raise RuntimeError("Engine could not start") from errors[0]

    def shutdown(self, timeout: float = 15.0) -> None:
        if not self.loop or not self._thread or not self._thread.is_alive():
            return
        try:
            self.loop.call_soon_threadsafe(self._stop_event.set)
        except RuntimeError:  # Schleife schon beendet
            return
        self._thread.join(timeout)

    def _call(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> concurrent.futures.Future:
        """Führt fn im Engine-Thread aus (auch Coroutine-Funktionen)."""
        async def runner() -> Any:
            try:
                result = fn(*args, **kwargs)
                if asyncio.iscoroutine(result):
                    result = await result
                return result
            except (ContainerError, HosterError, extractor.ExtractError, ValueError, OSError) as exc:
                self._notify("error", str(exc))
                raise
            except Exception as exc:
                log.exception("Error in %s", getattr(fn, "__name__", fn))
                self._notify("error", _("Internal error: {error}").format(error=exc))
                raise
        assert self.loop is not None
        return asyncio.run_coroutine_threadsafe(runner(), self.loop)

    # ======================================================================
    # Öffentliche Befehle (thread-sicher, geben concurrent Futures zurück)
    # ======================================================================
    def import_files(self, paths: Iterable[str | Path]):
        return self._call(self._import_files, [Path(p) for p in paths])

    def add_links(self, text: str, package_name: str = ""):
        return self._call(self._add_links, text, package_name)

    def confirm_packages(self, package_ids: Iterable[str], start: bool = False):
        return self._call(self._confirm, list(package_ids), start)

    def remove_packages(self, package_ids: Iterable[str], delete_files: bool = False):
        return self._call(self._remove_packages, list(package_ids), delete_files)

    def remove_links(self, link_ids: Iterable[str], delete_files: bool = False):
        return self._call(self._remove_links, list(link_ids), delete_files)

    def remove_offline(self):
        return self._call(self._remove_offline)

    def start_downloads(self):
        return self._call(self._set_running, True)

    def stop_downloads(self):
        return self._call(self._set_running, False)

    def pause_links(self, link_ids: Iterable[str]):
        return self._call(self._pause_links, list(link_ids))

    def resume_links(self, link_ids: Iterable[str]):
        return self._call(self._resume_links, list(link_ids))

    def retry_links(self, link_ids: Iterable[str]):
        return self._call(self._retry_links, list(link_ids))

    def update_package(self, package_id: str, **changes: Any):
        return self._call(self._update_package, package_id, changes)

    def extract_package(self, package_id: str):
        return self._call(self._manual_extract, package_id)

    def update_settings(self, changes: dict[str, Any]):
        return self._call(self._update_settings, changes)

    def add_account(self, hoster: str, fields: dict[str, str], secrets: dict[str, str]):
        return self._call(self._add_account, hoster, fields, secrets)

    def update_account(self, account_id: str, **changes: Any):
        return self._call(self._update_account, account_id, changes)

    def remove_account(self, account_id: str):
        return self._call(self._remove_account, account_id)

    def check_accounts(self, account_ids: Iterable[str] | None = None):
        return self._call(self._check_accounts, list(account_ids) if account_ids is not None else None)

    def package_folder(self, package_id: str) -> str:
        """Nur lesend; darf aus jedem Thread gerufen werden."""
        pkg = self._pkg(package_id)
        return str(self._folder(pkg)) if pkg else ""

    # ======================================================================
    # Hauptschleife
    # ======================================================================
    async def _main(self, ready: threading.Event) -> None:
        self._stop_event = asyncio.Event()
        self._wake = asyncio.Event()
        self._check_wake = asyncio.Event()
        self._extract_queue: asyncio.Queue[str] = asyncio.Queue()
        self.client = self._client_factory()
        self.limiter = RateLimiter(self.settings.speed_limit_kib * 1024)

        packages, meta = load_packages(self.queue_path)
        for pkg in packages:
            self._register(pkg)
        self._ops.append(("reset", [p.to_dict() for p in self.packages]))
        self._ops.append(("accounts", [a.public_dict() for a in self.accounts.all()]))
        if meta.get("running") and self.settings.resume_on_start:
            self.running = True
        self._ops.append(("running", self.running))
        self._flush()
        ready.set()

        background = [asyncio.create_task(coro) for coro in (
            self._flush_loop(), self._scheduler_loop(), self._checker_loop(),
            self._extract_loop(), self._save_loop(), self._hosts_loop(), self._watch_loop())]
        self._check_wake.set()
        for pkg in self.packages:
            if pkg.stage == Stage.QUEUE and pkg.extract_state in (ExtractState.PENDING, ExtractState.RUNNING):
                self._queue_extract(pkg)
        if any(a.enabled for a in self.accounts.all()):
            background.append(asyncio.create_task(self._check_accounts(None, quiet=True)))

        await self._stop_event.wait()

        # --- Herunterfahren ---
        self._shutting_down = True
        was_running = self.running
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for task in background:
            task.cancel()
        await asyncio.gather(*background, return_exceptions=True)
        self.running = was_running
        self._save()
        try:
            self.accounts.save()  # vom Server erneuerte Sitzungs-Cookies sichern
        except OSError as exc:
            log.error("Accounts not saved: %s", exc)
        for plugin in hosters.plugins():
            try:
                await plugin.aclose()
            except Exception:  # pragma: no cover
                log.exception("Plugin %s not closed cleanly", plugin.name)
        await self.client.aclose()

    async def _flush_loop(self) -> None:
        while True:
            await asyncio.sleep(FLUSH_INTERVAL)
            self._flush()

    async def _save_loop(self) -> None:
        while True:
            await asyncio.sleep(SAVE_INTERVAL)
            if self._save_needed or self._tasks:
                self._save()

    def _save(self) -> None:
        try:
            save_packages(self.queue_path, self.packages, {"running": self.running})
            self._save_needed = False
        except OSError as exc:
            log.error("Could not save package list: %s", exc)

    # ======================================================================
    # Ereignisse an die Oberfläche
    # ======================================================================
    def _flush(self) -> None:
        ops, self._ops = self._ops, []
        for link_id, pkg in self._dirty_links.items():
            entry = self._links.get(link_id)
            if entry:
                ops.append(("link", pkg.id, entry[1].to_dict()))
        for pkg_id in self._dirty_pkgs:
            pkg = self._pkg(pkg_id)
            if pkg:
                ops.append(("package", pkg.to_dict(with_links=False)))
        self._dirty_links.clear()
        self._dirty_pkgs.clear()
        stats = self._stats()
        if stats != self._last_stats:
            ops.append(("stats", stats))
            self._last_stats = stats
        if ops:
            try:
                self._on_events(ops)
            except Exception:  # pragma: no cover
                log.exception("Event callback failed")

    def _stats(self) -> dict[str, Any]:
        speed = 0.0
        queued = 0
        for pkg in self.packages:
            if pkg.stage != Stage.QUEUE:
                continue
            for link in pkg.links:
                speed += link.speed
                queued += link.state in (LinkState.QUEUED, LinkState.WAITING)
        return {"speed": round(speed), "active": len(self._tasks), "queued": queued, "running": self.running}

    def _touch(self, pkg: Package, link: Link | None = None) -> None:
        if link is not None:
            self._dirty_links[link.id] = pkg
        self._dirty_pkgs.add(pkg.id)
        self._save_needed = True

    def _notify(self, level: str, text: str) -> None:
        self._ops.append(("notify", level, text))

    # ======================================================================
    # Verwaltung der Pakete
    # ======================================================================
    def _register(self, pkg: Package, index: int | None = None) -> None:
        if index is None:
            self.packages.append(pkg)
        else:
            self.packages.insert(index, pkg)
        for link in pkg.links:
            self._links[link.id] = (pkg, link)

    def _unregister(self, pkg: Package) -> None:
        self.packages.remove(pkg)
        for link in pkg.links:
            self._links.pop(link.id, None)
            self._dirty_links.pop(link.id, None)
        self._dirty_pkgs.discard(pkg.id)

    def _pkg(self, package_id: str) -> Package | None:
        return next((p for p in self.packages if p.id == package_id), None)

    def _folder(self, pkg: Package) -> Path:
        if pkg.folder:
            return Path(pkg.folder)
        base = Path(self.settings.download_dir).expanduser()
        return base / sanitize_filename(pkg.name, "Paket") if self.settings.package_subfolder else base

    def _known_urls(self) -> set[str]:
        out = set()
        for pkg, link in self._links.values():
            plugin = hosters.plugin_for(link.url)
            out.add(plugin.normalize_url(link.url) if plugin else link.url)
        return out

    def _make_package(self, name: str, links: list[Link], *, passwords: list[str] | None = None,
                      comment: str = "", source: str = "", auto_name: bool = False) -> Package:
        for link in links:
            plugin = hosters.plugin_for(link.url)
            link.hoster = plugin.name if plugin else ""
            if plugin is not None and plugin.generic:
                # direkte Links: Domain anzeigen (z. B. auch für Hoster, die ein Multi-Hoster lädt)
                link.hoster = next(iter(domain_candidates(link.url)), plugin.name)
            if link.name:
                link.name = sanitize_filename(link.name)
        return Package(name=name or _("New package"), links=links, passwords=list(passwords or []),
                       comment=comment, source=source, auto_name=auto_name)

    def _add_package(self, pkg: Package) -> Package | None:
        """Fügt ein Paket hinzu und lässt bereits bekannte Links weg."""
        known = self._known_urls()
        fresh = []
        for link in pkg.links:
            plugin = hosters.plugin_for(link.url)
            key = plugin.normalize_url(link.url) if plugin else link.url
            if key in known:
                continue
            known.add(key)
            fresh.append(link)
        skipped = len(pkg.links) - len(fresh)
        if skipped:
            self._notify("info", _("Skipped {count} links from “{package}” that are already in the list").format(count=skipped, package=pkg.name))
        if not fresh:
            return None
        pkg.links = fresh
        self._register(pkg)
        self._ops.append(("package_added", pkg.to_dict()))
        self._save_needed = True
        return pkg

    async def _import_files(self, paths: list[Path]) -> int:
        added = 0
        for path in paths:
            try:
                containers = await read_container(path, self.client, self.settings.dlc_service_url)
            except ContainerError as exc:
                self._notify("error", str(exc))
                continue
            except httpx.HTTPError as exc:
                self._notify("error", _("{name}: network error while decrypting ({error})").format(name=path.name, error=type(exc).__name__))
                continue
            new_pkgs = [self._from_container(c, path.name) for c in containers]
            new_pkgs = [p for p in (self._add_package(p) for p in new_pkgs) if p]
            if not new_pkgs:
                continue
            links = sum(len(p.links) for p in new_pkgs)
            added += links
            self._notify("success", _("{name}: imported {packages} packages with {links} links").format(name=path.name, packages=len(new_pkgs), links=links))
            if self.settings.autostart_after_import:
                self._confirm([p.id for p in new_pkgs], start=True)
        self._check_wake.set()
        return added

    def _from_container(self, c: ContainerPackage, source: str) -> Package:
        links = [Link(url=cl.url, name=cl.name, size=cl.size) for cl in c.links]
        return self._make_package(c.name, links, passwords=c.passwords, comment=c.comment, source=source,
                                  auto_name=not c.name)

    def _add_links(self, text: str, package_name: str = "") -> int:
        urls = extract_urls(text)
        if not urls:
            self._notify("warning", _("No links found in the text"))
            return 0
        pkg = self._make_package(package_name.strip(), [Link(url=u) for u in urls],
                                 auto_name=not package_name.strip())
        added = self._add_package(pkg)
        self._check_wake.set()
        return len(added.links) if added else 0

    def _confirm(self, package_ids: list[str], start: bool) -> None:
        moved = 0
        for pid in package_ids:
            pkg = self._pkg(pid)
            if not pkg or pkg.stage != Stage.COLLECTOR:
                continue
            pkg.stage = Stage.QUEUE
            pkg.folder = str(self._folder(pkg))
            pkg.auto_name = False
            for link in pkg.links:
                if link.state == LinkState.OFFLINE:
                    link.state = LinkState.FAILED
                    link.message = link.message or _("File offline")
                else:
                    link.state = LinkState.QUEUED
                    link.message = ""
            # in der Oberfläche wechselt das Paket die Liste
            self.packages.remove(pkg)
            self.packages.append(pkg)
            self._ops.append(("package_removed", pkg.id))
            self._ops.append(("package_added", pkg.to_dict()))
            moved += 1
        self._save_needed = True
        if start and moved:
            self._set_running(True)
        self._wake.set()

    def _cancel_task(self, link_id: str, reason: str) -> asyncio.Task | None:
        task = self._tasks.get(link_id)
        if task:
            self._cancel_reason[link_id] = reason
            task.cancel()
        return task

    async def _remove_packages(self, package_ids: list[str], delete_files: bool) -> None:
        for pid in package_ids:
            pkg = self._pkg(pid)
            if not pkg:
                continue
            tasks = [t for t in (self._cancel_task(l.id, "remove") for l in pkg.links) if t]
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            self._delete_link_files(pkg, pkg.links, delete_files)
            self._unregister(pkg)
            self._ops.append(("package_removed", pkg.id))
        self._save_needed = True
        self._wake.set()

    async def _remove_links(self, link_ids: list[str], delete_files: bool) -> None:
        by_pkg: dict[str, list[Link]] = {}
        for lid in link_ids:
            entry = self._links.get(lid)
            if entry:
                by_pkg.setdefault(entry[0].id, []).append(entry[1])
        for pid, links in by_pkg.items():
            pkg = self._pkg(pid)
            if not pkg:
                continue
            tasks = [t for t in (self._cancel_task(l.id, "remove") for l in links) if t]
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            self._delete_link_files(pkg, links, delete_files)
            for link in links:
                pkg.links.remove(link)
                self._links.pop(link.id, None)
                self._dirty_links.pop(link.id, None)
                self._ops.append(("link_removed", pkg.id, link.id))
            if not pkg.links:
                self._unregister(pkg)
                self._ops.append(("package_removed", pkg.id))
            else:
                self._touch(pkg)
        self._save_needed = True
        self._wake.set()

    async def _remove_offline(self) -> None:
        ids = [l.id for p in self.packages if p.stage == Stage.COLLECTOR
               for l in p.links if l.state == LinkState.OFFLINE]
        if ids:
            await self._remove_links(ids, False)
            self._notify("info", _("Removed {count} offline links").format(count=len(ids)))

    def _delete_link_files(self, pkg: Package, links: list[Link], delete_finished: bool) -> None:
        """Teildateien immer löschen, fertige Dateien nur auf Wunsch."""
        if pkg.stage != Stage.QUEUE:
            return
        folder = self._folder(pkg)
        for link in links:
            if not link.name:
                continue
            candidates = [folder / (link.name + PART_SUFFIX)]
            if delete_finished and link.state in DONE_STATES:
                candidates.append(folder / link.name)
            for path in candidates:
                try:
                    path.unlink(missing_ok=True)
                except OSError as exc:
                    log.warning("Could not delete %s: %s", path, exc)

    def _set_running(self, running: bool) -> None:
        if running == self.running:
            if running:
                self._wake.set()
            return
        self.running = running
        if not running:
            for link_id in list(self._tasks):
                self._cancel_task(link_id, "stop")
        self._ops.append(("running", running))
        self._save_needed = True
        self._wake.set()

    def _pause_links(self, link_ids: list[str]) -> None:
        for lid in link_ids:
            entry = self._links.get(lid)
            if not entry:
                continue
            pkg, link = entry
            if pkg.stage != Stage.QUEUE or link.state in DONE_STATES or link.state == LinkState.FAILED:
                continue
            if not self._cancel_task(lid, "pause"):
                link.state = LinkState.PAUSED
                link.message = ""
                self._touch(pkg, link)
        self._wake.set()

    def _resume_links(self, link_ids: list[str]) -> None:
        for lid in link_ids:
            entry = self._links.get(lid)
            if entry and entry[1].state == LinkState.PAUSED:
                entry[1].state = LinkState.QUEUED
                self._touch(*entry)
        self._set_running(True)

    def _retry_links(self, link_ids: list[str]) -> None:
        recheck = False
        for lid in link_ids:
            entry = self._links.get(lid)
            if not entry:
                continue
            pkg, link = entry
            if pkg.stage == Stage.COLLECTOR:
                link.state = LinkState.UNCHECKED
                recheck = True
            elif link.state in (LinkState.FAILED, LinkState.WAITING, LinkState.PAUSED):
                link.state = LinkState.QUEUED
            elif link.state in DONE_STATES:
                continue
            link.attempts = 0
            link.retry_at = 0
            link.message = ""
            self._touch(pkg, link)
        if recheck:
            self._check_wake.set()
        self._wake.set()

    def _update_package(self, package_id: str, changes: dict[str, Any]) -> None:
        pkg = self._pkg(package_id)
        if not pkg:
            return
        if "name" in changes and str(changes["name"]).strip():
            pkg.name = str(changes["name"]).strip()
            pkg.auto_name = False
        if "passwords" in changes:
            pkg.passwords = [p for p in dict.fromkeys(str(x) for x in changes["passwords"]) if p]
            if pkg.extract_state == ExtractState.PASSWORD:
                self._queue_extract(pkg)
        if "comment" in changes:
            pkg.comment = str(changes["comment"])
        if "folder" in changes and str(changes["folder"]).strip():
            if any(l.id in self._tasks for l in pkg.links):
                raise ValueError(_("The destination folder cannot be changed while the package is downloading"))
            pkg.folder = str(Path(str(changes["folder"])).expanduser())
        self._touch(pkg)

    def _update_settings(self, changes: dict[str, Any]) -> dict[str, Any]:
        merged = self.settings.to_dict() | changes
        self.settings = Settings.from_dict(merged)
        if self.settings_path is not None:
            save_settings(self.settings, self.settings_path)
        self.limiter.set_rate(self.settings.speed_limit_kib * 1024)
        self._wake.set()
        return self.settings.to_dict()

    # ======================================================================
    # Konten
    # ======================================================================
    def _emit_accounts(self) -> None:
        self._ops.append(("accounts", [a.public_dict() for a in self.accounts.all()]))

    async def _add_account(self, hoster: str, fields: dict[str, str], secrets: dict[str, str]) -> str:
        if not hosters.plugin_by_name(hoster):
            raise ValueError(_("Unknown hoster: {hoster}").format(hoster=hoster))
        acc = self.accounts.add(hoster, fields, secrets)
        self._emit_accounts()
        await self._check_accounts([acc.id])
        return acc.id

    async def _update_account(self, account_id: str, changes: dict[str, Any]) -> None:
        acc = self.accounts.update(account_id, enabled=changes.get("enabled"), fields=changes.get("fields"),
                                   secrets=changes.get("secrets"))
        self._emit_accounts()
        if acc and (changes.get("fields") or changes.get("secrets")):
            await self._check_accounts([account_id])
        self._wake.set()

    def _remove_account(self, account_id: str) -> None:
        self.accounts.remove(account_id)
        self._emit_accounts()

    async def _check_accounts(self, account_ids: list[str] | None, quiet: bool = False) -> None:
        accounts = [a for a in self.accounts.all() if account_ids is None or a.id in account_ids]
        for acc in accounts:
            if not acc.enabled:
                continue
            plugin = hosters.plugin_by_name(acc.hoster)
            if not plugin:
                continue
            try:
                info = await plugin.account_info(self.client, acc)
                acc.valid, acc.premium, acc.expires = info.valid, info.premium, info.expires
                acc.traffic_left, acc.message = info.traffic_left, info.message
                if info.valid:
                    acc.blocked_until = 0
                if info.valid and isinstance(plugin, MultiHosterPlugin):
                    await self._refresh_hosts(plugin, acc)
            except AccountError as exc:
                acc.valid, acc.message = False, str(exc)
            except (TemporaryError, httpx.HTTPError) as exc:
                acc.message = _("Check failed: {error}").format(error=exc)
            acc.checked_at = time.time()
            if not quiet or acc.valid is False:
                level = "success" if acc.valid and acc.premium else "warning"
                status = (_("Premium active") if acc.valid and acc.premium else acc.message or
                          (_("No premium") if acc.valid else _("Invalid")))
                text = _("Account {label} ({hoster}): {status}").format(
                    label=acc.label, hoster=acc.hoster, status=status)
                self._notify(level, text)
        try:
            self.accounts.save()
        except OSError as exc:
            log.error("Accounts not saved: %s", exc)
        self._emit_accounts()
        self._wake.set()

    async def _refresh_hosts(self, plugin: MultiHosterPlugin, acc: Account) -> None:
        try:
            hosts = await plugin.refresh_hosts(self.client, acc)
            log.info("%s: %d supported domains", plugin.name, len(hosts))
        except (HosterError, httpx.HTTPError) as exc:
            plugin.hosts_failed(acc)
            log.warning("Host list of %s not available: %s", plugin.name, exc)

    async def _watch_loop(self) -> None:
        """Neue .dlc-Dateien im beobachteten Ordner importieren (Einstellung dlc_watch).

        Beim Einschalten oder Ordnerwechsel gelten die vorhandenen Dateien als bekannt; importiert wird
        nur, was danach erscheint. Fehler meldet _import_files wie beim Import von Hand.
        """
        watch: FolderWatch | None = None
        while True:
            folder = Path(self.settings.dlc_watch_dir).expanduser() if self.settings.dlc_watch else None
            if folder is None:
                watch = None
            elif watch is None or watch.folder != folder:
                watch = await asyncio.to_thread(FolderWatch, folder)
                log.info("Watching %s for new DLC files", folder)
            else:
                found = await asyncio.to_thread(watch.poll)
                if found:
                    log.info("New DLC files in the watched folder: %d", len(found))
                    await self._import_files(found)
            await asyncio.sleep(WATCH_INTERVAL)

    async def _hosts_loop(self) -> None:
        """Hosterlisten der Multi-Hoster aktuell halten."""
        while True:
            await asyncio.sleep(HOSTS_INTERVAL)
            refreshed = False
            for plugin in hosters.multi_hosters():
                assert isinstance(plugin, MultiHosterPlugin)
                for acc in self.accounts.all():
                    if (acc.hoster == plugin.name and acc.enabled and acc.valid is not False
                            and plugin.hosts_stale(acc)):
                        await self._refresh_hosts(plugin, acc)
                        refreshed = True
            now = time.time()
            for blocks in (self._host_blocks, self._link_blocks):
                for key in [k for k, until in blocks.items() if until <= now]:
                    del blocks[key]
            if refreshed:
                self._wake.set()

    # ======================================================================
    # Linkprüfung (Linksammler)
    # ======================================================================
    async def _checker_loop(self) -> None:
        while True:
            await self._check_wake.wait()
            self._check_wake.clear()
            while await self._check_round():
                pass

    async def _check_round(self) -> bool:
        groups: dict[str, list[tuple[Package, Link]]] = {}
        for pkg in self.packages:
            if pkg.stage != Stage.COLLECTOR:
                continue
            for link in pkg.links:
                if link.state == LinkState.UNCHECKED:
                    plugin = hosters.plugin_for(link.url)
                    key = plugin.name if plugin else ""
                    if plugin is not None and plugin.generic:
                        # unbekannter Hoster, den ein Multi-Hoster lädt: dort prüfen
                        multi = self._multi_route(link, plugin)
                        if multi is not None:
                            key = multi.plugin.name
                    groups.setdefault(key, []).append((pkg, link))
        if not groups:
            return False
        await asyncio.gather(*(self._check_group(name, items) for name, items in groups.items()))
        self._finish_auto_names()
        return True

    async def _check_group(self, plugin_name: str, items: list[tuple[Package, Link]]) -> None:
        plugin = hosters.plugin_by_name(plugin_name) if plugin_name else None
        if plugin is None:
            for pkg, link in items:
                link.state, link.message = LinkState.UNKNOWN, _("No plugin for this link")
                self._touch(pkg, link)
            return
        account = self.accounts.for_hoster(plugin.name) if plugin.account_fields else None
        size = max(1, plugin.check_batch_size)
        for start in range(0, len(items), size):
            batch = items[start:start + size]
            for pkg, link in batch:
                link.state = LinkState.CHECKING
                self._touch(pkg, link)
            try:
                infos = await plugin.check_links(self.client, [l.url for _, l in batch], account)
            except (HosterError, httpx.HTTPError) as exc:
                infos = []
                msg = _("Check failed: {error}").format(error=exc)
                for pkg, link in batch:
                    link.state, link.message = LinkState.UNKNOWN, msg
                    self._touch(pkg, link)
                continue
            by_url = {i.url: i for i in infos}
            for pkg, link in batch:
                if link.state != LinkState.CHECKING:
                    continue  # inzwischen entfernt/verschoben
                info = by_url.get(link.url)
                if info is None:
                    link.state, link.message = LinkState.UNKNOWN, _("No response from the host")
                else:
                    link.state = LinkState(info.availability.value)
                    link.message = info.message
                    if info.name:
                        link.name = sanitize_filename(info.name)
                    if info.size:
                        link.size = info.size
                self._touch(pkg, link)

    def _finish_auto_names(self) -> None:
        """Automatisch benannte Pakete nach der Prüfung benennen und nach Dateinamen aufteilen."""
        for pkg in list(self.packages):
            if not pkg.auto_name or pkg.stage != Stage.COLLECTOR:
                continue
            if any(l.state in (LinkState.UNCHECKED, LinkState.CHECKING) for l in pkg.links):
                continue
            pkg.auto_name = False
            groups: dict[str, list[Link]] = {}
            for link in pkg.links:
                key = strip_archive_suffix(link.name) if link.name else ""
                groups.setdefault(key, []).append(link)
            named = {k: v for k, v in groups.items() if k}
            if len(named) <= 1:
                pkg.name = guess_package_name([l.name for l in pkg.links], pkg.name)
                self._touch(pkg)
                continue
            # Aufteilen: ein Paket je Dateistamm, Links ohne Namen bleiben im ersten
            index = self.packages.index(pkg)
            self._unregister(pkg)
            self._ops.append(("package_removed", pkg.id))
            unnamed = groups.get("", [])
            for i, (base, links) in enumerate(named.items()):
                new = Package(name=base, links=links + (unnamed if i == 0 else []), passwords=list(pkg.passwords),
                              comment=pkg.comment, source=pkg.source)
                self._register(new, index + i)
                self._ops.append(("package_added", new.to_dict()))
            self._save_needed = True

    # ======================================================================
    # Downloads
    # ======================================================================
    async def _scheduler_loop(self) -> None:
        while True:
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=1.0)
            except TimeoutError:
                pass
            self._wake.clear()
            if self.running and not self._shutting_down:
                try:
                    self._schedule()
                except Exception:  # pragma: no cover
                    log.exception("Scheduler error")

    def _route(self, link: Link) -> _Route | str | None:
        """Weg für einen Link: eigenes Premium-Konto, sonst ein Multi-Hoster, sonst ein
        Free-/ungeprüftes Konto bzw. der Hoster ohne Konto. Text = warten (Grund)."""
        plugin = hosters.plugin_for(link.url)
        if plugin is None:
            return None
        own = self.accounts.for_hoster(plugin.name) if plugin.account_fields else None
        if own is not None and (own.premium or own.valid is None):
            return _Route(plugin, own, link.url, plugin.name)
        multi = self._multi_route(link, plugin)
        if multi is not None:
            return multi
        if own is not None or not plugin.requires_account:
            return _Route(plugin, own, link.url, plugin.name)
        if any(self.accounts.usable_for(m.name) for m in hosters.multi_hosters()):
            return _("Waiting for a {hoster} account (no multi-hoster can download the link right now)").format(hoster=plugin.display_name())
        return _("Waiting for a {hoster} account or a multi-hoster").format(hoster=plugin.display_name())

    def _multi_route(self, link: Link, plugin: HosterPlugin) -> _Route | None:
        """Erster Multi-Hoster mit nutzbarem Konto, der den Hoster des Links lädt."""
        multis = hosters.multi_hosters()
        if not multis:
            return None
        domains = domain_candidates(link.url, () if plugin.generic else plugin.domains)
        url = link.url if plugin.generic else plugin.normalize_url(link.url)
        now = time.time()
        for mh in multis:
            assert isinstance(mh, MultiHosterPlugin)
            if self._link_blocks.get((link.id, mh.name), 0) > now:
                continue
            for acc in self.accounts.usable_for(mh.name):
                if acc.valid and not acc.premium:
                    continue  # bekanntermaßen ohne Premium
                hosts = mh.cached_hosts(acc)
                domain = next((d for d in domains if d in hosts), None)
                if domain is None:
                    continue
                target = domain if plugin.generic else plugin.name
                if self._host_blocks.get((mh.name, target), 0) > now:
                    continue
                return _Route(mh, acc, url, mh.name, via=mh.display_name(), target=target)
        return None

    def _schedule(self) -> None:
        limit = self.settings.max_parallel_downloads
        per_route = Counter(self._task_keys.values())
        now = time.time()
        pending = False
        for pkg in self.packages:
            if pkg.stage != Stage.QUEUE:
                continue
            for link in pkg.links:
                if link.id in self._tasks:
                    continue
                if link.state == LinkState.WAITING:
                    pending = True
                    if link.retry_at > now:
                        continue
                elif link.state != LinkState.QUEUED:
                    continue
                pending = True
                if len(self._tasks) >= limit:
                    continue
                route = self._route(link)
                if route is None:
                    link.state, link.message = LinkState.FAILED, _("No plugin for this link")
                    self._touch(pkg, link)
                    continue
                if isinstance(route, str):
                    if link.message != route or link.state != LinkState.QUEUED:
                        link.state, link.message = LinkState.QUEUED, route
                        self._touch(pkg, link)
                    continue
                if route.plugin.max_parallel and per_route[route.key] >= route.plugin.max_parallel:
                    continue
                per_route[route.key] += 1
                self._task_keys[link.id] = route.key
                self._tasks[link.id] = asyncio.create_task(self._download(pkg, link, route))
        if not pending and not self._tasks and self.running:
            self.running = False
            self._ops.append(("running", False))
            if any(p.stage == Stage.QUEUE for p in self.packages):
                self._notify("success", _("All downloads finished"))

    def _progress(self, pkg: Package, link: Link, done: int, total: int | None) -> None:
        link.downloaded = done
        if total:
            link.size = total
        now = time.monotonic()
        last = self._speed.get(link.id)
        if last is None:
            self._speed[link.id] = (now, done)
        elif now - last[0] >= SPEED_WINDOW:
            inst = max(0.0, (done - last[1]) / (now - last[0]))
            link.speed = inst if link.speed == 0 else 0.5 * inst + 0.5 * link.speed
            self._speed[link.id] = (now, done)
        self._dirty_links[link.id] = pkg
        self._dirty_pkgs.add(pkg.id)

    async def _download(self, pkg: Package, link: Link, route: _Route) -> None:
        plugin, account = route.plugin, route.account
        link.via = route.via
        link.state, link.message = LinkState.STARTING, _("Connecting via {via}…").format(via=route.via) if route.via else _("Connecting…")
        self._attempt_start[link.id] = link.downloaded
        self._touch(pkg, link)
        try:
            dd = await plugin.resolve(self.client, route.url, account)
            if not link.name and dd.name:
                link.name = sanitize_filename(dd.name)
            if dd.size and not link.size:
                link.size = dd.size
            folder = self._folder(pkg)
            name = link.name
            if name:
                target = folder / name
                if target.exists() and not (folder / (name + PART_SUFFIX)).exists():
                    action = self.settings.file_exists_action
                    if action == "skip":
                        link.state, link.message = LinkState.SKIPPED, _("File already existed")
                        link.downloaded = target.stat().st_size
                        self._link_done(pkg, link)
                        return
                    if action == "rename":
                        name = unique_path(target).name
                        link.name = name
            link.state, link.message = LinkState.DOWNLOADING, ""
            self._touch(pkg, link)
            part, name, size = await download_file(
                self.client, dd, folder, name, limiter=self.limiter,
                progress=lambda d, t: self._progress(pkg, link, d, t))
            final = folder / name
            if final.exists() and self.settings.file_exists_action != "overwrite":
                final = unique_path(final)
            os.replace(part, final)
            link.name, link.size, link.downloaded = final.name, size, size
            link.state, link.message, link.attempts = LinkState.FINISHED, "", 0
            self._link_done(pkg, link)
        except asyncio.CancelledError:
            reason = self._cancel_reason.pop(link.id, "stop")
            if reason == "pause":
                link.state, link.message = LinkState.PAUSED, ""
            elif reason != "remove":
                link.state, link.message = LinkState.QUEUED, "" if self._shutting_down else _("Stopped")
            raise
        except FileOfflineError as exc:
            self._fail(pkg, link, str(exc) or _("File offline"))
        except AccountRequiredError as exc:
            self._fail(pkg, link, str(exc))
        except AccountError as exc:
            if account is not None:
                account.valid, account.message = False, str(exc)
                self._emit_accounts()
                self._notify("error", _("Account {label} ({hoster}): {status}").format(label=account.label, hoster=account.hoster, status=exc))
            link.state, link.message = LinkState.QUEUED, str(exc)
        except PreparingError as exc:
            self._retry_later(pkg, link, str(exc), exc.retry_after, count=False)
        except AccountUnavailableError as exc:  # auch TrafficLimitError
            if account is not None:
                account.blocked_until = time.time() + exc.retry_after
                self._emit_accounts()
            self._retry_elsewhere(pkg, link, str(exc), exc.retry_after)
        except HostUnavailableError as exc:
            if route.via:
                self._host_blocks[(plugin.name, route.target)] = time.time() + exc.retry_after
                self._retry_elsewhere(pkg, link, str(exc), exc.retry_after)
            else:
                self._retry_later(pkg, link, str(exc), exc.retry_after)
        except TemporaryError as exc:
            self._retry_later(pkg, link, str(exc), exc.retry_after)
        except httpx.HTTPError as exc:
            self._retry_later(pkg, link, _("Network error: {error}").format(error=type(exc).__name__), 30)
        except HosterError as exc:
            if route.via:
                # beim Multi-Hoster gescheitert: für diesen Link eine Weile übergehen
                self._link_blocks[(link.id, plugin.name)] = time.time() + LINK_BLOCK
                if isinstance(self._route(link), _Route):
                    link.state, link.message = LinkState.QUEUED, _("{error} – trying another route").format(error=exc)
                else:
                    self._fail(pkg, link, str(exc))
            else:
                self._fail(pkg, link, str(exc))
        except extractor.ExtractError as exc:  # pragma: no cover - nicht erwartet
            self._fail(pkg, link, str(exc))
        except Exception as exc:
            log.exception("Download %s failed", link.url)
            self._fail(pkg, link, _("Internal error: {error}").format(error=exc))
        finally:
            self._tasks.pop(link.id, None)
            self._task_keys.pop(link.id, None)
            self._speed.pop(link.id, None)
            self._attempt_start.pop(link.id, None)
            link.speed = 0.0
            if link.id in self._links:
                self._touch(pkg, link)
            self._wake.set()

    def _fail(self, pkg: Package, link: Link, message: str) -> None:
        link.state, link.message = LinkState.FAILED, message
        log.info("Failed: %s – %s", link.url, message)

    def _retry_elsewhere(self, pkg: Package, link: Link, message: str, retry_after: float) -> None:
        """Konto/Multi-Hoster gesperrt: gleich einen anderen Weg nehmen, sonst warten."""
        delay = 2.0 if isinstance(self._route(link), _Route) else retry_after
        self._retry_later(pkg, link, message, delay, count=False)

    def _retry_later(self, pkg: Package, link: Link, message: str, retry_after: float, count: bool = True) -> None:
        if count:
            if link.downloaded > self._attempt_start.get(link.id, link.downloaded):
                link.attempts = 0  # es ging voran: Zähler zurücksetzen
            link.attempts += 1
            if link.attempts > self.settings.max_retries:
                self._fail(pkg, link, _("{message} (after {count} attempts)").format(message=message, count=link.attempts - 1))
                return
            delay = min(MAX_BACKOFF, max(1.0, retry_after) * (2 ** max(0, link.attempts - 1)))
        else:
            delay = min(MAX_BACKOFF, max(1.0, retry_after))  # kein Fehlversuch: ohne Verdopplung
        link.state, link.message = LinkState.WAITING, message
        link.retry_at = time.time() + delay

    def _link_done(self, pkg: Package, link: Link) -> None:
        self._touch(pkg, link)
        self._save_needed = True
        if all(l.state in DONE_STATES for l in pkg.links):
            self._notify("success", _("Package “{package}” finished downloading").format(package=pkg.name))
        if self.settings.auto_extract:
            self._queue_extract(pkg)

    # ======================================================================
    # Entpacken
    # ======================================================================
    def _queue_extract(self, pkg: Package) -> None:
        if pkg.id in self._extract_pending:
            return
        self._extract_pending.add(pkg.id)
        self._extract_queue.put_nowait(pkg.id)

    def _manual_extract(self, package_id: str) -> None:
        pkg = self._pkg(package_id)
        if not pkg:
            return
        if pkg.extract_state == ExtractState.DONE:
            pkg.extracted.clear()  # ausdrücklich erneut entpacken
        if pkg.extract_state != ExtractState.RUNNING:
            pkg.extract_state, pkg.extract_message = ExtractState.NONE, ""
        self._touch(pkg)
        self._queue_extract(pkg)

    async def _extract_loop(self) -> None:
        while True:
            pkg_id = await self._extract_queue.get()
            self._extract_pending.discard(pkg_id)
            pkg = self._pkg(pkg_id)
            if pkg is None or pkg.stage != Stage.QUEUE:
                continue
            try:
                await self._extract_package(pkg)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.exception("Extracting %s failed", pkg.name)
                pkg.extract_state, pkg.extract_message = ExtractState.FAILED, _("Internal error: {error}").format(error=exc)
                self._touch(pkg)

    async def _extract_package(self, pkg: Package) -> None:
        names = [l.name for l in pkg.links if l.name]
        done = {l.name for l in pkg.links if l.state in DONE_STATES}
        all_done = all(l.state in DONE_STATES or l.state == LinkState.FAILED for l in pkg.links)
        groups = extractor.group_archives(names)
        if not groups:
            return
        if extractor.find_7z() is None:
            pkg.extract_state = ExtractState.FAILED
            pkg.extract_message = _("7-Zip not found (install the 7zip package)")
            self._touch(pkg)
            return
        folder = self._folder(pkg)
        for group in groups:
            if group.first in pkg.extracted:
                continue
            if not all(v in done for v in group.volumes):
                continue
            if not group.complete and not all_done:
                continue  # Nummerierung lückenhaft – evtl. kommen noch Teile
            if any(not (folder / v).exists() for v in group.volumes):
                pkg.extract_state = ExtractState.FAILED
                pkg.extract_message = _("{name}: archive parts are missing on disk").format(name=group.first)
                self._touch(pkg)
                return
            dest = folder / sanitize_filename(group.base, "entpackt") if self.settings.extract_subfolder else folder
            pkg.extract_state, pkg.extract_progress = ExtractState.RUNNING, 0.0
            pkg.extract_message = _("Extracting {name}").format(name=group.first)
            self._touch(pkg)

            def on_progress(value: float) -> None:
                pkg.extract_progress = value
                self._dirty_pkgs.add(pkg.id)

            candidates = list(dict.fromkeys(pkg.passwords + self.settings.passwords))
            try:
                used = await extractor.extract(folder / group.first, dest, passwords=candidates,
                                               overwrite=self.settings.extract_overwrite, progress=on_progress)
            except extractor.WrongPasswordError:
                pkg.extract_state = ExtractState.PASSWORD
                pkg.extract_message = _("{name}: password missing or wrong").format(name=group.first)
                self._notify("warning", _("“{package}”: password required for {name}").format(package=pkg.name, name=group.first))
                self._touch(pkg)
                return
            except extractor.ExtractError as exc:
                pkg.extract_state, pkg.extract_message = ExtractState.FAILED, str(exc)
                self._notify("error", _("“{package}”: extraction failed – {error}").format(package=pkg.name, error=exc))
                self._touch(pkg)
                return
            pkg.extracted.append(group.first)
            if used and used not in pkg.passwords:
                pkg.passwords.insert(0, used)
            await self._after_extract(pkg, folder, group.volumes)
            self._touch(pkg)

        remaining = [g for g in groups if g.first not in pkg.extracted]
        if not remaining:
            pkg.extract_state, pkg.extract_progress = ExtractState.DONE, 1.0
            pkg.extract_message = _("Extracted")
            self._notify("success", _("“{package}” was extracted").format(package=pkg.name))
        else:
            pkg.extract_state = ExtractState.PENDING
            pkg.extract_message = _("Waiting for parts (open archives: {count})").format(count=len(remaining))
        self._touch(pkg)

    async def _after_extract(self, pkg: Package, folder: Path, volumes: Iterable[str]) -> None:
        action = self.settings.after_extract
        if action == "keep":
            return
        paths = [folder / v for v in volumes if (folder / v).exists()]
        if action == "delete":
            for path in paths:
                try:
                    path.unlink()
                except OSError as exc:
                    log.warning("Could not delete %s: %s", path, exc)
            return
        gio = shutil.which("gio")
        if not gio:
            self._notify("warning", _("Trash not available (gio is missing) – archives are left in place"))
            return
        proc = await asyncio.create_subprocess_exec(gio, "trash", "--", *map(str, paths),
                                                    stdin=asyncio.subprocess.DEVNULL,
                                                    stdout=asyncio.subprocess.DEVNULL,
                                                    stderr=asyncio.subprocess.PIPE)
        _, err = await proc.communicate()
        if proc.returncode != 0:
            self._notify("warning", _("Archives were not moved to the trash: {error}").format(error=err.decode(errors="replace").strip()))
