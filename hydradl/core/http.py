"""HTTP-Transfer: lädt einen DirectDownload in eine .part-Datei (mit Resume)."""

from __future__ import annotations

import asyncio
import os
import re
import time
import unicodedata
from email.message import Message
from pathlib import Path
from typing import Callable
from urllib.parse import unquote, urlsplit

import httpx

from ..i18n import _
from ..hosters.base import BROWSER_UA, DirectDownload, FileOfflineError, HosterError, TemporaryError

PART_SUFFIX = ".part"


def make_client(**kwargs) -> httpx.AsyncClient:
    """Gemeinsamer Client für Plugins und Downloads."""
    timeout = httpx.Timeout(connect=20.0, read=60.0, write=60.0, pool=None)
    limits = httpx.Limits(max_connections=None, max_keepalive_connections=20)
    return httpx.AsyncClient(timeout=timeout, limits=limits, follow_redirects=True,
                             headers={"User-Agent": BROWSER_UA}, **kwargs)


# --- Dateinamen ------------------------------------------------------------

_BAD_CHARS = re.compile(r'[\x00-\x1f\x7f/\\]')


def sanitize_filename(name: str, fallback: str = "download") -> str:
    """Macht aus einem (untrusted) Namen einen sicheren Dateinamen ohne Pfadanteile."""
    name = unicodedata.normalize("NFC", name or "")
    name = _BAD_CHARS.sub("_", name).strip().strip(".").strip()
    if not name:
        name = fallback
    # Linux: max. 255 Byte; Platz für ".part" lassen, Endung möglichst erhalten
    limit = 255 - len(PART_SUFFIX.encode())
    if len(name.encode("utf-8")) > limit:
        stem, dot, ext = name.rpartition(".")
        if not dot or len(ext) > 16:
            stem, ext = name, ""
        ext_bytes = (("." + ext) if ext else "").encode("utf-8")
        stem_bytes = stem.encode("utf-8")[: limit - len(ext_bytes)]
        name = stem_bytes.decode("utf-8", "ignore") + ext_bytes.decode("utf-8")
    return name


def filename_from_url(url: str) -> str:
    path = urlsplit(url).path
    return unquote(path.rsplit("/", 1)[-1]) if path else ""


def filename_from_disposition(header: str | None) -> str | None:
    if not header:
        return None
    msg = Message()
    msg["content-disposition"] = header
    name = msg.get_filename()  # versteht filename*=UTF-8''… (RFC 2231)
    if name:
        return name
    m = re.search(r'filename\s*=\s*"?([^";]+)"?', header, re.IGNORECASE)
    return unquote(m.group(1)) if m else None


def unique_path(path: Path) -> Path:
    """name.ext → name (1).ext, falls belegt."""
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    for i in range(1, 10000):
        candidate = path.with_name(f"{stem} ({i}){suffix}")
        if not candidate.exists():
            return candidate
    raise HosterError(_("No free file name for {name}").format(name=path.name))


# --- Geschwindigkeitsbegrenzung ---------------------------------------------

class RateLimiter:
    """Gemeinsamer Token-Bucket für alle Downloads; rate=0 heißt unbegrenzt."""

    def __init__(self, rate: float = 0) -> None:
        self.rate = rate
        self._tokens = 0.0
        self._last = time.monotonic()
        self._lock = asyncio.Lock()

    def set_rate(self, rate: float) -> None:
        self.rate = max(0.0, rate)

    async def consume(self, amount: int) -> None:
        if self.rate <= 0:
            return
        async with self._lock:
            now = time.monotonic()
            self._tokens = min(self.rate, self._tokens + (now - self._last) * self.rate)
            self._last = now
            self._tokens -= amount
            if self._tokens < 0:
                await asyncio.sleep(-self._tokens / self.rate)


# --- Transfer ------------------------------------------------------------------

ProgressFn = Callable[[int, "int | None"], None]


async def download_file(client: httpx.AsyncClient, dd: DirectDownload, folder: Path, name: str, *,
                        progress: ProgressFn, limiter: RateLimiter | None = None) -> tuple[Path, str, int]:
    """Lädt nach ``folder/<name>.part``. Ist ``name`` leer, wird er aus der Antwort
    bestimmt. Rückgabe: (Pfad der fertigen .part-Datei, Dateiname, Größe)."""
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / (name + PART_SUFFIX) if name else None
    offset = part.stat().st_size if (part and dd.resumable and part.exists()) else 0
    if part and not dd.resumable and part.exists():
        part.unlink()

    for _attempt in range(2):  # zweiter Durchlauf nur nach verworfenem Resume
        headers = {"Accept-Encoding": "identity", **dd.headers}  # Byte-Offsets müssen exakt stimmen
        if offset > 0:
            headers["Range"] = f"bytes={offset}-"
        if dd.cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in dd.cookies.items())
        req = client.build_request("GET", dd.url, headers=headers)
        resp = await client.send(req, stream=True)
        try:
            status = resp.status_code
            if status == 416 and part is not None:
                # Bereich ungültig: entweder schon komplett oder die Teildatei passt nicht
                total = _total_from_416(resp) or dd.size
                if total is not None and offset == total:
                    progress(offset, total)
                    return part, name, offset
                part.unlink(missing_ok=True)
                offset = 0
                continue
            _raise_for_status(resp)
            if not name:
                name = sanitize_filename(
                    filename_from_disposition(resp.headers.get("content-disposition"))
                    or dd.name or filename_from_url(str(resp.url)))
                part = folder / (name + PART_SUFFIX)
                offset = 0
            assert part is not None
            _reject_html(resp, name)

            if status == 206:
                start, total = _parse_content_range(resp.headers.get("content-range"))
                if start != offset:
                    raise TemporaryError("Server lieferte einen falschen Bereich", retry_after=5)
            else:
                start = 0
                length = resp.headers.get("content-length")
                total = int(length) if length and length.isdigit() else None
            if total is None:
                total = dd.size

            written = await _write_body(resp, part, start, total, progress, limiter)
        finally:
            await resp.aclose()

        if total is not None and written < total:
            raise TemporaryError(_("Connection lost, resuming"), retry_after=5)
        return part, name, written
    raise TemporaryError(_("Download could not be resumed"), retry_after=10)


async def _write_body(resp: httpx.Response, part: Path, start: int, total: int | None,
                      progress: ProgressFn, limiter: RateLimiter | None) -> int:
    mode = "r+b" if start > 0 else "wb"
    position = start
    try:
        with open(part, mode) as fh:
            fh.seek(start)
            fh.truncate()
            progress(position, total)
            # aiter_raw ohne Chunkgröße: nichts puffern, was bei einem Abbruch verloren ginge
            async for chunk in resp.aiter_raw():
                if limiter is not None:
                    await limiter.consume(len(chunk))
                fh.write(chunk)
                position += len(chunk)
                progress(position, total)
            fh.flush()
            os.fsync(fh.fileno())
    except OSError as exc:
        raise HosterError(_("Write error: {error}").format(error=exc.strerror or exc)) from exc
    except (httpx.ReadTimeout, httpx.ReadError, httpx.RemoteProtocolError) as exc:
        raise TemporaryError(_("Connection interrupted ({error})").format(error=type(exc).__name__), retry_after=5) from exc
    return position


def _raise_for_status(resp: httpx.Response) -> None:
    code = resp.status_code
    if code in (200, 206):
        return
    if code in (404, 410):
        raise FileOfflineError(_("File not found (HTTP {code})").format(code=code))
    if code == 429:
        retry = resp.headers.get("retry-after", "")
        raise TemporaryError(_("Too many requests (HTTP 429)"), retry_after=float(retry) if retry.isdigit() else 120)
    if code in (403, 408) or code >= 500:
        raise TemporaryError(_("Server error (HTTP {code})").format(code=code), retry_after=60)
    raise HosterError(_("Unexpected response (HTTP {code})").format(code=code))


def _reject_html(resp: httpx.Response, name: str) -> None:
    ctype = resp.headers.get("content-type", "").lower()
    if ctype.startswith("text/html") and not name.lower().endswith((".html", ".htm")):
        raise TemporaryError(_("Server returned a web page instead of the file"), retry_after=60)


_CONTENT_RANGE = re.compile(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", re.IGNORECASE)


def _parse_content_range(value: str | None) -> tuple[int, int | None]:
    m = _CONTENT_RANGE.match(value or "")
    if not m:
        raise TemporaryError(_("Invalid Content-Range from the server"), retry_after=5)
    total = None if m.group(3) == "*" else int(m.group(3))
    return int(m.group(1)), total


def _total_from_416(resp: httpx.Response) -> int | None:
    m = re.match(r"bytes\s+\*/(\d+)", resp.headers.get("content-range", ""), re.IGNORECASE)
    return int(m.group(1)) if m else None
