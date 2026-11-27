"""Premiumize.me (multi-hoster) via the official API.

Docs: https://www.premiumize.me/api
* Account = API key (premiumize.me/account), sent as a Bearer header.
* ``services/list`` – supported services (``directdl`` plus alias domains),
  ``transfer/directdl`` – immediately downloadable direct link, ``account/info`` – status.
* Errors come with HTTP 200 and a fixed code string (e.g. ``service_down``).
"""

from __future__ import annotations

import posixpath
from typing import TYPE_CHECKING, Any, Iterable

import httpx

from ..i18n import _, N_
from .base import (AccountError, AccountField, AccountInfo, AccountRequiredError, DirectDownload, FileOfflineError,
                   HostUnavailableError, HosterError, MultiHosterPlugin, TemporaryError, TrafficLimitError,
                   fetch_json, to_int)

if TYPE_CHECKING:
    from ..core.accounts import Account

API = "https://www.premiumize.me/api/"
SERVICE = "Premiumize"


class Premiumize(MultiHosterPlugin):
    name = "premiumize.me"
    title = "Premiumize"
    account_fields = (
        AccountField("username", N_("Username (display only)")),
        AccountField("api_key", N_("API key"), secret=True),
    )
    account_hint = N_("You can find the API key on premiumize.me under “Account”.")

    async def _api(self, client: httpx.AsyncClient, method: str, path: str, account: "Account",
                   **kwargs: Any) -> dict:
        key = account.get("api_key").strip()
        if not key:
            raise AccountError(_("Premiumize: enter your API key"))
        _resp, data = await fetch_json(client, method, API + path, SERVICE,
                                       headers={"Authorization": f"Bearer {key}"}, **kwargs)
        if not isinstance(data, dict):
            raise TemporaryError(_("{service}: unexpected response").format(service=SERVICE), 300)
        if data.get("status") == "success":
            return data
        raise self._error(str(data.get("code") or ""), str(data.get("message") or ""))

    @staticmethod
    def _error(code: str, message: str) -> Exception:
        if message or code:
            text = _("Premiumize error: {message}").format(message=message or code)
        else:
            text = _("Premiumize: unknown error")
        if code == "authentication_failed":
            return AccountError(_("Premiumize: API key invalid"))
        if code == "permission_denied":
            return AccountError(_("Premiumize: access denied ({message})").format(message=message)
                                if message else _("Premiumize: access denied (account restricted)"))
        if code == "account_limit_reached":
            return TrafficLimitError(_("Premiumize: fair-use points used up"), 3600)
        if code == "service_limit_reached":
            return HostUnavailableError(_("Premiumize: limit for this hoster reached"), 3 * 3600)
        if code == "service_down":
            return HostUnavailableError(_("Premiumize: hoster currently unreachable"), 1800)
        if code == "service_unsupported":
            return HostUnavailableError(_("Premiumize does not support this hoster"), 6 * 3600)
        if code == "not_found":
            return FileOfflineError(_("File no longer exists"))
        if code == "rate_limit_reached":
            return TemporaryError(_("Premiumize: too many requests – short pause"), 60)
        if code in ("link_generation_failed", "transient_error"):
            return TemporaryError(text, 60)
        if code in ("invalid_request", "permanent_error"):
            return HosterError(text)
        return TemporaryError(text, 600)

    # -- Account & hosters ---------------------------------------------------
    async def account_info(self, client: httpx.AsyncClient, account: "Account") -> AccountInfo:
        data = await self._api(client, "GET", "account/info", account)
        expires = to_int(data.get("premium_until")) or None
        premium = bool(expires)
        info = AccountInfo(valid=True, premium=premium, expires=expires)
        used = data.get("limit_used")
        if isinstance(used, (int, float)):
            info.message = _("Fair use: {percent}% used").format(percent=round(used * 100))
        if not premium:
            info.message = _("No active premium")
        if not account.fields.get("username") and data.get("customer_id"):
            account.fields["username"] = _("Customer {id}").format(id=data["customer_id"])
        return info

    async def fetch_hosts(self, client: httpx.AsyncClient, account: "Account") -> Iterable[str]:
        data = await self._api(client, "GET", "services/list", account)
        aliases = data.get("aliases") if isinstance(data.get("aliases"), dict) else {}
        out: list[str] = []
        for service in data.get("directdl") or []:
            out.append(str(service))
            out.extend(str(a) for a in aliases.get(service) or [])
        return out

    # -- Download ------------------------------------------------------------
    async def resolve(self, client: httpx.AsyncClient, url: str, account: "Account | None") -> DirectDownload:
        if account is None:
            raise AccountRequiredError(_("Premiumize: account required"))
        data = await self._api(client, "POST", "transfer/directdl", account, data={"src": url})
        content = [c for c in data.get("content") or [] if isinstance(c, dict) and str(c.get("link", "")).startswith("http")]
        if not content:
            raise TemporaryError(_("Premiumize: no download link received"), 300)
        entry = max(content, key=lambda c: to_int(c.get("size")) or 0)  # one hoster link = one file
        name = posixpath.basename(str(entry.get("path") or "")) or None
        return DirectDownload(url=str(entry["link"]), name=name, size=to_int(entry.get("size")) or None,
                              resumable=True, max_connections=1)
