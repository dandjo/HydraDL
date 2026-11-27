"""Schnittstelle für Hoster-Plugins.

Ein Plugin erkennt seine URLs, prüft Links (online, Name, Größe), liefert
Kontoinformationen und ermittelt für einen Link den direkten Download.
Den eigentlichen Datentransfer übernimmt die Engine (``core.http``).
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
#: User-Agent für offizielle APIs (allgemein, ohne persönliche Angaben)
API_UA = f"HydraDL/{__version__}"


# --- Fehler -----------------------------------------------------------------

class HosterError(Exception):
    """Basisklasse; die Nachricht ist übersetzbarer Text und wird so angezeigt."""


class FileOfflineError(HosterError):
    """Datei gelöscht oder existiert nicht – kein neuer Versuch."""


class AccountRequiredError(HosterError):
    """Für diesen Link wird ein (Premium-)Konto benötigt."""


class AccountError(HosterError):
    """Zugangsdaten ungültig, Konto gesperrt oder Premium abgelaufen."""


class TemporaryError(HosterError):
    """Vorübergehend – später erneut versuchen."""

    def __init__(self, message: str, retry_after: float = 60.0):
        super().__init__(message)
        self.retry_after = retry_after


class AccountUnavailableError(TemporaryError):
    """Konto vorübergehend nicht nutzbar (Limit, IP-Sperre …) – es wird für
    ``retry_after`` Sekunden pausiert, andere Wege werden versucht."""


class TrafficLimitError(AccountUnavailableError):
    """Traffic-/Downloadlimit des Kontos erreicht."""


class HostUnavailableError(TemporaryError):
    """Ein Multi-Hoster kann diesen Hoster gerade nicht laden (Wartung, Tageslimit,
    nicht unterstützt). Er wird dafür ``retry_after`` Sekunden übergangen."""


class PreparingError(TemporaryError):
    """Der Dienst bereitet die Datei noch vor (z. B. Download auf seinen Server);
    später erneut nachfragen, zählt nicht als Fehlversuch."""


# --- Datentypen ---------------------------------------------------------------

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
    expires: float | None = None  # Unix-Zeit
    traffic_left: int | None = None  # Bytes, None = unbekannt/unbegrenzt
    message: str = ""


@dataclass(frozen=True)
class AccountField:
    key: str  # z. B. "api_key", "username", "password"
    label: str
    secret: bool = False


# --- Plugin -------------------------------------------------------------------

class HosterPlugin(ABC):
    #: eindeutiger Name, zugleich Konto-Zuordnung, z. B. "ddownload.com"
    name: ClassVar[str]
    #: Anzeigename, z. B. "DDownload" (leer = ``name``)
    title: ClassVar[str] = ""
    #: Domains des Hosters (für den Abgleich mit Multi-Hostern)
    domains: ClassVar[Sequence[str]] = ()
    #: Hinweis im Dialog „Konto hinzufügen“
    account_hint: ClassVar[str] = ""
    #: Auffang-Plugin für beliebige Links (direkte HTTP-Downloads)
    generic: ClassVar[bool] = False
    #: Multi-Hoster (Debrid-Dienst): lädt Links anderer Hoster über das eigene Konto
    multi_hoster: ClassVar[bool] = False
    #: reguläre Ausdrücke für unterstützte URLs (case-insensitive)
    patterns: ClassVar[Sequence[str]] = ()
    #: Felder, die ein Konto dieses Hosters braucht (leer = keine Konten)
    account_fields: ClassVar[Sequence[AccountField]] = ()
    #: Ohne Konto keine Downloads (z. B. weil Free-Modus Captchas bräuchte)
    requires_account: ClassVar[bool] = False
    #: gleichzeitige Downloads je Hoster (None = nur das globale Limit)
    max_parallel: ClassVar[int | None] = None
    #: so viele Links prüft check_links auf einmal
    check_batch_size: ClassVar[int] = 50
    #: Anmeldung im Browserfenster (z. B. wegen Captcha beim Login): Login-Seite,
    #: Cookie-Domain und das Cookie, das eine erfolgreiche Anmeldung anzeigt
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
        """Kanonische Form (z. B. für Duplikaterkennung)."""
        return url.strip()

    async def check_links(self, client: httpx.AsyncClient, urls: Sequence[str],
                          account: "Account | None") -> list[LinkInfo]:
        """Standard: kein Check möglich. Plugins überschreiben das."""
        return [LinkInfo(u, Availability.UNKNOWN) for u in urls]

    async def account_info(self, client: httpx.AsyncClient, account: "Account") -> AccountInfo:
        return AccountInfo(valid=True)

    async def aclose(self) -> None:
        """Eigene Verbindungen/Sitzungen schließen (beim Beenden)."""

    @abstractmethod
    async def resolve(self, client: httpx.AsyncClient, url: str,
                      account: "Account | None") -> DirectDownload:
        """Ermittelt den direkten Download (wirft HosterError-Unterklassen)."""


class MultiHosterPlugin(HosterPlugin):
    """Debrid-Dienst: lädt Links anderer Hoster. Erkennt selbst keine URLs; die
    Engine fragt anhand der unterstützten Domains, ob er einen Link übernehmen kann."""

    multi_hoster = True
    requires_account = True
    #: so lange gilt die abgerufene Hosterliste (Sekunden)
    hosts_ttl: ClassVar[float] = 6 * 3600
    #: nach einem Fehler beim Abruf der Liste so lange warten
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
        """Abruf fehlgeschlagen: alte Liste behalten, in ``hosts_retry`` Sekunden erneut."""
        old = self.cached_hosts(account)
        self._hosts[account.id] = (time.time() - self.hosts_ttl + self.hosts_retry, old)

    async def refresh_hosts(self, client: httpx.AsyncClient, account: "Account") -> frozenset[str]:
        return self.set_hosts(account, await self.fetch_hosts(client, account))

    @abstractmethod
    async def fetch_hosts(self, client: httpx.AsyncClient, account: "Account") -> Iterable[str]:
        """Domains, die der Dienst mit diesem Konto herunterladen kann."""

    async def check_links(self, client: httpx.AsyncClient, urls: Sequence[str],
                          account: "Account | None") -> list[LinkInfo]:
        return [LinkInfo(u, Availability.UNKNOWN, message=_("Will be downloaded via {service}").format(service=self.display_name()))
                for u in urls]


# --- Hilfsfunktionen -----------------------------------------------------------

def normalize_domain(value: str) -> str:
    """„HTTPS://www.Example.com/“ → „example.com“."""
    value = str(value or "").strip().lower()
    if "://" in value:
        value = urlsplit(value).hostname or ""
    value = value.split("/")[0].rstrip(".")
    return value[4:] if value.startswith("www.") else value


def domain_candidates(url: str, extra: Sequence[str] = ()) -> list[str]:
    """Host eines Links und seine übergeordneten Domains (a.b.example.com →
    a.b.example.com, b.example.com, example.com) plus ``extra``."""
    host = normalize_domain(urlsplit(url.strip()).hostname or "")
    if not host or ":" in host or re.fullmatch(r"[\d.]+", host):
        out = [host] if host else []  # IP-Adresse: nicht zerlegen
    else:
        labels = host.split(".")
        out = [".".join(labels[i:]) for i in range(max(1, len(labels) - 1))]
    out += [normalize_domain(d) for d in extra]
    return [d for d in dict.fromkeys(out) if d]


async def fetch_json(client: httpx.AsyncClient, method: str, url: str, service: str,
                     **kwargs: Any) -> tuple[httpx.Response, Any]:
    """API-Aufruf mit einheitlicher Behandlung von Netz- und Serverfehlern.

    Gibt Antwort und gelesenes JSON zurück; die Auswertung (Fehlercodes im JSON)
    übernimmt das Plugin. Ohne lesbares JSON wird ein ``TemporaryError`` geworfen.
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
