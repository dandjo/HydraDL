"""Real-Debrid (multi-hoster) via the official REST API 1.0.

Docs: https://api.real-debrid.com/
* Account = private API token (real-debrid.com/apitoken), sent as a Bearer header.
* ``/hosts/domains`` – supported domains, ``/unrestrict/link`` – direct link,
  ``/unrestrict/check`` – link check without an account.
* Limit: 250 requests per minute.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import TYPE_CHECKING, Any, Iterable, Sequence

import httpx

from ..i18n import _, N_
from .base import (AccountError, AccountField, AccountInfo, AccountRequiredError, AccountUnavailableError,
                   API_UA, Availability, DirectDownload, FileOfflineError, HostUnavailableError, HosterError, LinkInfo,
                   MultiHosterPlugin, TemporaryError, TrafficLimitError, fetch_json, to_int)

if TYPE_CHECKING:
    from ..core.accounts import Account

API = "https://api.real-debrid.com/rest/1.0/"
SERVICE = "Real-Debrid"


def parse_iso(value: Any) -> float | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


class RealDebrid(MultiHosterPlugin):
    name = "real-debrid.com"
    title = "Real-Debrid"
    account_fields = (
        AccountField("username", N_("Username (display only)")),
        AccountField("api_token", N_("API token"), secret=True),
    )
    account_hint = N_("You can find your private API token at real-debrid.com/apitoken.")
    check_batch_size = 20

    async def _api(self, client: httpx.AsyncClient, method: str, path: str, account: "Account | None" = None,
                   **kwargs: Any) -> Any:
        headers = {}
        if account is not None:
            token = account.get("api_token").strip()
            if not token:
                raise AccountError(_("Real-Debrid: enter your API token"))
            headers["Authorization"] = f"Bearer {token}"
        resp, data = await fetch_json(client, method, API + path, SERVICE, headers=headers, **kwargs)
        if resp.status_code >= 400 or (isinstance(data, dict) and "error" in data):
            info = data if isinstance(data, dict) else {}
            raise self._error(resp.status_code, to_int(info.get("error_code")), str(info.get("error") or ""))
        return data

    @staticmethod
    def _error(status: int, code: int | None, message: str) -> Exception:
        if message:
            text = _("Real-Debrid error: {message}").format(message=message)
        else:
            text = _("Real-Debrid error {code}").format(code=code if code is not None else status)
        if code in (8, 9, 12, 13, 14, 15) or (code is None and status in (401, 403)):
            return AccountError(_("Real-Debrid: API token invalid or account blocked") if code in (8, None, 9)
                                else text)
        if code in (10, 11):
            return AccountError(_("Real-Debrid: two-factor confirmation required – create a new API token"))
        if code == 20:
            return AccountError(_("Real-Debrid: account has no active premium"))
        if code == 16:
            return HostUnavailableError(_("Real-Debrid does not support this hoster"), 6 * 3600)
        if code in (17, 19):
            return HostUnavailableError(_("Real-Debrid: hoster under maintenance or unavailable"), 1800)
        if code == 18:
            return HostUnavailableError(_("Real-Debrid: daily limit for this hoster reached"), 3 * 3600)
        if code in (23, 36):
            return TrafficLimitError(_("Real-Debrid: traffic used up (fair use)"), 3600)
        if code == 22:
            return AccountUnavailableError(_("Real-Debrid: IP address not allowed (VPN/server?)"), 3600)
        if code == 21:
            return TemporaryError(_("Real-Debrid: too many simultaneous downloads"), 60)
        if code in (24, 35):
            return FileOfflineError(_("File not available") if code == 24 else _("File has been blocked"))
        if code in (5, 34) or status == 429:
            return TemporaryError(_("Real-Debrid: too many requests – short pause"), 60)
        if code in (1, 2, 37):
            return HosterError(text)
        return TemporaryError(text, 300)

    # -- Account & hosters ---------------------------------------------------
    async def account_info(self, client: httpx.AsyncClient, account: "Account") -> AccountInfo:
        data = await self._api(client, "GET", "user", account)
        data = data if isinstance(data, dict) else {}
        expires = parse_iso(data.get("expiration"))
        premium = str(data.get("type", "")).lower() == "premium" and (to_int(data.get("premium")) or 0) > 0
        if not account.fields.get("username") and data.get("username"):
            account.fields["username"] = str(data["username"])
        return AccountInfo(valid=True, premium=premium, expires=expires,
                           message="" if premium else _("No active premium"))

    async def fetch_hosts(self, client: httpx.AsyncClient, account: "Account") -> Iterable[str]:
        data = await self._api(client, "GET", "hosts/domains")
        if not isinstance(data, list):
            raise TemporaryError(_("Real-Debrid: hoster list unreadable"), 600)
        return [str(d) for d in data]

    # -- Link check --------------------------------------------------------
    async def check_links(self, client: httpx.AsyncClient, urls: Sequence[str],
                          account: "Account | None") -> list[LinkInfo]:
        sem = asyncio.Semaphore(4)

        async def one(url: str) -> LinkInfo:
            async with sem:
                try:
                    resp = await client.post(API + "unrestrict/check", data={"link": url}, timeout=30,
                                             headers={"User-Agent": API_UA})
                except httpx.HTTPError as exc:
                    return LinkInfo(url, Availability.UNKNOWN, message=_("Check failed ({error})").format(error=type(exc).__name__))
            if resp.status_code == 503:  # per the docs: file not available
                return LinkInfo(url, Availability.OFFLINE, message=_("File not available"))
            try:
                data = resp.json()
            except ValueError:
                return LinkInfo(url, Availability.UNKNOWN, message=_("Check failed (HTTP {status})").format(status=resp.status_code))
            data = data if isinstance(data, dict) else {}
            if resp.status_code >= 400 or "error" in data:
                err = self._error(resp.status_code, to_int(data.get("error_code")), str(data.get("error") or ""))
                state = Availability.OFFLINE if isinstance(err, FileOfflineError) else Availability.UNKNOWN
                return LinkInfo(url, state, message=str(err))
            name = data.get("filename") or None
            if not to_int(data.get("supported")):
                return LinkInfo(url, Availability.UNKNOWN, name=name, message=_("Not supported by Real-Debrid"))
            return LinkInfo(url, Availability.ONLINE, name=name, size=to_int(data.get("filesize")) or None)

        return list(await asyncio.gather(*(one(u) for u in urls)))

    # -- Download ------------------------------------------------------------
    async def resolve(self, client: httpx.AsyncClient, url: str, account: "Account | None") -> DirectDownload:
        if account is None:
            raise AccountRequiredError(_("Real-Debrid: account required"))
        data = await self._api(client, "POST", "unrestrict/link", account, data={"link": url})
        data = data if isinstance(data, dict) else {}
        direct = str(data.get("download") or "")
        if not direct.startswith("http"):
            raise TemporaryError(_("Real-Debrid: no download link received"), 300)
        return DirectDownload(url=direct, name=data.get("filename") or None,
                              size=to_int(data.get("filesize")) or None, resumable=True, max_connections=1)
