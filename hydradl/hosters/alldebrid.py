"""AllDebrid (multi-hoster) via the official API v4/v4.1.

Docs: https://docs.alldebrid.com/
* Account = API key (alldebrid.com/apikeys), sent as a Bearer header. The ``agent``
  parameter that used to be required has been optional since 01/2025; HydraDL only
  sends the generic name "HydraDL".
* ``/v4.1/user/hosts`` – hosters of this account, ``/v4/link/unlock`` – direct link,
  ``/v4/link/infos`` – link check. Some links are generated with a delay
  (``delayed``); ``/v4/link/delayed`` is then polled again later.
* Limit: 12 requests per second, 600 per minute.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Iterable, Sequence

import httpx

from ..i18n import _, N_
from .base import (AccountError, AccountField, AccountInfo, AccountRequiredError, AccountUnavailableError,
                   Availability, DirectDownload, FileOfflineError, HostUnavailableError, HosterError, LinkInfo,
                   MultiHosterPlugin, PreparingError, TemporaryError, fetch_json, to_int)

if TYPE_CHECKING:
    from ..core.accounts import Account

API = "https://api.alldebrid.com/"
SERVICE = "AllDebrid"
AGENT = "HydraDL"


class AllDebrid(MultiHosterPlugin):
    name = "alldebrid.com"
    title = "AllDebrid"
    account_fields = (
        AccountField("username", N_("Username (display only)")),
        AccountField("api_key", N_("API key"), secret=True),
    )
    account_hint = N_("You can create an API key at alldebrid.com/apikeys.")
    check_batch_size = 25

    def __init__(self) -> None:
        super().__init__()
        self._delayed: dict[tuple[str, str], int] = {}  # (account, link) -> delayed ID

    async def _api(self, client: httpx.AsyncClient, method: str, path: str, account: "Account",
                   **kwargs: Any) -> dict:
        key = account.get("api_key").strip()
        if not key:
            raise AccountError(_("AllDebrid: enter your API key"))
        params = {"agent": AGENT, **kwargs.pop("params", {})}
        resp, data = await fetch_json(client, method, API + path, SERVICE, params=params,
                                      headers={"Authorization": f"Bearer {key}"}, **kwargs)
        if not isinstance(data, dict):
            raise TemporaryError(_("{service}: unexpected response").format(service=SERVICE), 300)
        if data.get("status") == "success":
            return data.get("data") or {}
        error = data.get("error") or {}
        if resp.status_code == 429 and not error:
            raise TemporaryError(_("AllDebrid: too many requests – short pause"), 60)
        raise self._error(str(error.get("code") or ""), str(error.get("message") or ""))

    @staticmethod
    def _error(code: str, message: str) -> Exception:
        if message or code:
            text = _("AllDebrid error: {message}").format(message=message or code)
        else:
            text = _("AllDebrid: unknown error")
        if code in ("AUTH_MISSING_APIKEY", "AUTH_BAD_APIKEY", "AUTH_MISSING_AGENT", "AUTH_BAD_AGENT"):
            return AccountError(_("AllDebrid: API key invalid"))
        if code == "AUTH_USER_BANNED":
            return AccountError(_("AllDebrid: account banned"))
        if code == "AUTH_BLOCKED":
            return AccountUnavailableError(_("AllDebrid: access blocked – please open the confirmation email "
                                             "from AllDebrid"), 900)
        if code in ("MUST_BE_PREMIUM", "FREE_TRIAL_LIMIT_REACHED"):
            return AccountError(_("AllDebrid: account has no active premium"))
        if code == "NO_SERVER":
            return AccountUnavailableError(_("AllDebrid: access from servers/VPN not allowed"), 3600)
        if code == "LINK_DOWN":
            return FileOfflineError(_("File no longer exists"))
        if code == "LINK_PASS_PROTECTED":
            return HosterError(_("File is password-protected (not supported)"))
        if code in ("LINK_HOST_NOT_SUPPORTED", "LINK_NOT_SUPPORTED"):
            return HostUnavailableError(_("AllDebrid does not support this link"), 6 * 3600)
        if code == "LINK_HOST_LIMIT_REACHED":
            return HostUnavailableError(_("AllDebrid: daily limit for this hoster reached"), 3 * 3600)
        if code in ("LINK_HOST_UNAVAILABLE", "LINK_HOST_FULL", "LINK_TEMPORARY_UNAVAILABLE"):
            return HostUnavailableError(_("AllDebrid: hoster currently unavailable"), 1800)
        if code == "LINK_TOO_MANY_DOWNLOADS":
            return TemporaryError(_("AllDebrid: too many simultaneous downloads"), 60)
        if code == "DELAYED_INVALID_ID":
            return TemporaryError(_("AllDebrid: preparation expired – trying again"), 5)
        return TemporaryError(text, 300)

    # -- Account & hosters ---------------------------------------------------
    async def account_info(self, client: httpx.AsyncClient, account: "Account") -> AccountInfo:
        data = await self._api(client, "GET", "v4/user", account)
        user = data.get("user") or {}
        premium = bool(user.get("isPremium"))
        if not account.fields.get("username") and user.get("username"):
            account.fields["username"] = str(user["username"])
        return AccountInfo(valid=True, premium=premium, expires=to_int(user.get("premiumUntil")) or None,
                           message="" if premium else _("No active premium"))

    async def fetch_hosts(self, client: httpx.AsyncClient, account: "Account") -> Iterable[str]:
        data = await self._api(client, "GET", "v4.1/user/hosts", account)
        hosts = data.get("hosts") or {}
        out: list[str] = []
        for entry in (hosts.values() if isinstance(hosts, dict) else hosts):
            if isinstance(entry, dict) and entry.get("status") is not False:
                out.extend(str(d) for d in entry.get("domains") or [])
        return out

    # -- Link check --------------------------------------------------------
    async def check_links(self, client: httpx.AsyncClient, urls: Sequence[str],
                          account: "Account | None") -> list[LinkInfo]:
        if account is None:
            return await super().check_links(client, urls, account)
        data = await self._api(client, "POST", "v4/link/infos", account, data={"link[]": list(urls)})
        infos = [i for i in data.get("infos") or [] if isinstance(i, dict)]
        by_link = {str(i.get("link")): i for i in infos}
        out = []
        for index, url in enumerate(urls):
            info = by_link.get(url) or (infos[index] if len(infos) == len(urls) else None)
            if info is None:
                out.append(LinkInfo(url, Availability.UNKNOWN, message=_("No response from AllDebrid")))
                continue
            error = info.get("error") or {}
            if error:
                err = self._error(str(error.get("code") or ""), str(error.get("message") or ""))
                state = Availability.OFFLINE if isinstance(err, FileOfflineError) else Availability.UNKNOWN
                out.append(LinkInfo(url, state, message=str(err)))
            else:
                out.append(LinkInfo(url, Availability.ONLINE, name=info.get("filename") or None,
                                    size=to_int(info.get("size")) or None))
        return out

    # -- Download ------------------------------------------------------------
    async def resolve(self, client: httpx.AsyncClient, url: str, account: "Account | None") -> DirectDownload:
        if account is None:
            raise AccountRequiredError(_("AllDebrid: account required"))
        key = (account.id, url)
        delayed = self._delayed.get(key)
        if delayed is not None:
            return await self._poll_delayed(client, account, key, delayed)
        data = await self._api(client, "POST", "v4/link/unlock", account, data={"link": url})
        direct = str(data.get("link") or "")
        if direct.startswith("http"):
            return DirectDownload(url=direct, name=data.get("filename") or None,
                                  size=to_int(data.get("filesize")) or None, resumable=True, max_connections=1)
        delayed = to_int(data.get("delayed"))
        if delayed:
            self._delayed[key] = delayed
            raise PreparingError(_("AllDebrid is preparing the link"), 5)
        raise TemporaryError(_("AllDebrid: no download link received"), 300)

    async def _poll_delayed(self, client: httpx.AsyncClient, account: "Account", key: tuple[str, str],
                            delayed: int) -> DirectDownload:
        try:
            data = await self._api(client, "POST", "v4/link/delayed", account, data={"id": str(delayed)})
        except HosterError:
            self._delayed.pop(key, None)
            raise
        status = to_int(data.get("status"))
        if status == 2 and str(data.get("link") or "").startswith("http"):
            self._delayed.pop(key, None)
            return DirectDownload(url=str(data["link"]), resumable=True, max_connections=1)
        if status == 3:
            self._delayed.pop(key, None)
            raise TemporaryError(_("AllDebrid could not create the download link"), 300)
        wait = max(5, to_int(data.get("time_left")) or 5)
        raise PreparingError(_("AllDebrid is preparing the link (about {seconds} s left)").format(seconds=wait), min(wait, 60))
