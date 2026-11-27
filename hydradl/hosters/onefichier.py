"""1fichier (1fichier.com und Partnerdomains) – nur Premium, über die offizielle API.

Doku: https://api.1fichier.com/
* Konto = persönlicher API-Key (Bearer). ``download/get_token.cgi`` liefert für
  Kunden (Premium, Premium Light, GOLD, Access) einen 5 Minuten gültigen Direktlink.
* Höchstens 3 API-Anfragen pro Sekunde; wiederholte Fehler (401/403/404) führen zu
  einer Sperre von IP und Konto – deshalb gedrosselt und ohne blinde Wiederholungen.
* Linkprüfung über ``check_links.pl`` (bis zu 100 Links je Anfrage, ohne Konto);
  die API kennt nur Einzelabfragen.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime
from typing import TYPE_CHECKING, Any, Sequence
from zoneinfo import ZoneInfo

import httpx

from ..i18n import _, N_
from .base import (AccountError, AccountField, AccountInfo, AccountRequiredError, AccountUnavailableError,
                   API_UA, Availability, DirectDownload, FileOfflineError, HosterError, HosterPlugin, LinkInfo,
                   TemporaryError, fetch_json, to_int)

if TYPE_CHECKING:
    from ..core.accounts import Account

log = logging.getLogger(__name__)

SITE = "https://1fichier.com"
API = "https://api.1fichier.com/v1/"
SERVICE = "1fichier"
MIN_INTERVAL = 0.4  # Sekunden zwischen API-Anfragen (Limit: 3 pro Sekunde)

_DOMAINS = ("1fichier.com", "alterupload.com", "cjoint.net", "desfichiers.com", "desfichiers.net", "dfichiers.com",
            "megadl.fr", "mesfichiers.org", "piecejointe.net", "pjointe.com", "tenvoi.com", "dl4free.com")
_DOMAIN_RE = r"(?:1fichier\.com|alterupload\.com|cjoint\.net|desfichiers\.(?:com|net)|dfichiers\.com|megadl\.fr|" \
             r"mesfichiers\.org|piecejointe\.net|pjointe\.com|tenvoi\.com|dl4free\.com)"
# https://1fichier.com/?abcde12345  sowie die alte Form https://abcde12345.1fichier.com/
_ID_QUERY = re.compile(rf"^https?://(?:www\.)?{_DOMAIN_RE}/\?(?P<id>[a-z0-9]{{5,20}})(?:[&#/]|$)", re.I)
_ID_SUB = re.compile(rf"^https?://(?P<id>(?!www\.)[a-z0-9]{{5,20}})\.{_DOMAIN_RE}(?:[/?#]|$)", re.I)
_PARIS = ZoneInfo("Europe/Paris")


def file_id(url: str) -> str | None:
    url = url.strip()
    m = _ID_QUERY.match(url) or _ID_SUB.match(url)
    return m.group("id").lower() if m else None


class OneFichier(HosterPlugin):
    name = "1fichier.com"
    title = "1fichier"
    domains = _DOMAINS
    patterns = (_ID_QUERY.pattern, _ID_SUB.pattern)
    account_fields = (
        AccountField("username", N_("Email address (display only)")),
        AccountField("api_key", N_("API key"), secret=True),
    )
    account_hint = N_("Create the API key on 1fichier.com under “My account” → “Parameters” → “API key”. "
                      "Downloads via the API are only available with Premium, Premium Light, GOLD or Access.")
    requires_account = True
    max_parallel = 10
    check_batch_size = 100

    def __init__(self) -> None:
        self._lock: asyncio.Lock | None = None
        self._last_call = 0.0

    def normalize_url(self, url: str) -> str:
        fid = file_id(url)
        return f"{SITE}/?{fid}" if fid else url.strip()

    # -- API ---------------------------------------------------------------
    async def _api(self, client: httpx.AsyncClient, method: str, account: "Account",
                   payload: dict[str, Any] | None = None) -> dict:
        key = account.get("api_key").strip()
        if not key:
            raise AccountError(_("1fichier: enter the API key"))
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:  # Drosselung auf < 3 Anfragen pro Sekunde
            wait = self._last_call + MIN_INTERVAL - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                resp, data = await fetch_json(client, "POST", API + method, SERVICE, json=payload or {},
                                              headers={"Authorization": f"Bearer {key}"})
            finally:
                self._last_call = time.monotonic()
        if not isinstance(data, dict):
            raise TemporaryError(_("1fichier: unexpected response"), 300)
        if str(data.get("status", "")).upper() == "KO" or resp.status_code >= 400:
            raise self._error(resp.status_code, str(data.get("message") or ""))
        return data

    @staticmethod
    def _error(status: int, message: str) -> Exception:
        text = message.lower()
        if "flood detected" in text or "ip locked" in text or "user locked" in text:
            return AccountUnavailableError(_("1fichier: blocked because of too many requests ({reason})").format(reason=message), 900)
        if "locations allowed" in text:
            return AccountUnavailableError(_("1fichier: account is currently used from too many locations ({reason})").format(reason=message), 600)
        if "must be a customer" in text:
            return AccountError(_("1fichier: account has no active premium (required for the API)"))
        if "not authenticated" in text or "no such user" in text or "bad api key" in text or status == 401:
            return AccountError(_("1fichier: API key is invalid"))
        if "owner locked" in text:
            return AccountError(_("1fichier: account is blocked ({reason})").format(reason=message))
        if "password" in text:
            return HosterError(_("1fichier: file is password-protected (not supported)"))
        if "not found" in text:
            return FileOfflineError(_("File no longer exists"))
        if "not allowed" in text:
            return HosterError(_("1fichier: access restricted (private file or country/IP block)"))
        if status == 429:
            return TemporaryError(_("1fichier: too many requests – short pause"), 60)
        if status == 403:
            return AccountError(_("1fichier: access denied ({reason})").format(reason=message or "HTTP 403"))
        return TemporaryError(_("1fichier: {message}").format(message=message or f"HTTP {status}"), 300)

    # -- Linkprüfung -------------------------------------------------------
    async def check_links(self, client: httpx.AsyncClient, urls: Sequence[str],
                          account: "Account | None") -> list[LinkInfo]:
        ids = {u: file_id(u) for u in urls}
        codes = list(dict.fromkeys(i for i in ids.values() if i))
        lines: dict[str, list[str]] = {}
        for start in range(0, len(codes), 100):
            form = {"links[]": [f"{SITE}/?{c}" for c in codes[start:start + 100]]}
            try:
                resp = await client.post(f"{SITE}/check_links.pl", data=form, timeout=30,
                                         headers={"User-Agent": API_UA})
            except httpx.HTTPError as exc:
                return [LinkInfo(u, Availability.UNKNOWN, message=_("Check failed ({error})").format(error=type(exc).__name__))
                        for u in urls]
            if resp.status_code != 200:
                return [LinkInfo(u, Availability.UNKNOWN, message=_("Check failed (HTTP {status})").format(status=resp.status_code))
                        for u in urls]
            for line in resp.text.splitlines():
                parts = [p.strip() for p in line.split(";")]
                fid = file_id(parts[0]) if parts else None
                if fid:
                    lines[fid] = parts
        out = []
        for url, fid in ids.items():
            parts = lines.get(fid or "")
            if not fid:
                out.append(LinkInfo(url, Availability.UNKNOWN, message=_("Not a valid 1fichier link")))
            elif parts is None:
                out.append(LinkInfo(url, Availability.UNKNOWN, message=_("No response from 1fichier")))
            elif any(p.upper() in ("NOT FOUND", "BAD LINK") for p in parts[1:]):
                out.append(LinkInfo(url, Availability.OFFLINE, message=_("File no longer exists")))
            elif any(p.upper() == "PRIVATE" for p in parts[1:]):
                out.append(LinkInfo(url, Availability.ONLINE, message=_("Private or password-protected file")))
            else:
                name = parts[1] if len(parts) > 1 and parts[1] else None
                size = to_int(parts[2]) if len(parts) > 2 else None
                out.append(LinkInfo(url, Availability.ONLINE if name else Availability.UNKNOWN, name=name, size=size))
        return out

    # -- Konto -------------------------------------------------------------
    async def account_info(self, client: httpx.AsyncClient, account: "Account") -> AccountInfo:
        data = await self._api(client, "user/info.cgi", account)
        offer = to_int(data.get("offer")) or 0
        expires = self._parse_date(str(data.get("subscription_end") or ""))
        premium = offer > 0 and (expires is None or expires > time.time())
        info = AccountInfo(valid=True, premium=premium, expires=expires)
        if not premium:
            info.message = _("No active premium (required for downloads via the API)")
        return info

    @staticmethod
    def _parse_date(value: str) -> float | None:
        try:
            return datetime.strptime(value.strip(), "%Y-%m-%d %H:%M:%S").replace(tzinfo=_PARIS).timestamp()
        except ValueError:
            return None

    # -- Download ------------------------------------------------------------
    async def resolve(self, client: httpx.AsyncClient, url: str, account: "Account | None") -> DirectDownload:
        if account is None:
            raise AccountRequiredError(_("1fichier: premium account or multi-hoster required"))
        fid = file_id(url)
        if not fid:
            raise FileOfflineError(_("Not a valid 1fichier link"))
        data = await self._api(client, "download/get_token.cgi", account, {"url": f"{SITE}/?{fid}"})
        direct = str(data.get("url") or "")
        if not direct.startswith("http"):
            raise TemporaryError(_("1fichier: no download link received"), 300)
        return DirectDownload(url=direct, resumable=True, max_connections=1)
