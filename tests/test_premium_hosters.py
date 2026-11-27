"""Rapidgator, 1fichier und Nitroflare gegen nachgebaute API-Antworten (kein echter Netzverkehr)."""

import asyncio
import json
from urllib.parse import parse_qs

import httpx
import pytest

from hydradl import hosters
from hydradl.core.accounts import Account
from hydradl.hosters import onefichier
from hydradl.hosters.base import (AccountError, AccountUnavailableError, Availability, FileOfflineError,
                                  HosterError, TrafficLimitError)
from hydradl.hosters.nitroflare import Nitroflare
from hydradl.hosters.onefichier import OneFichier
from hydradl.hosters.rapidgator import Rapidgator

RG_ID = "0123456789abcdef0123456789abcdef"


def mock(routes):
    """routes: (METHOD, host, path) -> callable(request) | httpx.Response"""
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        key = (request.method, request.url.host, request.url.path)
        resp = routes.get(key)
        if resp is None:
            return httpx.Response(404, json={"fehler": "nicht im Test"})
        return resp(request) if callable(resp) else resp

    return httpx.AsyncClient(transport=httpx.MockTransport(handler)), seen


def form(request: httpx.Request) -> dict:
    return {k: v[0] for k, v in parse_qs(request.content.decode()).items()}


def run(coro):
    return asyncio.run(coro)


def rg(response=None, status=200, details=None, http=200):
    return httpx.Response(http, json={"response": response, "status": status, "details": details})


# -- Zuordnung ------------------------------------------------------------------

@pytest.mark.parametrize("url,plugin,canonical", [
    (f"https://rg.to/file/{RG_ID.upper()}/backup.rar.html", "rapidgator.net", f"https://rapidgator.net/file/{RG_ID}"),
    ("https://www.rapidgator.net/file/12345", "rapidgator.net", "https://rapidgator.net/file/12345"),
    ("https://1fichier.com/?AbCdE12345&af=99", "1fichier.com", "https://1fichier.com/?abcde12345"),
    ("https://abcde12345.desfichiers.com/", "1fichier.com", "https://1fichier.com/?abcde12345"),
    ("https://nitro.download/view/abc123def/datei.rar", "nitroflare.com", "https://nitroflare.com/view/ABC123DEF"),
    ("https://nitroflare.com/watch/XYZ9", "nitroflare.com", "https://nitroflare.com/view/XYZ9"),
])
def test_plugin_for_and_normalize(url, plugin, canonical):
    found = hosters.plugin_for(url)
    assert found is not None and found.name == plugin
    assert found.normalize_url(url) == canonical


def test_multi_hosters_never_match_urls():
    assert hosters.plugin_for("https://real-debrid.com/d/ABC").name == "http"
    assert [p.name for p in hosters.multi_hosters()] == ["real-debrid.com", "alldebrid.com", "premiumize.me",
                                                       "torbox.app"]
    names = [p.name for p in hosters.account_plugins()]
    assert names.index("nitroflare.com") < names.index("real-debrid.com")  # erst Hoster, dann Multi-Hoster


# -- Rapidgator -----------------------------------------------------------------

def rg_account(token=""):
    acc = Account(hoster="rapidgator.net", fields={"username": "ich@example.org", "code": "123456"},
                  secrets={"password": "geheim"})
    if token:
        acc.secrets["token"] = token
    return acc


def test_rapidgator_login_check_and_download():
    def login(request):
        assert form(request) == {"login": "ich@example.org", "password": "geheim", "code": "123456"}
        return rg({"token": "tok1", "user": {"is_premium": True}})

    def check(request):
        f = form(request)
        assert f["token"] == "tok1"
        assert f["url"].split(",") == [f"https://rapidgator.net/file/{RG_ID}", "https://rapidgator.net/file/12345"]
        return rg([{"url": f"http://rapidgator.net/file/{RG_ID}", "filename": "backup.rar", "size": 1234,
                    "status": "ACCESS"},
                   {"url": "http://rapidgator.net/file/12345", "status": "NO ACCESS"}])

    def download(request):
        assert form(request) == {"token": "tok1", "file_id": RG_ID}
        return rg({"download_url": "http://pr3.rapidgator.net//?r=download/index&session_id=S1", "delay": 0})

    client, seen = mock({("POST", "rapidgator.net", "/api/v2/user/login"): login,
                         ("POST", "rapidgator.net", "/api/v2/file/check_link"): check,
                         ("POST", "rapidgator.net", "/api/v2/file/download"): download})
    plugin, acc = Rapidgator(), rg_account()

    async def scenario():
        infos = await plugin.check_links(client, [f"https://rg.to/file/{RG_ID}/backup.rar.html",
                                                  "https://rapidgator.net/file/12345"], acc)
        dd = await plugin.resolve(client, f"https://rapidgator.net/file/{RG_ID}", acc)
        return infos, dd

    infos, dd = run(scenario())
    assert (infos[0].availability, infos[0].name, infos[0].size) == (Availability.ONLINE, "backup.rar", 1234)
    assert infos[1].availability == Availability.OFFLINE
    assert dd.url == "http://pr3.rapidgator.net//?r=download/index&session_id=S1"
    assert acc.secrets["token"] == "tok1" and "code" not in acc.fields  # Einmal-Code verbraucht
    assert sum(r.url.path.endswith("/login") for r in seen) == 1  # Token wird wiederverwendet


def test_rapidgator_renews_expired_token():
    def info(request):
        if form(request)["token"] == "alt":
            return rg(None, 401, "Error. Session doesn't exist", http=401)
        return rg({"user": {"is_premium": True, "premium_end_time": 1900000000,
                            "traffic": {"total": 9000, "left": 5000}}})

    client, seen = mock({("POST", "rapidgator.net", "/api/v2/user/login"): rg({"token": "neu"}),
                         ("POST", "rapidgator.net", "/api/v2/user/info"): info})
    acc = rg_account(token="alt")
    result = run(Rapidgator().account_info(client, acc))
    assert result.premium and result.expires == 1900000000 and result.traffic_left == 5000
    assert acc.secrets["token"] == "neu"


@pytest.mark.parametrize("details,status,expected", [
    ("Error: Login or password is wrong", 401, "email address or password is wrong"),
    ("Error: Invalid auth code", 401, "two-factor code"),
])
def test_rapidgator_login_errors_invalidate_account(details, status, expected):
    client, _ = mock({("POST", "rapidgator.net", "/api/v2/user/login"): rg(None, status, details, http=status)})
    with pytest.raises(AccountError, match=expected):
        run(Rapidgator().account_info(client, rg_account()))


def test_rapidgator_download_errors():
    client, _ = mock({("POST", "rapidgator.net", "/api/v2/file/download"):
                      rg(None, 423, "Error: Exceeded traffic", http=423)})
    with pytest.raises(TrafficLimitError):
        run(Rapidgator().resolve(client, f"https://rapidgator.net/file/{RG_ID}", rg_account(token="t")))

    # 404 beim Download wird mit file/info gegengeprüft
    not_found = rg(None, 404, "Error: File not found", http=404)
    client, seen = mock({("POST", "rapidgator.net", "/api/v2/file/download"): not_found,
                         ("POST", "rapidgator.net", "/api/v2/file/info"): not_found})
    with pytest.raises(FileOfflineError):
        run(Rapidgator().resolve(client, f"https://rapidgator.net/file/{RG_ID}", rg_account(token="t")))
    assert [r.url.path for r in seen] == ["/api/v2/file/download", "/api/v2/file/info"]


def test_rapidgator_check_without_account_reads_page():
    page = ("<html><title>Download file Backup.Teil1.rar</title><div>File size: <strong>1.5 GB</strong></div>"
            "</html>")
    client, _ = mock({("GET", "rapidgator.net", f"/file/{RG_ID}"): httpx.Response(200, text=page),
                      ("GET", "rapidgator.net", "/file/12345"): httpx.Response(404, text="")})
    infos = run(Rapidgator().check_links(client, [f"https://rapidgator.net/file/{RG_ID}",
                                                  "https://rapidgator.net/file/12345"], None))
    assert (infos[0].availability, infos[0].name, infos[0].size) == (Availability.ONLINE, "Backup.Teil1.rar",
                                                                     int(1.5 * 1024 ** 3))
    assert infos[1].availability == Availability.OFFLINE


# -- 1fichier -------------------------------------------------------------------

@pytest.fixture(autouse=True)
def no_api_pause(monkeypatch):
    monkeypatch.setattr(onefichier, "MIN_INTERVAL", 0.0)


def of_account():
    return Account(hoster="1fichier.com", fields={"username": "ich"}, secrets={"api_key": "K3Y"})


def test_onefichier_check_links():
    def check(request):
        assert parse_qs(request.content.decode())["links[]"] == [
            "https://1fichier.com/?abcde12345", "https://1fichier.com/?weg0012345", "https://1fichier.com/?priv012345"]
        return httpx.Response(200, text="https://1fichier.com/?abcde12345;backup.rar;123456\n"
                                        "https://1fichier.com/?weg0012345;;;NOT FOUND\n"
                                        "https://1fichier.com/?priv012345;;;PRIVATE\n")

    client, _ = mock({("POST", "1fichier.com", "/check_links.pl"): check})
    infos = run(OneFichier().check_links(client, ["https://1fichier.com/?abcde12345", "https://weg0012345.1fichier.com/",
                                                  "https://1fichier.com/?priv012345", "https://1fichier.com/kaputt"],
                                         None))
    assert (infos[0].availability, infos[0].name, infos[0].size) == (Availability.ONLINE, "backup.rar", 123456)
    assert infos[1].availability == Availability.OFFLINE
    assert infos[2].availability == Availability.ONLINE and "Private" in infos[2].message
    assert infos[3].availability == Availability.UNKNOWN


def test_onefichier_account_and_download():
    def info(request):
        assert request.headers["authorization"] == "Bearer K3Y"
        return httpx.Response(200, json={"email": "ich@example.org", "offer": 1,
                                         "subscription_end": "2030-01-01 00:00:00"})

    def token(request):
        assert json.loads(request.content) == {"url": "https://1fichier.com/?abcde12345"}
        return httpx.Response(200, json={"status": "OK", "url": "https://a-7.1fichier.com/c99"})

    client, _ = mock({("POST", "api.1fichier.com", "/v1/user/info.cgi"): info,
                      ("POST", "api.1fichier.com", "/v1/download/get_token.cgi"): token})
    plugin, acc = OneFichier(), of_account()
    result = run(plugin.account_info(client, acc))
    assert result.premium and result.expires == 1893452400  # 01.01.2030 00:00 Pariser Zeit
    dd = run(plugin.resolve(client, "https://abcde12345.1fichier.com/", acc))
    assert dd.url == "https://a-7.1fichier.com/c99"


@pytest.mark.parametrize("message,exc", [
    ("Resource not found #469", FileOfflineError),
    ("Must be a customer (Premium, Access) #200", AccountError),
    ("Flood detected: IP Locked #38", AccountUnavailableError),
    ("Invalid password. Resource not allowed #631", HosterError),
])
def test_onefichier_errors(message, exc):
    client, _ = mock({("POST", "api.1fichier.com", "/v1/download/get_token.cgi"):
                      httpx.Response(403, json={"status": "KO", "message": message})})
    with pytest.raises(exc):
        run(OneFichier().resolve(client, "https://1fichier.com/?abcde12345", of_account()))


# -- Nitroflare -----------------------------------------------------------------

def nf_account():
    return Account(hoster="nitroflare.com", fields={"username": "ich@example.org"}, secrets={"premium_key": "PK"})


def test_nitroflare_check_account_and_download():
    def info(request):
        assert request.url.params["files"] == "ABC123,DEF456,GHI789"
        return httpx.Response(200, json={"type": "success", "result": {"files": {
            "ABC123": {"status": "online", "name": "a.rar", "size": "100"},
            "DEF456": {"status": "offline", "name": "b.rar"}}}})

    def key_info(request):
        assert dict(request.url.params) == {"user": "ich@example.org", "premiumKey": "PK"}
        return httpx.Response(200, json={"type": "success", "result": {
            "status": "active", "expiryDate": "2030-01-01 00:00:00", "trafficLeft": 1000, "trafficMax": 2000}})

    def link(request):
        assert request.url.params["file"] == "ABC123"
        return httpx.Response(200, json={"type": "success", "result": {
            "url": "https://s7.nitroflare.com/d/tok/a.rar", "name": "a.rar", "size": "100"}})

    client, _ = mock({("GET", "nitroflare.com", "/api/v2/getFileInfo"): info,
                      ("GET", "nitroflare.com", "/api/v2/getKeyInfo"): key_info,
                      ("GET", "nitroflare.com", "/api/v2/getDownloadLink"): link})
    plugin, acc = Nitroflare(), nf_account()
    infos = run(plugin.check_links(client, ["https://nitroflare.com/view/ABC123/a.rar",
                                            "https://nitroflare.com/view/DEF456", "https://nitro.download/view/GHI789"],
                                   None))
    assert [i.availability for i in infos] == [Availability.ONLINE, Availability.OFFLINE, Availability.OFFLINE]
    assert (infos[0].name, infos[0].size) == ("a.rar", 100)
    result = run(plugin.account_info(client, acc))
    assert result.premium and result.traffic_left == 1000
    dd = run(plugin.resolve(client, "https://nitroflare.com/view/ABC123", acc))
    assert (dd.url, dd.name, dd.size) == ("https://s7.nitroflare.com/d/tok/a.rar", "a.rar", 100)


@pytest.mark.parametrize("code,exc", [(8, AccountError), (12, AccountUnavailableError), (4, FileOfflineError),
                                      (1, AccountError)])
def test_nitroflare_errors_without_captcha(code, exc):
    client, seen = mock({("GET", "nitroflare.com", "/api/v2/getDownloadLink"):
                         httpx.Response(200, json={"type": "error", "message": "x", "code": code})})
    with pytest.raises(exc):
        run(Nitroflare().resolve(client, "https://nitroflare.com/view/ABC123", nf_account()))
    assert not any("captcha" in str(r.url).lower() for r in seen)  # kein Captcha-Versuch
