"""DDownload (ddownload.com, formerly ddl.to) – premium only, no captchas.

* Link check and account status via the official API (api-v2.ddownload.com) if a
  personal API key is stored; otherwise via the file pages.
* Downloads via the website session (cookie ``xfss``). The login is protected by a
  Cloudflare Turnstile captcha, so the user signs in once in HydraDL's login
  window; the cookies are stored in the keyring.
* The API has no direct-link function (DDownload deliberately does not offer one).
* Premium: 1 connection per file, up to 10 downloads, resume ok.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import datetime
from html import unescape
from typing import TYPE_CHECKING, ClassVar, Sequence
from urllib.parse import urljoin, urlsplit

import httpx

from ..i18n import _, N_
from .base import (AccountError, AccountField, AccountInfo, AccountRequiredError, Availability, BROWSER_UA,
                   DirectDownload, FileOfflineError, HosterPlugin, LinkInfo, TemporaryError,
                   TrafficLimitError)

if TYPE_CHECKING:
    from ..core.accounts import Account

log = logging.getLogger(__name__)

SITE = "https://ddownload.com"
API = "https://api-v2.ddownload.com/api/"
MAIN_HOSTS = {"ddownload.com", "www.ddownload.com", "ddl.to", "www.ddl.to"}

_ID = re.compile(r"^https?://(?:www\.)?(?:ddownload\.com|ddl\.to)/(?:d/)?(?P<id>[A-Za-z0-9]{12})(?:[/?#.]|$)", re.I)

_OFFLINE = re.compile(r">\s*File (?:Not Found|Deleted)\s*<|banned by copyright|file was (?:removed|deleted)", re.I)
_LOGGED_IN = re.compile(r"""href\s*=\s*["'][^"']*(?:[?&]op=logout|/logout["'])""", re.I)
_MAINTENANCE = re.compile(r"server is in maintenance mode", re.I)
_NEED_EMAIL = re.compile(r"Please enter your e-?mail", re.I)
_LIMIT = re.compile(r"You have reached the (?:download[- ]limit|traffic limit)|traffic (?:is )?(?:exceeded|limit)|"
                    r"not enough traffic", re.I)
_PREMIUM_ONLY = re.compile(r"available for Premium Users only|premium (?:users|members) only", re.I)
_CAPTCHA = re.compile(r"cf-turnstile|g-recaptcha|h-captcha|name=[\"']code[\"']|captcha_code", re.I)
_NAME_PATTERNS = [
    re.compile(r'class="dk-dl-name"[^>]*>\s*([^<]+?)\s*<', re.I),  # current layout (2026)
    re.compile(r'class="file-info-name"[^>]*>\s*([^<]+?)\s*<', re.I),
    re.compile(r'<div class="name position-relative">\s*<h4>([^<>"]+)</h4>', re.I),
    re.compile(r'>File\s*:\s*<font[^>]*>([^<>"]+)<', re.I),
]
_SIZE = re.compile(r'class="(?:dk-dl-size|file-size)"[^>]*>\s*\(?([\d.,]+)\s*([KMGT]?i?B|bytes?)', re.I)
_DIRECT = re.compile(
    r"""https?://(?!(?:www\.)?(?:ddownload\.com|ddl\.to)[/:"'])[\w.-]+(?::\d+)?/(?:d|dl|files|cgi-bin/dl\.cgi)/"""
    r"""[^"'<>\s]+""", re.I)
_FORM = re.compile(r"<form\b[^>]*>.*?</form>", re.I | re.S)
_INPUT = re.compile(r"<input\b[^>]*>", re.I)
_ATTR = re.compile(r"""(\w[\w-]*)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""")
_TRAFFIC = re.compile(r'id="trafficValue"[^>]*>\s*(-?\d+)\s*<', re.I)
_ACTIVE_UNTIL = re.compile(r"Active until\s+([^<]+?\d{4})\s*<", re.I)
_ULTIMATE = re.compile(r"ma-ultimate-pill[^>]*>\s*Ultimate\s*<", re.I)

_UNITS = {"b": 1, "byte": 1, "bytes": 1, "kb": 1024, "kib": 1024, "mb": 1024 ** 2, "mib": 1024 ** 2,
          "gb": 1024 ** 3, "gib": 1024 ** 3, "tb": 1024 ** 4, "tib": 1024 ** 4}


def file_id(url: str) -> str | None:
    m = _ID.match(url.strip())
    return m.group("id").lower() if m else None


def parse_size(number: str, unit: str) -> int | None:
    try:
        value = float(number.replace(",", "."))
    except ValueError:
        return None
    factor = _UNITS.get(unit.lower())
    return int(value * factor) if factor else None


def _inputs(form_html: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for tag in _INPUT.findall(form_html):
        attrs = {m.group(1).lower(): unescape(m.group(2) or m.group(3) or m.group(4) or "")
                 for m in _ATTR.finditer(tag)}
        if attrs.get("name") and attrs.get("type", "text").lower() not in ("submit", "button", "image"):
            out[attrs["name"]] = attrs.get("value", "")
    return out


class DDownload(HosterPlugin):
    name = "ddownload.com"
    title = "DDownload"
    domains = ("ddownload.com", "ddl.to")
    account_hint = N_("After “OK” the DDownload login page opens. You sign in there – "
                      "HydraDL only takes over the session, not your password.")
    patterns = (_ID.pattern,)
    account_fields = (
        AccountField("username", N_("Username (display only)")),
        AccountField("api_key", N_("API key (optional)"), secret=True),
    )
    requires_account = True
    max_parallel = 10
    check_batch_size = 50

    # Browser login (the user solves the Turnstile captcha in the login window)
    login_url: ClassVar[str] = SITE + "/login"
    login_domain: ClassVar[str] = "ddownload.com"
    login_cookie: ClassVar[str] = "xfss"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._sessions: dict[str, tuple[str, httpx.AsyncClient]] = {}
        self._transport = transport  # for tests only

    # ------------------------------------------------------------------
    def normalize_url(self, url: str) -> str:
        fid = file_id(url)
        return f"{SITE}/{fid}" if fid else url.strip()

    async def aclose(self) -> None:
        for _sig, client in self._sessions.values():
            await client.aclose()
        self._sessions.clear()

    # -- Session ---------------------------------------------------------
    @staticmethod
    def _cookies(account: "Account") -> dict[str, str]:
        try:
            data = json.loads(account.get("cookies") or "{}")
        except ValueError:
            return {}
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}

    def _user_agent(self, account: "Account") -> str:
        return account.fields.get("user_agent") or BROWSER_UA

    def _session(self, account: "Account") -> httpx.AsyncClient:
        cookies = self._cookies(account)
        if not cookies.get(self.login_cookie):
            raise AccountError(_("Not signed in – click “Sign In” under Accounts"))
        sig = json.dumps([cookies, self._user_agent(account)], sort_keys=True)
        cached = self._sessions.get(account.id)
        if cached and cached[0] == sig:
            return cached[1]
        if cached:
            asyncio.get_running_loop().create_task(cached[1].aclose())
        jar = httpx.Cookies()
        for key, value in cookies.items():
            jar.set(key, value, domain=self.login_domain)
        client = httpx.AsyncClient(
            cookies=jar, follow_redirects=False, timeout=httpx.Timeout(30.0), transport=self._transport,
            headers={"User-Agent": self._user_agent(account), "Accept-Language": "en-US,en;q=0.8"})
        self._sessions[account.id] = (sig, client)
        return client

    def _remember_cookies(self, account: "Account", client: httpx.AsyncClient) -> None:
        """Adopt session cookies renewed by the server into the account."""
        current = self._cookies(account)
        updated = dict(current)
        for cookie in client.cookies.jar:
            if cookie.domain.lstrip(".").endswith(self.login_domain) and cookie.value:
                updated[cookie.name] = cookie.value
        if updated != current:
            account.secrets["cookies"] = json.dumps(updated)
            sig = json.dumps([updated, self._user_agent(account)], sort_keys=True)
            self._sessions[account.id] = (sig, client)

    async def _get(self, client: httpx.AsyncClient, url: str, **kw) -> httpx.Response:
        try:
            return await client.get(url, **kw)
        except httpx.HTTPError as exc:
            raise TemporaryError(_("DDownload is unreachable ({error})").format(error=type(exc).__name__), 60) from exc

    # -- API -------------------------------------------------------------
    async def _api(self, client: httpx.AsyncClient, method: str, key: str, **params) -> dict:
        try:
            resp = await client.get(API + method, params={"key": key, **params}, timeout=30)
        except httpx.HTTPError as exc:
            raise TemporaryError(_("DDownload API is unreachable ({error})").format(error=type(exc).__name__), 60) from exc
        if resp.status_code >= 500:
            raise TemporaryError(_("DDownload API: server error (HTTP {status})").format(status=resp.status_code), 120)
        try:
            data = resp.json()
        except ValueError as exc:
            raise TemporaryError(_("DDownload API: unreadable response"), 120) from exc
        status, msg = data.get("status"), str(data.get("msg", ""))
        if status != 200:
            if "key" in msg.lower():
                raise AccountError(_("DDownload: API key is invalid"))
            raise TemporaryError(_("DDownload API: {message}").format(message=msg or status), 120)
        return data

    # -- Link check --------------------------------------------------------
    async def check_links(self, client: httpx.AsyncClient, urls: Sequence[str],
                          account: "Account | None") -> list[LinkInfo]:
        key = account.get("api_key") if account else ""
        if key:
            try:
                return await self._check_api(client, urls, key)
            except (TemporaryError, AccountError) as exc:
                log.warning("API link check failed (%s), checking via the website", exc)
        sem = asyncio.Semaphore(4)

        async def one(url: str) -> LinkInfo:
            async with sem:
                return await self._check_web(client, url)

        return list(await asyncio.gather(*(one(u) for u in urls)))

    async def _check_api(self, client: httpx.AsyncClient, urls: Sequence[str], key: str) -> list[LinkInfo]:
        ids = {u: file_id(u) for u in urls}
        codes = sorted({i for i in ids.values() if i})
        found: dict[str, dict] = {}
        for start in range(0, len(codes), 50):
            data = await self._api(client, "file/info", key, file_code=",".join(codes[start:start + 50]))
            result = data.get("result") or []
            if isinstance(result, dict):
                result = [result]
            for entry in result:
                code = str(entry.get("filecode") or entry.get("file_code") or "").lower()
                if code:
                    found[code] = entry
        out = []
        for url, fid in ids.items():
            entry = found.get(fid or "")
            if not fid:
                out.append(LinkInfo(url, Availability.UNKNOWN, message=_("Not a valid DDownload link")))
            elif entry is None:
                out.append(LinkInfo(url, Availability.UNKNOWN, message=_("No response from the API")))
            elif entry.get("status") != 200:
                out.append(LinkInfo(url, Availability.OFFLINE, message=_("File no longer exists")))
            else:
                size = entry.get("size")
                out.append(LinkInfo(url, Availability.ONLINE, name=entry.get("name") or None,
                                    size=int(size) if str(size or "").isdigit() else None))
        return out

    async def _check_web(self, client: httpx.AsyncClient, url: str) -> LinkInfo:
        fid = file_id(url)
        if not fid:
            return LinkInfo(url, Availability.UNKNOWN, message=_("Not a valid DDownload link"))
        try:
            resp = await client.get(f"{SITE}/{fid}", timeout=30)
        except httpx.HTTPError as exc:
            return LinkInfo(url, Availability.UNKNOWN, message=_("Check failed ({error})").format(error=type(exc).__name__))
        html = resp.text
        if resp.status_code == 404 or _OFFLINE.search(html):
            return LinkInfo(url, Availability.OFFLINE, message=_("File no longer exists"))
        if resp.status_code != 200:
            return LinkInfo(url, Availability.UNKNOWN, message=f"HTTP {resp.status_code}")
        name = next((unescape(m.group(1)).strip() for p in _NAME_PATTERNS if (m := p.search(html))), None)
        size_m = _SIZE.search(html)
        size = parse_size(*size_m.groups()) if size_m else None
        return LinkInfo(url, Availability.ONLINE if name else Availability.UNKNOWN, name=name, size=size,
                        message="" if name else _("File name not found"))

    # -- Account -------------------------------------------------------------
    async def account_info(self, client: httpx.AsyncClient, account: "Account") -> AccountInfo:
        info = AccountInfo(valid=True)
        notes: list[str] = []
        key = account.get("api_key")
        if key:
            data = await self._api(client, "account/info", key)
            result = data.get("result") or {}
            info.expires = self._parse_expire(str(result.get("premium_expire") or ""))
            info.premium = bool(info.expires and info.expires > time.time())

        cookies = self._cookies(account)
        if not cookies.get(self.login_cookie):
            info.valid = False
            info.message = _("Not signed in – click “Sign In”")
            return info

        session = self._session(account)
        resp = await self._get(session, SITE + "/?op=my_account")
        for _attempt in range(3):  # follow redirects within the website
            if not resp.is_redirect:
                break
            resp = await self._get(session, urljoin(str(resp.url), resp.headers.get("location", "/")))
        html = resp.text
        if not _LOGGED_IN.search(html):
            info.valid = False
            info.message = _("Session expired – please sign in again")
            return info
        if _NEED_EMAIL.search(html):
            info.valid = False
            info.message = _("The DDownload account has no email address (ddownload.com/?op=my_account)")
            return info
        self._remember_cookies(account, session)
        if not key:
            until = _ACTIVE_UNTIL.search(html)
            if until:
                info.expires = self._parse_expire(until.group(1))
            info.premium = bool(_ULTIMATE.search(html)) or bool(info.expires and info.expires > time.time())
            if not info.premium and not until:
                info.premium = True  # status not detectable; the download will show it
                notes.append(_("Premium status not detectable – add an API key for details"))
        traffic = _TRAFFIC.search(html)
        if traffic:
            # like pyLoad: value/1000 GiB, to match the display in the DDownload dashboard
            info.traffic_left = max(0, int(int(traffic.group(1)) / 1000 * 1024 ** 3))
        if not info.premium:
            notes.append(_("No active premium"))
        info.message = "; ".join(notes)
        return info

    @staticmethod
    def _parse_expire(value: str) -> float | None:
        value = value.strip()
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d %B %Y", "%B %d %Y", "%d %b %Y"):
            try:
                return datetime.strptime(value, fmt).timestamp()
            except ValueError:
                continue
        return None

    # -- Download ------------------------------------------------------------
    async def resolve(self, client: httpx.AsyncClient, url: str, account: "Account | None") -> DirectDownload:
        if account is None:
            raise AccountRequiredError(_("DDownload: premium account required (Accounts → Add Account)"))
        session = self._session(account)
        page_url = self.normalize_url(url)
        resp = await self._get(session, page_url)
        try:
            for _attempt in range(4):
                direct = self._direct_redirect(resp)
                if direct:
                    return self._result(direct, page_url, account)
                if not resp.is_redirect:
                    break
                resp = await self._get(session, urljoin(str(resp.url), resp.headers["location"]))
            html = resp.text
            self._check_page(html, resp.status_code)
            form = self._premium_form(html)
            if form is not None:
                action, data = form
                try:
                    resp = await session.post(urljoin(str(resp.url), action or page_url), data=data,
                                              headers={"Referer": page_url})
                except httpx.HTTPError as exc:
                    raise TemporaryError(_("DDownload is unreachable ({error})").format(error=type(exc).__name__), 60) from exc
                direct = self._direct_redirect(resp) or self._direct_in_html(resp.text)
                if direct:
                    return self._result(direct, page_url, account)
                self._check_page(resp.text, resp.status_code)
            direct = self._direct_in_html(html)
            if direct:
                return self._result(direct, page_url, account)
        finally:
            self._remember_cookies(account, session)
        raise TemporaryError(_("DDownload: download link not found (page layout changed?)"), 300)

    def _result(self, direct: str, page_url: str, account: "Account") -> DirectDownload:
        return DirectDownload(url=direct, headers={"User-Agent": self._user_agent(account), "Referer": page_url},
                              resumable=True, max_connections=1)

    @staticmethod
    def _direct_redirect(resp: httpx.Response) -> str | None:
        if not resp.is_redirect:
            return None
        location = urljoin(str(resp.url), resp.headers.get("location", ""))
        host = (urlsplit(location).hostname or "").lower()
        return location if host and host not in MAIN_HOSTS else None

    @staticmethod
    def _direct_in_html(html: str) -> str | None:
        m = _DIRECT.search(html)
        return unescape(m.group(0)) if m else None

    def _check_page(self, html: str, status: int) -> None:
        if status == 404 or _OFFLINE.search(html):
            raise FileOfflineError(_("File no longer exists"))
        if _MAINTENANCE.search(html):
            raise TemporaryError(_("DDownload server is in maintenance mode"), 900)
        if status in (500, 502, 503, 504):
            raise TemporaryError(_("DDownload: server error (HTTP {status})").format(status=status), 120)
        if _NEED_EMAIL.search(html):
            raise AccountError(_("The DDownload account has no email address"))
        if _LIMIT.search(html):
            raise TrafficLimitError(_("DDownload: traffic/download limit reached"), 3600)
        if not _LOGGED_IN.search(html):
            raise AccountError(_("Session expired – sign in again under Accounts"))
        if _PREMIUM_ONLY.search(html):
            raise AccountError(_("Account has no active premium"))

    @staticmethod
    def _premium_form(html: str) -> tuple[str, dict[str, str]] | None:
        for form in _FORM.findall(html):
            data = _inputs(form)
            if data.get("op") != "download2":
                continue
            if _CAPTCHA.search(form) or ("method_free" in data and "method_premium" not in data):
                # free form with captcha/wait time: the account is no longer premium
                raise AccountError(_("Account has no active premium (free downloads with captcha are not supported)"))
            data.pop("method_free", None)
            data.setdefault("method_premium", "1")
            if "adblock_detected" in data:
                data["adblock_detected"] = "0"
            action_m = re.search(r"""<form\b[^>]*\baction\s*=\s*["']([^"']*)["']""", form, re.I)
            return (unescape(action_m.group(1)) if action_m else "", data)
        return None
