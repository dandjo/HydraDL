"""TorBox (Multi-Hoster) über die offizielle API v1.

Doku: https://api.torbox.app/docs (OpenAPI: /openapi.json)
* Konto = API-Key (torbox.app/settings), als Bearer-Header.
* Web-Downloads laufen in zwei Schritten: ``webdl/createwebdownload`` lässt TorBox
  die Datei auf seine Server laden (sofort fertig, wenn sie dort schon liegt),
  ``webdl/mylist`` zeigt den Fortschritt, ``webdl/requestdl`` liefert danach den
  CDN-Link. Solange TorBox lädt, wartet der Link in HydraDL mit Fortschrittsanzeige.
* ``createwebdownload`` ist auf 60 Aufträge pro Stunde begrenzt – laufende
  Aufträge werden daher wiederverwendet statt neu angelegt.
"""

from __future__ import annotations

import hashlib
import time
from datetime import datetime
from typing import TYPE_CHECKING, Any, Iterable

import httpx

from ..i18n import _, N_
from .base import (AccountError, AccountField, AccountInfo, AccountRequiredError, DirectDownload, HostUnavailableError,
                   HosterError, MultiHosterPlugin, PreparingError, TemporaryError, TrafficLimitError, fetch_json,
                   to_int)

if TYPE_CHECKING:
    from ..core.accounts import Account

API = "https://api.torbox.app/v1/api/"
SERVICE = "TorBox"
POLL_INTERVAL = 10.0  # Sekunden zwischen Fortschrittsabfragen
_FAILED_STATES = {"error", "failed", "expired", "stalled (no seeds)"}


def _iso(value: Any) -> float | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


class TorBox(MultiHosterPlugin):
    name = "torbox.app"
    title = "TorBox"
    account_fields = (
        AccountField("username", N_("Email address (display only)")),
        AccountField("api_key", N_("API key"), secret=True),
    )
    account_hint = N_("You can find the API key at torbox.app/settings. TorBox first downloads files to its "
                    "servers; until then the download waits and shows its progress.")
    hosts_ttl = 3600  # der Status der Hoster ändert sich oft

    def __init__(self) -> None:
        super().__init__()
        self._jobs: dict[tuple[str, str], int] = {}  # (Konto, Link) -> Web-Download-ID

    async def _api(self, client: httpx.AsyncClient, method: str, path: str, account: "Account",
                   **kwargs: Any) -> Any:
        key = account.get("api_key").strip()
        if not key:
            raise AccountError(_("TorBox: enter your API key"))
        resp, data = await fetch_json(client, method, API + path, SERVICE,
                                      headers={"Authorization": f"Bearer {key}"}, **kwargs)
        if not isinstance(data, dict):
            raise TemporaryError(_("{service}: unexpected response").format(service=SERVICE), 300)
        if data.get("success"):
            return data.get("data")
        raise self._error(str(data.get("error") or ""), str(data.get("detail") or ""), resp.status_code,
                          data.get("data") if isinstance(data.get("data"), dict) else {})

    @staticmethod
    def _error(code: str, detail: str, status: int, extra: dict) -> Exception:
        if detail or code:
            text = _("TorBox error: {message}").format(message=detail or code)
        else:
            text = _("TorBox error: HTTP {status}").format(status=status)
        if code in ("NO_AUTH", "BAD_TOKEN"):
            return AccountError(_("TorBox: API key invalid"))
        if code == "PLAN_RESTRICTED_FEATURE":
            return AccountError(_("TorBox: web downloads require a paid plan"))
        if code == "UNSUPPORTED_SITE":
            return HostUnavailableError(_("TorBox does not support this hoster"), 6 * 3600)
        if code == "TEMPORARILY_DISABLED":
            return HostUnavailableError(_("TorBox: hoster temporarily disabled"), 1800)
        if code == "DOWNLOAD_LIMIT_REACHED":
            return HostUnavailableError(text, 6 * 3600)
        if code == "MONTHLY_LIMIT":
            return TrafficLimitError(_("TorBox: monthly limit reached"), 6 * 3600)
        if code == "COOLDOWN_LIMIT":
            until = _iso(extra.get("cooldown_until"))
            return TrafficLimitError(_("TorBox: plan cooldown period"), max(300, (until or 0) - time.time()) if until
                                     else 3600)
        if code == "ACTIVE_LIMIT":
            return TemporaryError(_("TorBox: all download slots in use"), 120)
        if code == "RATE_LIMIT_EXCEEDED":
            return TemporaryError(_("TorBox: too many requests – short pause"), 120)
        if code in ("ITEM_NOT_ALLOWED", "INVALID_OPTION", "BOZO_TORRENT"):
            return HosterError(text)
        return TemporaryError(text, 120)

    # -- Konto & Hoster ------------------------------------------------------
    async def account_info(self, client: httpx.AsyncClient, account: "Account") -> AccountInfo:
        data = await self._api(client, "GET", "user/me", account) or {}
        expires = _iso(data.get("premium_expires_at"))
        premium = (to_int(data.get("plan")) or 0) > 0 and (expires is None or expires > time.time())
        return AccountInfo(valid=True, premium=premium, expires=expires,
                           message="" if premium else _("No paid plan (web downloads not possible)"))

    async def fetch_hosts(self, client: httpx.AsyncClient, account: "Account") -> Iterable[str]:
        data = await self._api(client, "GET", "webdl/hosters", account) or []
        out: list[str] = []
        for entry in data if isinstance(data, list) else []:
            if isinstance(entry, dict) and entry.get("status") is True:
                out.extend(str(d) for d in entry.get("domains") or [])
        return out

    # -- Download ------------------------------------------------------------
    async def resolve(self, client: httpx.AsyncClient, url: str, account: "Account | None") -> DirectDownload:
        if account is None:
            raise AccountRequiredError(_("TorBox: account required"))
        key = (account.id, url)
        job = self._jobs.get(key)
        if job is None:
            job = await self._create(client, account, url)
            self._jobs[key] = job
        item = await self._api(client, "GET", "webdl/mylist", account,
                               params={"id": str(job), "bypass_cache": "true"})
        if not isinstance(item, dict):
            self._jobs.pop(key, None)
            raise TemporaryError(_("TorBox: job no longer exists – it will be created again"), 10)
        files = [f for f in item.get("files") or [] if isinstance(f, dict)]
        if (item.get("download_present") or item.get("download_finished")) and files:
            entry = max(files, key=lambda f: to_int(f.get("size")) or 0)
            link = await self._api(client, "GET", "webdl/requestdl", account,
                                   params={"token": account.get("api_key").strip(), "web_id": str(job),
                                           "file_id": str(entry.get("id", 0))})
            if not str(link or "").startswith("http"):
                raise TemporaryError(_("TorBox: no download link received"), 120)
            self._jobs.pop(key, None)
            return DirectDownload(url=str(link), name=entry.get("short_name") or entry.get("name") or None,
                                  size=to_int(entry.get("size")) or None, resumable=True, max_connections=1)
        state = str(item.get("download_state") or "").lower()
        if state in _FAILED_STATES:
            self._jobs.pop(key, None)
            raise TemporaryError(_("TorBox could not download the file ({reason})").format(reason=item.get("error") or state), 600)
        progress = float(item.get("progress") or 0)
        raise PreparingError(_("TorBox is downloading the file to its server ({percent}%)").format(percent=round(progress * 100)), POLL_INTERVAL)

    async def _create(self, client: httpx.AsyncClient, account: "Account", url: str) -> int:
        try:
            data = await self._api(client, "POST", "webdl/createwebdownload", account, data={"link": url})
        except TemporaryError as exc:
            if "already queued" not in str(exc).lower():
                raise
            job = await self._find(client, account, url)
            if job is None:
                raise
            return job
        job = to_int((data or {}).get("webdownload_id"))
        if job is None:
            raise TemporaryError(_("TorBox: job was not created"), 300)
        return job

    async def _find(self, client: httpx.AsyncClient, account: "Account", url: str) -> int | None:
        """Bereits vorhandenen Auftrag zu einem Link suchen (Hash = MD5 des Links)."""
        digest = hashlib.md5(url.encode()).hexdigest()
        items = await self._api(client, "GET", "webdl/mylist", account, params={"bypass_cache": "true"}) or []
        for item in items if isinstance(items, list) else []:
            if isinstance(item, dict) and (item.get("original_url") == url or item.get("hash") == digest):
                return to_int(item.get("id"))
        return None
