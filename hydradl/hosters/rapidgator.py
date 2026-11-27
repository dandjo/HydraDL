"""Rapidgator (rapidgator.net, rg.to) – nur Premium, über die offizielle API v2.

Doku: https://rapidgator.net/article/api/index
* ``user/login`` (E-Mail, Passwort, ggf. 2FA-Code) liefert ein Token; es wird im
  Schlüsselbund gespeichert und erst bei „Session doesn't exist“ erneuert, damit
  nicht ständig neue Anmeldungen entstehen (Rapidgator sperrt sonst die IP).
* ``file/check_link`` prüft bis zu 25 Links auf einmal, ``file/download`` liefert
  den Direktlink. Ohne Konto wird die Dateiseite gelesen (nur Name/Größe).
* Laut Rapidgator sollen fehlgeschlagene Anfragen nicht endlos wiederholt werden:
  Anmeldefehler machen das Konto sofort ungültig.
"""

from __future__ import annotations

import asyncio
import logging
import re
from html import unescape
from typing import TYPE_CHECKING, Any, Sequence

import httpx

from ..i18n import _, N_
from .base import (AccountError, AccountField, AccountInfo, AccountRequiredError, AccountUnavailableError,
                   Availability, BROWSER_UA, DirectDownload, FileOfflineError, HosterPlugin, LinkInfo,
                   TemporaryError, TrafficLimitError, fetch_json, to_int)
from .ddownload import parse_size

if TYPE_CHECKING:
    from ..core.accounts import Account

log = logging.getLogger(__name__)

SITE = "https://rapidgator.net"
API = SITE + "/api/v2/"
SERVICE = "Rapidgator"

_ID = re.compile(r"^https?://(?:www\.)?(?:rapidgator\.(?:net|asia)|rg\.to)/file/(?P<id>[a-z0-9]{32}|\d+)(?:[/?#.]|$)",
                 re.I)
_PAGE_NAME = re.compile(r"<title>\s*Download file\s+(.+?)\s*</title>", re.I | re.S)
_PAGE_SIZE = re.compile(r"File size:\s*<strong>\s*([\d.,]+)\s*([KMGT]?i?B|bytes?)\s*</strong>", re.I)
_PAGE_OFFLINE = re.compile(r">\s*(?:404 File not found|Error 404)|File not found", re.I)


def file_id(url: str) -> str | None:
    m = _ID.match(url.strip())
    return m.group("id").lower() if m else None


class Rapidgator(HosterPlugin):
    name = "rapidgator.net"
    title = "Rapidgator"
    domains = ("rapidgator.net", "rapidgator.asia", "rg.to")
    patterns = (_ID.pattern,)
    account_fields = (
        AccountField("username", N_("Email address")),
        AccountField("password", N_("Password"), secret=True),
        AccountField("code", N_("2FA code (only with two-factor login)")),
    )
    account_hint = N_("Sign-in uses the official API. If two-factor login is active, enter the currently "
                      "valid code – it is only needed for the first sign-in.")
    requires_account = True
    check_batch_size = 25

    def __init__(self) -> None:
        self._login_lock: asyncio.Lock | None = None

    def normalize_url(self, url: str) -> str:
        fid = file_id(url)
        return f"{SITE}/file/{fid}" if fid else url.strip()

    # -- API ---------------------------------------------------------------
    async def _post(self, client: httpx.AsyncClient, method: str, data: dict[str, str]) -> tuple[int, str, Any]:
        resp, body = await fetch_json(client, "POST", API + method, SERVICE, data=data)
        if not isinstance(body, dict):
            raise TemporaryError(_("Rapidgator: unexpected response"), 300)
        status = to_int(body.get("status") or body.get("response_status")) or resp.status_code
        details = str(body.get("details") or body.get("response_details") or body.get("error") or "")
        return status, details, body.get("response")

    async def _login(self, client: httpx.AsyncClient, account: "Account") -> str:
        if self._login_lock is None:
            self._login_lock = asyncio.Lock()
        async with self._login_lock:
            token = account.secrets.get("token")
            if token:  # inzwischen von einem parallelen Aufruf erneuert
                return token
            user, password = account.get("username").strip(), account.get("password")
            if not user or not password:
                raise AccountError(_("Rapidgator: enter email address and password"))
            data = {"login": user, "password": password}
            code = account.fields.get("code", "").strip()
            if code:
                data["code"] = code
            status, details, response = await self._post(client, "user/login", data)
            if status != 200:
                raise self._error(status, details, login=True)
            token = str((response or {}).get("token") or "")
            if not token:
                raise TemporaryError(_("Rapidgator: sign-in returned no token"), 300)
            account.secrets["token"] = token
            account.fields.pop("code", None)  # Einmal-Code nicht erneut verwenden
            return token

    async def _call(self, client: httpx.AsyncClient, method: str, account: "Account", **params: str) -> dict:
        """API-Aufruf mit Token; ein abgelaufenes Token wird genau einmal erneuert."""
        for attempt in range(2):
            token = account.secrets.get("token") or await self._login(client, account)
            status, details, response = await self._post(client, method, {"token": token, **params})
            if status == 200:
                return response if isinstance(response, dict) else {"items": response}
            if attempt == 0 and self._session_expired(status, details):
                if account.secrets.get("token") == token:
                    account.secrets.pop("token", None)
                continue
            raise self._error(status, details)
        raise AccountError(_("Rapidgator: sign-in rejected"))

    @staticmethod
    def _session_expired(status: int, details: str) -> bool:
        text = details.lower()
        if any(s in text for s in ("password", "e-mail", "auth code", "frozen", "locked", "premium")):
            return False
        return status == 401 or "session" in text

    @staticmethod
    def _error(status: int, details: str, login: bool = False) -> Exception:
        text = details.lower()
        msg = details.removeprefix("Error:").removeprefix("Error.").strip() or _("Error {status}").format(status=status)
        if "auth code" in text or "2fa" in text:
            return AccountError(_("Rapidgator: two-factor code is missing or wrong – "
                                "re-create the account with the current code"))
        if any(s in text for s in ("login or password", "e-mail or password", "password cannot be blank",
                                   "login or password is missing", "wrong e-mail")):
            return AccountError(_("Rapidgator: email address or password is wrong"))
        if "frozen" in text or "locked for violation" in text:
            return AccountError(_("Rapidgator: account is blocked ({reason})").format(reason=msg))
        if "not premium" in text or "premium only" in text or "can download files up to" in text:
            return AccountError(_("Rapidgator: account has no active premium"))
        if status == 423 or "exceeded traffic" in text:
            return TrafficLimitError(_("Rapidgator: traffic used up"), 1800)
        if "denied by ip" in text:
            return AccountUnavailableError(_("Rapidgator: access denied from this IP address"), 7200)
        if "unusual ip" in text:
            return AccountUnavailableError(_("Rapidgator: please confirm the new IP address via the link in "
                                             "the email from Rapidgator"), 900)
        if "please wait" in text:
            return TemporaryError(_("Rapidgator: too many sign-ins – short pause"), 600)
        if login and status == 401:
            return AccountError(_("Rapidgator: sign-in rejected ({reason})").format(reason=msg))
        if status == 404:
            return FileOfflineError(_("File no longer exists"))
        if status == 503:
            return TemporaryError(_("Rapidgator: {message}").format(message=msg), 1800)
        if status >= 500:
            return TemporaryError(_("Rapidgator: server error ({message})").format(message=msg), 300)
        return TemporaryError(_("Rapidgator: {message}").format(message=msg), 300)

    # -- Linkprüfung -------------------------------------------------------
    async def check_links(self, client: httpx.AsyncClient, urls: Sequence[str],
                          account: "Account | None") -> list[LinkInfo]:
        if account is not None and account.get("password"):
            try:
                return await self._check_api(client, urls, account)
            except (TemporaryError, AccountError) as exc:
                log.warning("Rapidgator API link check failed (%s), checking via the website", exc)
        sem = asyncio.Semaphore(3)

        async def one(url: str) -> LinkInfo:
            async with sem:
                return await self._check_web(client, url)

        return list(await asyncio.gather(*(one(u) for u in urls)))

    async def _check_api(self, client: httpx.AsyncClient, urls: Sequence[str], account: "Account") -> list[LinkInfo]:
        ids = {u: file_id(u) for u in urls}
        wanted = [f"{SITE}/file/{i}" for i in dict.fromkeys(i for i in ids.values() if i)]
        found: dict[str, dict] = {}
        for start in range(0, len(wanted), 25):
            data = await self._call(client, "file/check_link", account, url=",".join(wanted[start:start + 25]))
            for entry in data.get("items") or []:
                fid = file_id(str(entry.get("url") or ""))
                if fid:
                    found[fid] = entry
        out = []
        for url, fid in ids.items():
            entry = found.get(fid or "")
            if not fid:
                out.append(LinkInfo(url, Availability.UNKNOWN, message=_("Not a valid Rapidgator link")))
            elif entry is None:
                out.append(LinkInfo(url, Availability.UNKNOWN, message=_("No response from the API")))
            elif str(entry.get("status", "")).upper() == "ACCESS":
                out.append(LinkInfo(url, Availability.ONLINE, name=entry.get("filename") or None,
                                    size=to_int(entry.get("size"))))
            else:
                out.append(LinkInfo(url, Availability.OFFLINE, message=_("File deleted or not released")))
        return out

    async def _check_web(self, client: httpx.AsyncClient, url: str) -> LinkInfo:
        fid = file_id(url)
        if not fid:
            return LinkInfo(url, Availability.UNKNOWN, message=_("Not a valid Rapidgator link"))
        try:
            resp = await client.get(f"{SITE}/file/{fid}", timeout=30, follow_redirects=True,
                                    headers={"User-Agent": BROWSER_UA, "Cookie": "lang=en"})
        except httpx.HTTPError as exc:
            return LinkInfo(url, Availability.UNKNOWN, message=_("Check failed ({error})").format(error=type(exc).__name__))
        html = resp.text
        if resp.status_code == 404 or _PAGE_OFFLINE.search(html):
            return LinkInfo(url, Availability.OFFLINE, message=_("File no longer exists"))
        name_m = _PAGE_NAME.search(html)
        if resp.status_code != 200 or not name_m:
            return LinkInfo(url, Availability.UNKNOWN, message=_("Can only be checked to a limited extent without a Rapidgator account"))
        size_m = _PAGE_SIZE.search(html)
        return LinkInfo(url, Availability.ONLINE, name=unescape(name_m.group(1)).strip(),
                        size=parse_size(*size_m.groups()) if size_m else None)

    # -- Konto -------------------------------------------------------------
    async def account_info(self, client: httpx.AsyncClient, account: "Account") -> AccountInfo:
        data = await self._call(client, "user/info", account)
        user = data.get("user") or {}
        premium = bool(user.get("is_premium"))
        traffic = user.get("traffic") or {}
        info = AccountInfo(valid=True, premium=premium, expires=to_int(user.get("premium_end_time")) or None,
                           traffic_left=to_int(traffic.get("left")) if premium else None)
        if not premium:
            info.message = _("No active premium")
        return info

    # -- Download ------------------------------------------------------------
    async def resolve(self, client: httpx.AsyncClient, url: str, account: "Account | None") -> DirectDownload:
        if account is None:
            raise AccountRequiredError(_("Rapidgator: premium account or multi-hoster required"))
        fid = file_id(url)
        if not fid:
            raise FileOfflineError(_("Not a valid Rapidgator link"))
        try:
            data = await self._call(client, "file/download", account, file_id=fid)
        except FileOfflineError:
            # Rapidgator meldet 404 gelegentlich fälschlich – mit file/info gegenprüfen
            await self._call(client, "file/info", account, file_id=fid)
            raise TemporaryError(_("Rapidgator: download currently not possible"), 600) from None
        direct = str(data.get("download_url") or "")
        if not direct.startswith("http"):
            raise TemporaryError(_("Rapidgator: no download link received"), 300)
        delay = to_int(data.get("delay")) or 0
        if delay > 0:
            raise TemporaryError(_("Rapidgator: download possible in {seconds} s").format(seconds=delay), delay)
        # HTTPS nicht erzwingen – den Link so nehmen, wie die API ihn liefert
        return DirectDownload(url=direct, resumable=True, max_connections=1)
