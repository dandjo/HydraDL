"""Direkte HTTP(S)-Links (Fallback für alles, was kein anderes Plugin kennt)."""

from __future__ import annotations

import asyncio
from typing import Sequence

import httpx

from ..core.http import filename_from_disposition, filename_from_url
from ..i18n import _, N_
from .base import Availability, DirectDownload, HosterPlugin, LinkInfo


class DirectHTTP(HosterPlugin):
    name = "http"
    title = N_("Direct download")
    generic = True
    patterns = (r"^https?://",)
    check_batch_size = 8

    async def check_links(self, client: httpx.AsyncClient, urls: Sequence[str], account) -> list[LinkInfo]:
        return list(await asyncio.gather(*(self._check(client, u) for u in urls)))

    async def _check(self, client: httpx.AsyncClient, url: str) -> LinkInfo:
        try:
            resp = await client.head(url)
            if resp.status_code in (405, 501) or (resp.status_code == 403):
                # manche Server können kein HEAD: GET anfangen und gleich abbrechen
                async with client.stream("GET", url) as resp:
                    return self._info(url, resp)
            return self._info(url, resp)
        except httpx.HTTPError as exc:
            return LinkInfo(url, Availability.UNKNOWN, name=filename_from_url(url) or None,
                            message=_("Check failed: {error}").format(error=type(exc).__name__))

    @staticmethod
    def _info(url: str, resp: httpx.Response) -> LinkInfo:
        name = filename_from_disposition(resp.headers.get("content-disposition")) or filename_from_url(str(resp.url))
        if resp.status_code in (404, 410):
            return LinkInfo(url, Availability.OFFLINE, name=name or None, message=f"HTTP {resp.status_code}")
        if resp.status_code >= 400:
            return LinkInfo(url, Availability.UNKNOWN, name=name or None, message=f"HTTP {resp.status_code}")
        length = resp.headers.get("content-length")
        size = int(length) if length and length.isdigit() else None
        return LinkInfo(url, Availability.ONLINE, name=name or None, size=size)

    async def resolve(self, client: httpx.AsyncClient, url: str, account) -> DirectDownload:
        return DirectDownload(url=url)
