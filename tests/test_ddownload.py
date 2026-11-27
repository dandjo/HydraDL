"""DDownload plugin against mocked server responses (no real network traffic)."""

import asyncio
import json
import time

import httpx
import pytest

from hydradl.core.accounts import Account
from hydradl.hosters.base import AccountError, Availability, FileOfflineError, TrafficLimitError
from hydradl.hosters.ddownload import DDownload, file_id, parse_size

FID = "abcdef123456"
LOGGED_IN = '<a href="https://ddownload.com/?op=logout">Logout</a>'
FILE_SERVER = "https://s42.ucdn.to:183/d/xyztoken/backup.part1.rar"


def account(cookies=True, api_key=""):
    acc = Account(hoster="ddownload.com", fields={"username": "tester"})
    if cookies:
        acc.secrets["cookies"] = json.dumps({"xfss": "session1"})
    if api_key:
        acc.secrets["api_key"] = api_key
    return acc


def make(routes):
    """routes: dict (METHOD, path) -> callable(request) | httpx.Response"""
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        key = (request.method, request.url.host, request.url.path)
        for (method, host, path), resp in routes.items():
            if (method, host, path) == key:
                return resp(request) if callable(resp) else resp
        return httpx.Response(404, text="not in test")

    transport = httpx.MockTransport(handler)
    return DDownload(transport=transport), httpx.AsyncClient(transport=transport), seen


def run(coro):
    return asyncio.run(coro)


def test_file_id_and_normalize():
    assert file_id(f"https://ddl.to/{FID}/backup.part1.rar.html") == FID
    assert file_id(f"https://www.ddownload.com/{FID.upper()}") == FID
    assert file_id("https://ddownload.com/kurz") is None
    assert DDownload().normalize_url(f"http://ddl.to/{FID}/x") == f"https://ddownload.com/{FID}"
    assert DDownload.matches(f"https://ddownload.com/{FID}")
    assert not DDownload.matches("https://example.org/abcdef123456")
    assert parse_size("1,5", "GB") == int(1.5 * 1024 ** 3)


def test_check_links_via_api():
    def api(request):
        assert request.url.params["key"] == "k3y"
        assert request.url.params["file_code"] == f"{FID},zzzzzzzzzzz1"
        return httpx.Response(200, json={"status": 200, "msg": "OK", "result": [
            {"status": 200, "filecode": FID, "name": "backup.part1.rar", "size": "1048576"},
            {"status": 404, "filecode": "zzzzzzzzzzz1"}]})

    plugin, client, _ = make({("GET", "api-v2.ddownload.com", "/api/file/info"): api})
    infos = run(plugin.check_links(client, [f"https://ddownload.com/{FID}", "https://ddl.to/zzzzzzzzzzz1"],
                                   account(api_key="k3y")))
    assert [(i.availability, i.name, i.size) for i in infos] == [
        (Availability.ONLINE, "backup.part1.rar", 1048576), (Availability.OFFLINE, None, None)]


def test_check_links_via_website():
    page = ('<div class="file-info-name">backup.part1.rar</div><span class="file-size">1.5 GB</span>')
    plugin, client, _ = make({
        ("GET", "ddownload.com", f"/{FID}"): httpx.Response(200, text=page),
        ("GET", "ddownload.com", "/zzzzzzzzzzz1"): httpx.Response(
            200, text='<h1 class="dk-err-title">File Not Found</h1>'),
    })
    infos = run(plugin.check_links(client, [f"https://ddownload.com/{FID}", "https://ddownload.com/zzzzzzzzzzz1"],
                                   None))
    assert infos[0].availability == Availability.ONLINE and infos[0].name == "backup.part1.rar"
    assert infos[0].size == int(1.5 * 1024 ** 3)
    assert infos[1].availability == Availability.OFFLINE


def test_check_links_via_website_current_layout():
    # structure of the file page as of November 2026 (download card with dk-dl-* classes)
    page = ('<div class="dk-dl-card"> <div class="dk-dl-head">'
            ' <div class="dk-dl-icon" data-fn="talk &amp; slides.part01.rar"> <svg></svg> </div>'
            ' <div class="dk-dl-meta">'
            ' <h2 class="dk-dl-name" title="talk &amp; slides.part01.rar">talk &amp; slides.part01.rar</h2>'
            ' <p class="dk-dl-size">1020.00 MB</p> </div> </div> </div>')
    plugin, client, _ = make({("GET", "ddownload.com", f"/{FID}"): httpx.Response(200, text=page)})
    (info,) = run(plugin.check_links(client, [f"https://ddownload.com/{FID}"], None))
    assert info.availability == Availability.ONLINE and info.message == ""
    assert info.name == "talk & slides.part01.rar"
    assert info.size == 1020 * 1024 ** 2


def test_resolve_direct_redirect_uses_session_cookie():
    def page(request):
        assert "xfss=session1" in request.headers.get("cookie", "")
        return httpx.Response(302, headers={"Location": FILE_SERVER})

    plugin, client, _ = make({("GET", "ddownload.com", f"/{FID}"): page})
    dd = run(plugin.resolve(client, f"https://ddl.to/{FID}", account()))
    assert dd.url == FILE_SERVER and dd.max_connections == 1 and dd.resumable
    assert dd.headers["Referer"] == f"https://ddownload.com/{FID}"


def test_resolve_premium_form():
    form = f"""{LOGGED_IN}<form name="F1" method="POST" action="">
        <input type="hidden" name="op" value="download2"><input type="hidden" name="id" value="{FID}">
        <input type="hidden" name="rand" value="r4nd"><input type="hidden" name="referer" value="">
        <input type="hidden" name="method_free" value=""><input type="hidden" name="method_premium" value="1">
        <input type="hidden" name="adblock_detected" value="1"><input type="submit" value="Download"></form>"""

    def post(request):
        body = dict(x.split("=", 1) for x in request.content.decode().split("&"))
        assert body["op"] == "download2" and body["rand"] == "r4nd" and body["method_premium"] == "1"
        assert "method_free" not in body and body["adblock_detected"] == "0"
        return httpx.Response(302, headers={"Location": FILE_SERVER})

    plugin, client, _ = make({("GET", "ddownload.com", f"/{FID}"): httpx.Response(200, text=form),
                              ("POST", "ddownload.com", f"/{FID}"): post})
    assert run(plugin.resolve(client, f"https://ddownload.com/{FID}", account())).url == FILE_SERVER


def test_resolve_link_in_page():
    html = f'{LOGGED_IN}<a href="{FILE_SERVER}" class="btn">Download</a>'
    plugin, client, _ = make({("GET", "ddownload.com", f"/{FID}"): httpx.Response(200, text=html)})
    assert run(plugin.resolve(client, f"https://ddownload.com/{FID}", account())).url == FILE_SERVER


@pytest.mark.parametrize("html,error", [
    ('<h1 class="dk-err-title">File Not Found</h1>', FileOfflineError),
    ("<p>Please log in</p>", AccountError),  # no logout link = session expired
    (f"{LOGGED_IN} You have reached the download-limit", TrafficLimitError),
    (f"""{LOGGED_IN}<form name="F1"><input name="op" value="download2"><input name="method_free" value="1">
        <div class="cf-turnstile"></div></form>""", AccountError),
])
def test_resolve_errors(html, error):
    plugin, client, _ = make({("GET", "ddownload.com", f"/{FID}"): httpx.Response(200, text=html)})
    with pytest.raises(error):
        run(plugin.resolve(client, f"https://ddownload.com/{FID}", account()))


def test_resolve_without_login():
    plugin, client, _ = make({})
    with pytest.raises(AccountError, match="Not signed in"):
        run(plugin.resolve(client, f"https://ddownload.com/{FID}", account(cookies=False)))


def test_account_info_api_and_session_refresh():
    expire = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() + 30 * 86400))
    plugin, client, _ = make({
        ("GET", "api-v2.ddownload.com", "/api/account/info"): httpx.Response(
            200, json={"status": 200, "msg": "OK", "result": {"premium_expire": expire, "traffic_left": "999"}}),
        ("GET", "ddownload.com", "/"): httpx.Response(
            200, text=f'{LOGGED_IN}<span id="trafficValue">500000</span>',
            headers={"Set-Cookie": "xfss=session2; Domain=.ddownload.com; Path=/"}),
    })
    acc = account(api_key="k3y")
    info = run(plugin.account_info(client, acc))
    assert info.valid and info.premium and info.expires > time.time()
    assert info.traffic_left == int(500 * 1024 ** 3)
    assert json.loads(acc.secrets["cookies"])["xfss"] == "session2"


def test_account_info_not_logged_in():
    plugin, client, _ = make({})
    info = run(plugin.account_info(client, account(cookies=False)))
    assert not info.valid and "Not signed in" in info.message
