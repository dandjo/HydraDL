"""Engine: routing between the user's own account and multi-hosters (with mocked multi-hosters)."""

import time

import pytest

from hydradl import hosters
from hydradl.core.accounts import AccountStore
from hydradl.core.engine import Engine, _Route
from hydradl.core.model import Link, LinkState
from hydradl.core.settings import Settings
from hydradl.hosters.base import (AccountField, AccountInfo, DirectDownload, HostUnavailableError,
                                  MultiHosterPlugin, PreparingError)
from tests.test_engine import links, make_engine, wait_for  # noqa: F401  (Fixture)

RG = "https://rapidgator.net/file/" + "a" * 32


class FakeDebrid(MultiHosterPlugin):
    name = "fakedebrid.test"
    title = "FakeDebrid"
    account_fields = (AccountField("api_key", "Key", secret=True),)

    def __init__(self, target=None, errors=(), hosts=("fakehoster.example",)):
        super().__init__()
        self.target, self.errors, self.hosts = target, list(errors), hosts
        self.calls: list[str] = []

    async def account_info(self, client, account):
        return AccountInfo(valid=True, premium=True)

    async def fetch_hosts(self, client, account):
        return list(self.hosts)

    async def resolve(self, client, url, account):
        self.calls.append(url)
        if self.errors:
            raise self.errors.pop(0)
        return DirectDownload(url=self.target)


class FakeDebrid2(FakeDebrid):
    name = "fakedebrid2.test"
    title = "FakeDebrid 2"


@pytest.fixture
def install(monkeypatch):
    """Put recreated multi-hosters into the plugin registry ahead of DirectHTTP."""
    hosters.plugins()
    base = list(hosters._PLUGIN_CLASSES)

    def do(*plugins):
        monkeypatch.setattr(hosters, "_PLUGIN_CLASSES", base[:-1] + [type(p) for p in plugins] + base[-1:])
        monkeypatch.setattr(hosters, "_instances", {**hosters._instances, **{p.name: p for p in plugins}})

    return do


def test_route_prefers_own_premium_account(tmp_path, install):
    fake = FakeDebrid("http://127.0.0.1/x", hosts=("rapidgator.net",))
    install(fake)
    store = AccountStore(tmp_path / "accounts.json", use_keyring=False)
    eng = Engine(Settings(), store, tmp_path / "queue.json", lambda ops: None)
    link = Link(url="https://rg.to/file/" + "a" * 32 + "/backup.rar.html")

    route = eng._route(link)
    assert route == "Waiting for a Rapidgator account or a multi-hoster"

    multi = store.add(fake.name, {}, {"api_key": "k"})
    multi.valid, multi.premium = True, True
    fake.set_hosts(multi, ["www.Rapidgator.net"])
    route = eng._route(link)
    assert isinstance(route, _Route) and route.plugin is fake and route.via == "FakeDebrid"
    assert route.url == RG  # canonical form to the multi-hoster

    own = store.add("rapidgator.net", {"username": "ich@example.org"}, {"password": "p"})
    assert eng._route(link).plugin.name == "rapidgator.net"  # unchecked own account first
    own.valid, own.premium = True, False
    assert eng._route(link).plugin is fake  # free account: prefer the multi-hoster
    eng._host_blocks[(fake.name, "rapidgator.net")] = time.time() + 60
    assert eng._route(link).plugin.name == "rapidgator.net"  # multi-hoster blocked: try the free account
    own.enabled = False
    assert "no multi-hoster" in eng._route(link)


def test_unknown_hoster_is_loaded_via_multi_hoster(make_engine, file_server, random_bytes, install, tmp_path):
    data = random_bytes(60_000)
    fake = FakeDebrid(file_server.add("backup.rar", data))
    install(fake)
    eng, _ = make_engine()
    eng.add_account(fake.name, {}, {"api_key": "k"}).result(5)
    eng.add_links("https://fakehoster.example/f/abc/backup.rar", "P").result(5)
    wait_for(lambda: links(eng)[0].state == LinkState.UNKNOWN, message="not checked via the multi-hoster")
    assert "FakeDebrid" in links(eng)[0].message
    assert links(eng)[0].hoster == "fakehoster.example"

    eng.confirm_packages([eng.packages[0].id], start=True).result(5)
    wait_for(lambda: links(eng)[0].state == LinkState.FINISHED, message="Download via multi-hoster missing")
    assert links(eng)[0].via == "FakeDebrid"
    assert fake.calls == ["https://fakehoster.example/f/abc/backup.rar"]
    assert (tmp_path / "dl" / "P" / "backup.rar").read_bytes() == data


def test_unavailable_hoster_falls_back_to_next_multi_hoster(make_engine, file_server, random_bytes, install):
    first = FakeDebrid(errors=[HostUnavailableError("Hoster under maintenance", 900)])
    second = FakeDebrid2(file_server.add("teil.rar", random_bytes(20_000)))
    install(first, second)
    eng, _ = make_engine()
    eng.add_account(first.name, {}, {"api_key": "a"}).result(5)
    eng.add_account(second.name, {}, {"api_key": "b"}).result(5)
    eng.add_links("https://fakehoster.example/f/teil.rar", "P").result(5)
    wait_for(lambda: links(eng)[0].state == LinkState.UNKNOWN)
    eng.confirm_packages([eng.packages[0].id], start=True).result(5)
    wait_for(lambda: links(eng)[0].state == LinkState.FINISHED, timeout=15, message="no switch to the 2nd service")
    assert links(eng)[0].via == "FakeDebrid 2"
    assert len(first.calls) == 1 and len(second.calls) == 1
    assert eng._host_blocks[(first.name, "fakehoster.example")] > time.time()


def test_preparing_does_not_count_as_failed_attempt(make_engine, file_server, random_bytes, install):
    fake = FakeDebrid(file_server.add("gross.bin", random_bytes(10_000)),
                      errors=[PreparingError("Service is preparing (10%)", 1), PreparingError("Service is preparing (90%)", 1)])
    install(fake)
    eng, _ = make_engine(max_retries=0)
    eng.add_account(fake.name, {}, {"api_key": "k"}).result(5)
    eng.add_links("https://fakehoster.example/f/gross.bin", "P").result(5)
    wait_for(lambda: links(eng)[0].state == LinkState.UNKNOWN)
    eng.confirm_packages([eng.packages[0].id], start=True).result(5)
    wait_for(lambda: links(eng)[0].state == LinkState.WAITING and "10%" in links(eng)[0].message)
    wait_for(lambda: links(eng)[0].state == LinkState.FINISHED, timeout=15)
    assert links(eng)[0].attempts == 0 and len(fake.calls) == 3
