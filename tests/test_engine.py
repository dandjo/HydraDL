import logging
import shutil
import subprocess
import threading
import time

import pytest

from hydradl.core.accounts import AccountStore
from hydradl.core.engine import Engine
from hydradl.core.model import LinkState, Stage
from hydradl.core.settings import Settings


class Recorder:
    def __init__(self) -> None:
        self.ops: list[tuple] = []
        self.lock = threading.Lock()

    def __call__(self, ops: list[tuple]) -> None:
        with self.lock:
            self.ops.extend(ops)

    def notes(self) -> list[str]:
        with self.lock:
            return [op[2] for op in self.ops if op[0] == "notify"]


def wait_for(cond, timeout=20.0, message="Bedingung nicht erfüllt"):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return
        time.sleep(0.05)
    raise AssertionError(message)


@pytest.fixture
def make_engine(tmp_path):
    engines = []

    def factory(**overrides):
        rec = Recorder()
        settings = Settings(**({"download_dir": str(tmp_path / "dl"), "auto_extract": False} | overrides))
        eng = Engine(settings, AccountStore(tmp_path / "accounts.json", use_keyring=False),
                     tmp_path / "queue.json", rec)
        eng.start()
        engines.append(eng)
        return eng, rec

    yield factory
    for eng in engines:
        eng.shutdown()


def links(eng, stage=None):
    return [l for p in eng.packages if stage is None or p.stage == stage for l in p.links]


def test_add_check_split_and_download(make_engine, file_server, random_bytes, tmp_path):
    a, b = random_bytes(300_000), random_bytes(200_000)
    u1 = file_server.add("urlaub.mkv", a)
    u2 = file_server.add("vortrag.mp4", b)
    eng, rec = make_engine()
    assert eng.add_links(f"Hier: {u1} und {u2}.", "").result(5) == 2
    wait_for(lambda: all(l.state == LinkState.ONLINE for l in links(eng)), message="Links nicht online")
    wait_for(lambda: len(eng.packages) == 2, message="Paket nicht nach Dateinamen aufgeteilt")
    assert sorted(p.name for p in eng.packages) == ["urlaub", "vortrag"]
    assert {l.size for l in links(eng)} == {300_000, 200_000}

    eng.confirm_packages([p.id for p in eng.packages], start=True).result(5)
    wait_for(lambda: all(l.state == LinkState.FINISHED for l in links(eng)), message="Downloads nicht fertig")
    assert (tmp_path / "dl" / "urlaub" / "urlaub.mkv").read_bytes() == a
    assert (tmp_path / "dl" / "vortrag" / "vortrag.mp4").read_bytes() == b
    assert not list((tmp_path / "dl").rglob("*.part"))
    wait_for(lambda: not eng.running, message="Engine stoppt nicht nach Abschluss")
    wait_for(lambda: "All downloads finished" in rec.notes(), timeout=2)


def test_duplicates_are_skipped(make_engine, file_server):
    url = file_server.add("x.bin", b"x" * 10)
    eng, rec = make_engine()
    eng.add_links(url, "Eins").result(5)
    assert eng.add_links(url, "Zwei").result(5) == 0
    assert len(eng.packages) == 1


def test_offline_link(make_engine, file_server):
    eng, _ = make_engine()
    eng.add_links(file_server.base + "/gibtsnicht.zip", "P").result(5)
    wait_for(lambda: links(eng)[0].state == LinkState.OFFLINE)
    eng.confirm_packages([eng.packages[0].id], start=True).result(5)
    assert links(eng)[0].state == LinkState.FAILED


def test_temporary_error_retries_then_fails(make_engine, file_server):
    url = file_server.add("busy.bin", b"", status=503)
    eng, _ = make_engine(max_retries=1)
    eng.add_links(url, "P").result(5)
    wait_for(lambda: links(eng)[0].state in (LinkState.UNKNOWN, LinkState.ONLINE))
    eng.confirm_packages([eng.packages[0].id], start=True).result(5)
    wait_for(lambda: links(eng)[0].state == LinkState.WAITING)
    link = links(eng)[0]
    link.retry_at = time.time()  # Wartezeit abkürzen
    wait_for(lambda: links(eng)[0].state == LinkState.FAILED, timeout=10)
    assert "after 1 attempts" in links(eng)[0].message


def test_existing_file_is_skipped(make_engine, file_server, tmp_path):
    url = file_server.add("da.txt", b"neu")
    target = tmp_path / "dl" / "P" / "da.txt"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"alt")
    eng, _ = make_engine()
    eng.add_links(url, "P").result(5)
    wait_for(lambda: links(eng)[0].state == LinkState.ONLINE)
    eng.confirm_packages([eng.packages[0].id], start=True).result(5)
    wait_for(lambda: links(eng)[0].state == LinkState.SKIPPED)
    assert target.read_bytes() == b"alt"


def test_stop_and_persist(make_engine, file_server, random_bytes, tmp_path):
    url = file_server.add("gross.bin", random_bytes(1_000_000))
    eng, _ = make_engine(speed_limit_kib=200)  # langsam, damit wir mittendrin stoppen
    eng.add_links(url, "P").result(5)
    wait_for(lambda: links(eng)[0].state == LinkState.ONLINE)
    eng.confirm_packages([eng.packages[0].id], start=True).result(5)
    wait_for(lambda: links(eng)[0].downloaded > 100_000, message="Download startet nicht")
    eng.stop_downloads().result(5)
    wait_for(lambda: links(eng)[0].state == LinkState.QUEUED)
    eng.shutdown()

    eng2, _ = make_engine()
    assert eng2.packages and eng2.packages[0].stage == Stage.QUEUE
    eng2.start_downloads().result(5)
    wait_for(lambda: links(eng2)[0].state == LinkState.FINISHED)
    ranges = [h.get("Range") for path, h in file_server.requests if path == "/gross.bin" and h.get("Range")]
    assert ranges, "zweiter Start hat nicht fortgesetzt"


@pytest.mark.skipif(not shutil.which("7z"), reason="7z fehlt")
def test_download_and_extract_multipart(make_engine, file_server, random_bytes, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    payload = random_bytes(350_000)
    (src / "inhalt.bin").write_bytes(payload)
    subprocess.run(["7z", "a", "-v100k", "-pgeheim", "-mhe=on", str(src / "archiv.7z"), str(src / "inhalt.bin")],
                   check=True, capture_output=True)
    volumes = sorted(p for p in src.iterdir() if p.name.startswith("archiv.7z."))
    assert len(volumes) >= 4
    urls = [file_server.add(v.name, v.read_bytes()) for v in volumes]

    eng, rec = make_engine(auto_extract=True, passwords=["falsch", "geheim"])
    eng.add_links("\n".join(urls), "").result(5)
    wait_for(lambda: links(eng) and all(l.state == LinkState.ONLINE for l in links(eng)))
    wait_for(lambda: len(eng.packages) == 1 and eng.packages[0].name == "archiv")
    eng.confirm_packages([eng.packages[0].id], start=True).result(5)
    pkg = eng.packages[0]
    wait_for(lambda: pkg.extract_state.value == "done", timeout=30,
             message=f"Entpacken nicht fertig: {pkg.extract_state} {pkg.extract_message}")
    assert (tmp_path / "dl" / "archiv" / "inhalt.bin").read_bytes() == payload
    assert pkg.passwords[0] == "geheim"


def test_watched_folder_imports_new_dlc_files(make_engine, file_server, tmp_path, monkeypatch, caplog):
    from hydradl.core import engine as engine_mod
    from hydradl.core.containers import ContainerLink, ContainerPackage

    url = file_server.add("vortrag.mp4", b"x" * 1000)
    watched = tmp_path / "browser"
    watched.mkdir()
    read = []

    async def fake_read(path, client, service_url=""):
        read.append(path.name)
        return [ContainerPackage("Vortrag", [ContainerLink(url)])]

    monkeypatch.setattr(engine_mod, "WATCH_INTERVAL", 0.05)
    monkeypatch.setattr(engine_mod, "read_container", fake_read)
    caplog.set_level(logging.INFO, logger="hydradl.core.engine")
    eng, rec = make_engine(dlc_watch_dir=str(watched))  # ausgeschaltet
    (watched / "vorher.dlc").write_bytes(b"vorher")
    time.sleep(0.3)
    assert read == []

    eng.update_settings({"dlc_watch": True}).result(5)
    wait_for(lambda: "Watching" in caplog.text, message="Ordner wird nicht beobachtet")
    (watched / "vortrag.dlc").write_bytes(b"neu")
    wait_for(lambda: [p.name for p in eng.packages] == ["Vortrag"], message="DLC nicht übernommen")
    time.sleep(0.3)
    assert read == ["vortrag.dlc"]  # vorhandene Datei bleibt außen vor, neue nur einmal
    assert any("vortrag.dlc" in note for note in rec.notes())
    assert (watched / "vortrag.dlc").exists()
