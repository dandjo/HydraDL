"""Interface for hoster plugins.

A plugin recognizes its URLs, checks links (online, name, size), provides
account information and determines the direct download for a link.
The engine (``core.http``) handles the actual data transfer.
"""

from __future__ import annotations

import enum
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar, Iterable, Sequence
from urllib.parse import urlsplit

import httpx

from .. import __version__
from ..i18n import _

if TYPE_CHECKING:
    from ..core.accounts import Account

BROWSER_UA = "Mozilla/5.0 (X11; Linux x86_64; rv:145.0) Gecko/20100101 Firefox/145.0"
#: User-Agent for official APIs (generic, no personal details)
API_UA = f"HydraDL/{__version__}"


# --- Errors -----------------------------------------------------------------

class HosterError(Exception):
    """Base class; the message is translatable text and is displayed as is."""


class FileOfflineError(HosterError):
    """File deleted or does not exist – no retry."""


class AccountRequiredError(HosterError):
    """A (premium) account is required for this link."""


class AccountError(HosterError):
    """Credentials invalid, account blocked or premium expired."""


class TemporaryError(HosterError):
    """Temporary – try again later."""

    def __init__(self, message: str, retry_after: float = 60.0):
        super().__init__(message)
        self.retry_after = retry_after


class AccountUnavailableError(TemporaryError):
    """Account temporarily unusable (limit, IP ban …) – it is paused for
    ``retry_after`` seconds and other routes are tried."""


class TrafficLimitError(AccountUnavailableError):
    """Account traffic/download limit reached."""


class HostUnavailableError(TemporaryError):
    """A multi-hoster cannot currently load this hoster (maintenance, daily limit,
    unsupported). It is skipped for it for ``retry_after`` seconds."""


class PreparingError(TemporaryError):
    """The service is still preparing the file (e.g. downloading it to its server);
    ask again later, does not count as a failed attempt."""


# --- Data types ---------------------------------------------------------------

class Availability(str, enum.Enum):
    ONLINE = "online"
    OFFLINE = "offline"
    UNKNOWN = "unknown"


@dataclass
class LinkInfo:
    url: str
    availability: Availability
    name: str | None = None
    size: int | None = None
    message: str = ""


@dataclass
class DirectDownload:
    url: str
    name: str | None = None
    size: int | None = None
    headers: dict[str, str] = field(default_factory=dict)
    cookies: dict[str, str] = field(default_factory=dict)
    resumable: bool = True
    max_connections: int = 1


@dataclass
class AccountInfo:
    valid: bool
    premium: bool = False
    expires: float | None = None  # Unix time
    traffic_left: int | None = None  # bytes, None = unknown/unlimited
    message: str = ""


@dataclass(frozen=True)
class AccountField:
    key: str  # e.g. "api_key", "username", "password"
    label: str
    secret: bool = False


# --- Plugin -------------------------------------------------------------------

class HosterPlugin(ABC):
    #: unique name, also the account assignment, e.g. "ddownload.com"
    name: ClassVar[str]
    #: display name, e.g. "DDownload" (empty = ``name``)
    title: ClassVar[str] = ""
    #: domains of the hoster (for matching against multi-hosters)
    domains: ClassVar[Sequence[str]] = ()
    #: hint in the "Add account" dialog
    account_hint: ClassVar[str] = ""
    #: catch-all plugin for arbitrary links (direct HTTP downloads)
    generic: ClassVar[bool] = False
    #: multi-hoster (debrid service): loads links of other hosters through its own account
    multi_hoster: ClassVar[bool] = False
    #: regular expressions for supported URLs (case-insensitive)
    patterns: ClassVar[Sequence[str]] = ()
    #: fields an account of this hoster needs (empty = no accounts)
    account_fields: ClassVar[Sequence[AccountField]] = ()
    #: no downloads without an account (e.g. because free mode would need captchas)
    requires_account: ClassVar[bool] = False
    #: concurrent downloads per hoster (None = only the global limit)
    max_parallel: ClassVar[int | None] = None
    #: number of links check_links checks at once
    check_batch_size: ClassVar[int] = 50
    #: sign-in in a browser window (e.g. because of a login captcha): login page,
    #: cookie domain and the cookie that indicates a successful sign-in
    login_url: ClassVar[str | None] = None
    login_domain: ClassVar[str] = ""
    login_cookie: ClassVar[str] = ""

    _compiled: ClassVar[list[re.Pattern[str]] | None] = None

    @classmethod
    def matches(cls, url: str) -> bool:
        if cls._compiled is None or cls.__dict__.get("_compiled") is None:
            cls._compiled = [re.compile(p, re.IGNORECASE) for p in cls.patterns]
        return any(p.search(url) for p in cls._compiled)

    @classmethod
    def display_name(cls) -> str:
        return _(cls.title) if cls.title else cls.name

    def normalize_url(self, url: str) -> str:
        """Canonical form (e.g. for duplicate detection)."""
        return url.strip()

    async def check_links(self, client: httpx.AsyncClient, urls: Sequence[str],
                          account: "Account | None") -> list[LinkInfo]:
        """Default: no check possible. Plugins override this."""
        return [LinkInfo(u, Availability.UNKNOWN) for u in urls]

    async def account_info(self, client: httpx.AsyncClient, account: "Account") -> AccountInfo:
        return AccountInfo(valid=True)

    async def aclose(self) -> None:
        """Close own connections/sessions (on shutdown)."""

    @abstractmethod
    async def resolve(self, client: httpx.AsyncClient, url: str,
                      account: "Account | None") -> DirectDownload:
        """Determines the direct download (raises HosterError subclasses)."""


class MultiHosterPlugin(HosterPlugin):
    """Debrid service: loads links of other hosters. Recognizes no URLs itself; the
    engine asks, based on the supported domains, whether it can take over a link."""

    multi_hoster = True
    requires_account = True
    #: how long the fetched hoster list is valid (seconds)
    hosts_ttl: ClassVar[float] = 6 * 3600
    #: how long to wait after a failure fetching the list
    hosts_retry: ClassVar[float] = 600

    def __init__(self) -> None:
        self._hosts: dict[str, tuple[float, frozenset[str]]] = {}

    def cached_hosts(self, account: "Account") -> frozenset[str]:
        entry = self._hosts.get(account.id)
        return entry[1] if entry else frozenset()

    def hosts_stale(self, account: "Account", now: float | None = None) -> bool:
        entry = self._hosts.get(account.id)
        return entry is None or (now or time.time()) - entry[0] >= self.hosts_ttl

    def set_hosts(self, account: "Account", hosts: Iterable[str]) -> frozenset[str]:
        found = frozenset(d for d in (normalize_domain(h) for h in hosts) if d)
        self._hosts[account.id] = (time.time(), found)
        return found

    def hosts_failed(self, account: "Account") -> None:
        """Fetch failed: keep the old list, try again in ``hosts_retry`` seconds."""
        old = self.cached_hosts(account)
        self._hosts[account.id] = (time.time() - self.hosts_ttl + self.hosts_retry, old)

    async def refresh_hosts(self, client: httpx.AsyncClient, account: "Account") -> frozenset[str]:
        return self.set_hosts(account, await self.fetch_hosts(client, account))

    @abstractmethod
    async def fetch_hosts(self, client: httpx.AsyncClient, account: "Account") -> Iterable[str]:
        """Domains the service can download with this account."""

    async def check_links(self, client: httpx.AsyncClient, urls: Sequence[str],
                          account: "Account | None") -> list[LinkInfo]:
        return [LinkInfo(u, Availability.UNKNOWN, message=_("Will be downloaded via {service}").format(service=self.display_name()))
                for u in urls]


# --- Helpers -----------------------------------------------------------

def normalize_domain(value: str) -> str:
    """"HTTPS://www.Example.com/" → "example.com"."""
    value = str(value or "").strip().lower()
    if "://" in value:
        value = urlsplit(value).hostname or ""
    value = value.split("/")[0].rstrip(".")
    return value[4:] if value.startswith("www.") else value


def domain_candidates(url: str, extra: Sequence[str] = ()) -> list[str]:
    """Host of a link and its parent domains (a.b.example.com →
    a.b.example.com, b.example.com, example.com) plus ``extra``."""
    host = normalize_domain(urlsplit(url.strip()).hostname or "")
    if not host or ":" in host or re.fullmatch(r"[\d.]+", host):
        out = [host] if host else []  # IP address: do not split
    else:
        labels = host.split(".")
        out = [".".join(labels[i:]) for i in range(max(1, len(labels) - 1))]
    out += [normalize_domain(d) for d in extra]
    return [d for d in dict.fromkeys(out) if d]


async def fetch_json(client: httpx.AsyncClient, method: str, url: str, service: str,
                     **kwargs: Any) -> tuple[httpx.Response, Any]:
    """API call with uniform handling of network and server errors.

    Returns the response and the parsed JSON; evaluating it (error codes in the JSON)
    is left to the plugin. Without readable JSON a ``TemporaryError`` is raised.
    """
    kwargs.setdefault("timeout", 30)
    kwargs["headers"] = {"User-Agent": API_UA, "Accept": "application/json", **kwargs.get("headers", {})}
    try:
        resp = await client.request(method, url, **kwargs)
    except httpx.HTTPError as exc:
        raise TemporaryError(_("{service} is unreachable ({error})").format(service=service, error=type(exc).__name__), 60) from exc
    try:
        data = resp.json()
    except ValueError:
        data = None
    if data is None:
        if resp.status_code == 429:
            raise TemporaryError(_("{service}: too many requests – pausing briefly").format(service=service), 60)
        if resp.status_code >= 500:
            raise TemporaryError(_("{service}: server error (HTTP {code})").format(service=service, code=resp.status_code), 300)
        raise TemporaryError(_("{service}: unexpected response (HTTP {code})").format(service=service, code=resp.status_code), 300)
    return resp, data


def to_int(value: Any) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None
