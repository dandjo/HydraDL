"""Multi-Hoster (Real-Debrid, AllDebrid, Premiumize, TorBox) gegen nachgebaute API-Antworten."""

import asyncio
import hashlib
from urllib.parse import parse_qs

import httpx
import pytest

from hydradl.core.accounts import Account
from hydradl.hosters.alldebrid import AllDebrid
from hydradl.hosters.base import (AccountError, Availability, FileOfflineError, HostUnavailableError, PreparingError,
                                  TrafficLimitError, domain_candidates, normalize_domain)
from hydradl.hosters.premiumize import Premiumize
from hydradl.hosters.realdebrid import RealDebrid
from hydradl.hosters.torbox import TorBox

RG = "https://rapidgator.net/file/0123456789abcdef0123456789abcdef"


def mock(routes):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        resp = routes.get((request.method, request.url.host, request.url.path))
        if resp is None:
            return httpx.Response(404, json={"fehler": "nicht im Test"})
        return resp(request) if callable(resp) else resp

    return httpx.AsyncClient(transport=httpx.MockTransport(handler)), seen


def form(request):
    return {k: v if len(v) > 1 else v[0] for k, v in parse_qs(request.content.decode()).items()}


def run(coro):
    return asyncio.run(coro)


def account(hoster, **secrets):
    return Account(hoster=hoster, fields={"username": "ich"}, secrets=secrets)


def test_domain_helpers():
    assert normalize_domain("HTTPS://www.Rapidgator.NET/") == "rapidgator.net"
    assert domain_candidates("https://dl.abc.example.org/x", ["rg.to"]) == ["dl.abc.example.org", "abc.example.org",
                                                                           "example.org", "rg.to"]


# -- Real-Debrid ----------------------------------------------------------------

def test_realdebrid_hosts_account_and_unrestrict():
    def unrestrict(request):
        assert request.headers["authorization"] == "Bearer T0K"
        assert form(request) == {"link": RG}
        return httpx.Response(200, json={"id": "X", "filename": "backup.rar", "filesize": 777, "link": RG,
                                         "host": "rapidgator.net", "chunks": 16,
                                         "download": "https://abc.download.real-debrid.com/d/X/backup.rar"})

    client, _ = mock({
        ("GET", "api.real-debrid.com", "/rest/1.0/hosts/domains"): httpx.Response(200, json=["rapidgator.net",
                                                                                             "www.1fichier.com"]),
        ("GET", "api.real-debrid.com", "/rest/1.0/user"): httpx.Response(200, json={
            "username": "rdnutzer", "type": "premium", "premium": 86400, "expiration": "2030-01-01T00:00:00.000Z"}),
        ("POST", "api.real-debrid.com", "/rest/1.0/unrestrict/link"): unrestrict,
    })
    plugin, acc = RealDebrid(), Account(hoster="real-debrid.com", secrets={"api_token": "T0K"})
    info = run(plugin.account_info(client, acc))
    assert info.premium and info.expires == 1893456000 and acc.fields["username"] == "rdnutzer"
    assert run(plugin.refresh_hosts(client, acc)) == {"rapidgator.net", "1fichier.com"}
    assert not plugin.hosts_stale(acc)
    dd = run(plugin.resolve(client, RG, acc))
    assert (dd.url, dd.name, dd.size) == ("https://abc.download.real-debrid.com/d/X/backup.rar", "backup.rar", 777)


@pytest.mark.parametrize("code,exc", [(8, AccountError), (16, HostUnavailableError), (18, HostUnavailableError),
                                      (23, TrafficLimitError), (24, FileOfflineError), (20, AccountError)])
def test_realdebrid_error_codes(code, exc):
    client, _ = mock({("POST", "api.real-debrid.com", "/rest/1.0/unrestrict/link"):
                      httpx.Response(503, json={"error": "x", "error_code": code})})
    with pytest.raises(exc):
        run(RealDebrid().resolve(client, RG, account("real-debrid.com", api_token="T")))


def test_realdebrid_check_links():
    def check(request):
        link = form(request)["link"]
        if link.endswith("weg"):
            return httpx.Response(503, json={"error": "unavailable_file"})
        return httpx.Response(200, json={"host": "rapidgator.net", "link": link, "filename": "a.rar",
                                         "filesize": 5, "supported": 1})

    client, _ = mock({("POST", "api.real-debrid.com", "/rest/1.0/unrestrict/check"): check})
    infos = run(RealDebrid().check_links(client, ["https://katfile.com/abc", "https://katfile.com/weg"], None))
    assert (infos[0].availability, infos[0].name, infos[0].size) == (Availability.ONLINE, "a.rar", 5)
    assert infos[1].availability == Availability.OFFLINE


# -- AllDebrid ------------------------------------------------------------------

def ad_ok(data):
    return httpx.Response(200, json={"status": "success", "data": data})


def test_alldebrid_hosts_unlock_and_delayed():
    unlock_calls = []

    def unlock(request):
        assert request.headers["authorization"] == "Bearer AK"
        assert request.url.params["agent"] == "HydraDL"
        unlock_calls.append(form(request)["link"])
        if form(request)["link"] == RG:
            return ad_ok({"link": "https://x.debrid.it/dl/abc/backup.rar", "filename": "backup.rar", "filesize": 9})
        return ad_ok({"link": "", "delayed": 4711})

    delayed_states = iter([{"status": 1, "time_left": 20}, {"status": 2, "time_left": 0,
                                                            "link": "https://x.debrid.it/dl/def/video.mkv"}])
    client, _ = mock({
        ("GET", "api.alldebrid.com", "/v4.1/user/hosts"): ad_ok({"hosts": {
            "rapidgator": {"name": "rapidgator", "type": "premium", "domains": ["rapidgator.net", "rg.to"],
                           "status": True},
            "kaputt": {"name": "kaputt", "type": "premium", "domains": ["kaputt.example"], "status": False}}}),
        ("POST", "api.alldebrid.com", "/v4/link/unlock"): unlock,
        ("POST", "api.alldebrid.com", "/v4/link/delayed"): lambda r: ad_ok(next(delayed_states)),
    })
    plugin, acc = AllDebrid(), account("alldebrid.com", api_key="AK")
    assert run(plugin.refresh_hosts(client, acc)) == {"rapidgator.net", "rg.to"}
    dd = run(plugin.resolve(client, RG, acc))
    assert (dd.url, dd.name, dd.size) == ("https://x.debrid.it/dl/abc/backup.rar", "backup.rar", 9)

    stream = "https://video.example/abc"
    with pytest.raises(PreparingError):
        run(plugin.resolve(client, stream, acc))  # verzögert erzeugt
    with pytest.raises(PreparingError, match="20 s left"):
        run(plugin.resolve(client, stream, acc))  # noch in Arbeit
    assert run(plugin.resolve(client, stream, acc)).url == "https://x.debrid.it/dl/def/video.mkv"
    assert unlock_calls.count(stream) == 1  # nicht erneut entsperrt


@pytest.mark.parametrize("code,exc", [("AUTH_BAD_APIKEY", AccountError), ("LINK_DOWN", FileOfflineError),
                                      ("LINK_HOST_NOT_SUPPORTED", HostUnavailableError),
                                      ("MUST_BE_PREMIUM", AccountError)])
def test_alldebrid_errors(code, exc):
    client, _ = mock({("POST", "api.alldebrid.com", "/v4/link/unlock"):
                      httpx.Response(200, json={"status": "error", "error": {"code": code, "message": "x"}})})
    with pytest.raises(exc):
        run(AllDebrid().resolve(client, RG, account("alldebrid.com", api_key="AK")))


def test_alldebrid_check_links():
    client, _ = mock({("POST", "api.alldebrid.com", "/v4/link/infos"): lambda r: ad_ok({"infos": [
        {"link": RG, "filename": "backup.rar", "size": 12, "host": "rapidgator"},
        {"link": "https://rg.to/file/12345", "error": {"code": "LINK_DOWN", "message": "down"}}]})})
    infos = run(AllDebrid().check_links(client, [RG, "https://rg.to/file/12345"],
                                        account("alldebrid.com", api_key="AK")))
    assert [i.availability for i in infos] == [Availability.ONLINE, Availability.OFFLINE]


# -- Premiumize -----------------------------------------------------------------

def test_premiumize_hosts_account_and_directdl():
    def directdl(request):
        assert request.headers["authorization"] == "Bearer PM"
        assert form(request) == {"src": RG}
        return httpx.Response(200, json={"status": "success", "content": [
            {"path": "Ordner/backup.rar", "size": 4242, "link": "https://dl.premiumize.me/x/backup.rar"}]})

    client, _ = mock({
        ("GET", "www.premiumize.me", "/api/services/list"): httpx.Response(200, json={
            "status": "success", "directdl": ["rapidgator.net", "1fichier.com"], "cache": [],
            "aliases": {"rapidgator.net": ["rg.to"], "1fichier.com": ["desfichiers.com"]}}),
        ("GET", "www.premiumize.me", "/api/account/info"): httpx.Response(200, json={
            "status": "success", "customer_id": "123", "premium_until": 1900000000, "limit_used": 0.25}),
        ("POST", "www.premiumize.me", "/api/transfer/directdl"): directdl,
    })
    plugin, acc = Premiumize(), account("premiumize.me", api_key="PM")
    info = run(plugin.account_info(client, acc))
    assert info.premium and info.expires == 1900000000 and "25%" in info.message
    assert run(plugin.refresh_hosts(client, acc)) == {"rapidgator.net", "rg.to", "1fichier.com", "desfichiers.com"}
    dd = run(plugin.resolve(client, RG, acc))
    assert (dd.url, dd.name, dd.size) == ("https://dl.premiumize.me/x/backup.rar", "backup.rar", 4242)


@pytest.mark.parametrize("code,exc", [("authentication_failed", AccountError), ("service_down", HostUnavailableError),
                                      ("account_limit_reached", TrafficLimitError), ("not_found", FileOfflineError)])
def test_premiumize_errors(code, exc):
    client, _ = mock({("POST", "www.premiumize.me", "/api/transfer/directdl"):
                      httpx.Response(200, json={"status": "error", "code": code, "message": "x"})})
    with pytest.raises(exc):
        run(Premiumize().resolve(client, RG, account("premiumize.me", api_key="PM")))


# -- TorBox ---------------------------------------------------------------------

def tb_ok(data):
    return httpx.Response(200, json={"success": True, "error": None, "detail": "ok", "data": data})


def test_torbox_waits_for_server_download_then_returns_cdn_link():
    created = []
    progress = iter([0.42, None])

    def create(request):
        assert form(request) == {"link": RG}
        created.append(1)
        return tb_ok({"webdownload_id": 55, "hash": "h", "auth_id": "a"})

    def mylist(request):
        assert request.url.params["id"] == "55"
        value = next(progress)
        if value is not None:
            return tb_ok({"id": 55, "download_state": "downloading", "progress": value, "files": []})
        return tb_ok({"id": 55, "download_state": "completed", "download_present": True, "download_finished": True,
                      "files": [{"id": 0, "name": "x/backup.rar", "short_name": "backup.rar", "size": 999}]})

    def requestdl(request):
        assert dict(request.url.params) == {"token": "TB", "web_id": "55", "file_id": "0"}
        return tb_ok("https://store-1.tb-cdn.io/dld/backup.rar")

    client, _ = mock({
        ("GET", "api.torbox.app", "/v1/api/webdl/hosters"): tb_ok([
            {"name": "Rapidgator", "domains": ["rapidgator.net", "rg.to"], "status": True},
            {"name": "Aus", "domains": ["aus.example"], "status": False}]),
        ("POST", "api.torbox.app", "/v1/api/webdl/createwebdownload"): create,
        ("GET", "api.torbox.app", "/v1/api/webdl/mylist"): mylist,
        ("GET", "api.torbox.app", "/v1/api/webdl/requestdl"): requestdl,
    })
    plugin, acc = TorBox(), account("torbox.app", api_key="TB")
    assert run(plugin.refresh_hosts(client, acc)) == {"rapidgator.net", "rg.to"}
    with pytest.raises(PreparingError, match="42%"):
        run(plugin.resolve(client, RG, acc))
    dd = run(plugin.resolve(client, RG, acc))
    assert (dd.url, dd.name, dd.size) == ("https://store-1.tb-cdn.io/dld/backup.rar", "backup.rar", 999)
    assert len(created) == 1  # Auftrag wird nicht doppelt angelegt


def test_torbox_reuses_already_queued_job():
    digest = hashlib.md5(RG.encode()).hexdigest()

    def mylist(request):
        if "id" in request.url.params:
            return tb_ok({"id": 77, "download_state": "downloading", "progress": 0.1, "files": []})
        return tb_ok([{"id": 76, "hash": "anders", "original_url": "https://x"}, {"id": 77, "hash": digest}])

    client, _ = mock({
        ("POST", "api.torbox.app", "/v1/api/webdl/createwebdownload"): httpx.Response(
            400, json={"success": False, "error": "DIFF_ISSUE", "detail": "Download already queued.", "data": None}),
        ("GET", "api.torbox.app", "/v1/api/webdl/mylist"): mylist,
    })
    plugin, acc = TorBox(), account("torbox.app", api_key="TB")
    with pytest.raises(PreparingError):
        run(plugin.resolve(client, RG, acc))
    assert plugin._jobs[(acc.id, RG)] == 77


@pytest.mark.parametrize("code,exc", [("BAD_TOKEN", AccountError), ("UNSUPPORTED_SITE", HostUnavailableError),
                                      ("MONTHLY_LIMIT", TrafficLimitError),
                                      ("DOWNLOAD_LIMIT_REACHED", HostUnavailableError)])
def test_torbox_errors(code, exc):
    client, _ = mock({("POST", "api.torbox.app", "/v1/api/webdl/createwebdownload"):
                      httpx.Response(429, json={"success": False, "error": code, "detail": "x", "data": None})})
    with pytest.raises(exc):
        run(TorBox().resolve(client, RG, account("torbox.app", api_key="TB")))
