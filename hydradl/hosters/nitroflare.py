"""Nitroflare (nitroflare.com, nitro.download) – nur Premium, über die API v2.

Doku: https://nitroflare.com/member?s=general-api
* Konto = E-Mail-Adresse + Premium-Key (nicht das Passwort).
* ``getFileInfo`` prüft bis zu 100 Dateien ohne Konto, ``getKeyInfo`` liefert den
  Kontostatus, ``getDownloadLink`` den Direktlink.
* Fehlercode 12 bedeutet, dass Nitroflare für die API ein Captcha verlangt. HydraDL
  löst keine Captchas: das Konto wird pausiert und später erneut versucht.
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Sequence

import httpx

from ..i18n import _, N_
from .base import (AccountError, AccountField, AccountInfo, AccountRequiredError, AccountUnavailableError,
                   Availability, DirectDownload, FileOfflineError, HosterPlugin, LinkInfo, TemporaryError,
                   fetch_json, to_int)

if TYPE_CHECKING:
    from ..core.accounts import Account

SITE = "https://nitroflare.com"
API = SITE + "/api/v2/"
SERVICE = "Nitroflare"

_ID = re.compile(r"^https?://(?:www\.)?(?:nitroflare\.(?:com|net)|nitro\.download)/(?:view|watch)/(?P<id>[A-Z0-9]+)"
                 r"(?:[/?#]|$)", re.I)
_MAINTENANCE = re.compile(r"upgrading the site system|maintenance", re.I)


def file_id(url: str) -> str | None:
    m = _ID.match(url.strip())
    return m.group("id").upper() if m else None


class Nitroflare(HosterPlugin):
    name = "nitroflare.com"
    title = "Nitroflare"
    domains = ("nitroflare.com", "nitroflare.net", "nitro.download")
    patterns = (_ID.pattern,)
    account_fields = (
        AccountField("username", N_("Email address")),
        AccountField("premium_key", N_("Premium key"), secret=True),
    )
    account_hint = N_("Nitroflare signs in via the API with email address and premium key "
                      "(not with the password); you find the key in the member area.")
    requires_account = True
    check_batch_size = 100

    def normalize_url(self, url: str) -> str:
        fid = file_id(url)
        return f"{SITE}/view/{fid}" if fid else url.strip()

    async def _api(self, client: httpx.AsyncClient, method: str, **params: str) -> dict:
        resp, data = await fetch_json(client, "GET", API + method, SERVICE, params=params)
        if not isinstance(data, dict):
            raise TemporaryError(_("Nitroflare: unexpected response"), 300)
        if data.get("type") == "success":
            return data.get("result") or {}
        raise self._error(to_int(data.get("code")), str(data.get("message") or ""), resp.status_code)

    @staticmethod
    def _error(code: int | None, message: str, status: int) -> Exception:
        if code == 1:
            return AccountError(_("Nitroflare: account has no active premium"))
        if code == 4:
            return FileOfflineError(_("File no longer exists"))
        if code == 8:
            return AccountError(_("Nitroflare: email address or premium key is wrong"))
        if code in (6, 12):
            return AccountUnavailableError(_("Nitroflare currently requires a captcha for the API – "
                                             "HydraDL will try again later"), 3600)
        if "expired" in message.lower() or "inactive" in message.lower():
            return AccountError(_("Nitroflare: {message}").format(message=message))
        if status >= 500 or _MAINTENANCE.search(message):
            return TemporaryError(_("Nitroflare: maintenance or server error ({reason})").format(reason=message or status), 900)
        return TemporaryError(_("Nitroflare: {message}").format(message=message or _("Error {code}").format(code=code)), 300)

    def _credentials(self, account: "Account") -> dict[str, str]:
        user, key = account.get("username").strip(), account.get("premium_key").strip()
        if not user or not key:
            raise AccountError(_("Nitroflare: enter email address and premium key"))
        return {"user": user, "premiumKey": key}

    # -- Linkprüfung -------------------------------------------------------
    async def check_links(self, client: httpx.AsyncClient, urls: Sequence[str],
                          account: "Account | None") -> list[LinkInfo]:
        ids = {u: file_id(u) for u in urls}
        codes = list(dict.fromkeys(i for i in ids.values() if i))
        found: dict[str, dict] = {}
        for start in range(0, len(codes), 100):
            result = await self._api(client, "getFileInfo", files=",".join(codes[start:start + 100]))
            files = result.get("files")
            if isinstance(files, dict):
                found.update({str(k).upper(): v for k, v in files.items() if isinstance(v, dict)})
        out = []
        for url, fid in ids.items():
            entry = found.get(fid or "")
            if not fid:
                out.append(LinkInfo(url, Availability.UNKNOWN, message=_("Not a valid Nitroflare link")))
            elif entry is None or str(entry.get("status", "")).lower() != "online":
                out.append(LinkInfo(url, Availability.OFFLINE, name=(entry or {}).get("name") or None,
                                    message=_("File no longer exists")))
            else:
                out.append(LinkInfo(url, Availability.ONLINE, name=entry.get("name") or None,
                                    size=to_int(entry.get("size"))))
        return out

    # -- Konto -------------------------------------------------------------
    async def account_info(self, client: httpx.AsyncClient, account: "Account") -> AccountInfo:
        result = await self._api(client, "getKeyInfo", **self._credentials(account))
        expires = None
        try:
            expires = datetime.strptime(str(result.get("expiryDate") or ""), "%Y-%m-%d %H:%M:%S") \
                .replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            pass
        premium = str(result.get("status", "")).lower() == "active" and (expires is None or expires > time.time())
        info = AccountInfo(valid=True, premium=premium, expires=expires,
                           traffic_left=to_int(result.get("trafficLeft")))
        if not premium:
            info.message = _("No active premium (status: {status})").format(
                status=result.get("status") or _("unknown"))
        return info

    # -- Download ------------------------------------------------------------
    async def resolve(self, client: httpx.AsyncClient, url: str, account: "Account | None") -> DirectDownload:
        if account is None:
            raise AccountRequiredError(_("Nitroflare: premium account or multi-hoster required"))
        fid = file_id(url)
        if not fid:
            raise FileOfflineError(_("Not a valid Nitroflare link"))
        result = await self._api(client, "getDownloadLink", file=fid, **self._credentials(account))
        direct = str(result.get("url") or "")
        if not direct.startswith("http"):
            raise TemporaryError(_("Nitroflare: no download link received"), 300)
        return DirectDownload(url=direct, name=result.get("name") or None, size=to_int(result.get("size")),
                              resumable=True, max_connections=1)
