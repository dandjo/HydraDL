"""DLC-Tests mit einem selbst gebauten Container und simuliertem Entschlüsselungsdienst."""

import asyncio
import base64
import os

import httpx
import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from hydradl.core import dlc
from hydradl.core.containers import ContainerError
from hydradl.core.settings import Settings


def b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


def encrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    data += b"\x00" * (-len(data) % 16)
    enc = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return enc.update(data) + enc.finalize()


XML = f"""<dlc><header><generator><app>{b64('Test')}</app></generator></header><content>
<package name="{b64('Mein Backup')}" passwords="{b64('{"geheim","beispiel.org"}')}" comment="{b64('Kommentar')}">
  <file><url>{b64('https://ddownload.com/abcdefabcdef/backup.part1.rar')}</url>
        <filename>{b64('backup.part1.rar')}</filename><size>{b64('1048576000')}</size></file>
  <file><url>{b64('https://ddownload.com/abcdefabcde2/backup.part2.rar')}</url>
        <filename>{b64('backup.part2.rar')}</filename><size>{b64('0')}</size></file>
  <file><url>{b64('javascript:alert(1)')}</url></file>
</package>
<package name="{b64('Zweites')}"><file><url>{b64('https://example.org/x.zip')}</url></file></package>
</content></dlc>"""


def make_container(xml: str = XML) -> tuple[bytes, bytes]:
    """Baut einen DLC-Container; gibt (Dateiinhalt, rc für den Dienst) zurück."""
    data_key = os.urandom(16)
    payload = encrypt(data_key, data_key, base64.b64encode(xml.encode()))
    rc = encrypt(dlc.STATIC_KEY, dlc.STATIC_IV, data_key)  # Dienst liefert das, was zu data_key entschlüsselt
    container_key = base64.b64encode(os.urandom(66)).decode()  # 88 Zeichen
    assert len(container_key) == 88
    return (base64.b64encode(payload).decode() + container_key).encode(), rc


def client_for(rc: bytes | None, seen: list):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if rc is None:
            return httpx.Response(200, text="<rc></rc>")
        return httpx.Response(200, text=f"<rc>{base64.b64encode(rc).decode()}</rc>")
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


SERVICE = "https://dlc-key.example/service.php"  # Testadresse, die MockTransport beantwortet


def run(raw, rc, seen=None, service=SERVICE):
    async def go():
        async with client_for(rc, seen if seen is not None else []) as client:
            return await dlc.decrypt_dlc(raw, client, service)
    return asyncio.run(go())


def test_decrypt_roundtrip():
    raw, rc = make_container()
    seen = []
    packages = run(raw, rc, seen)
    assert [p.name for p in packages] == ["Mein Backup", "Zweites"]
    backup = packages[0]
    assert backup.passwords == ["geheim", "beispiel.org"]
    assert backup.comment == "Kommentar"
    assert [(l.name, l.size) for l in backup.links] == [("backup.part1.rar", 1048576000), ("backup.part2.rar", None)]
    assert backup.links[0].url == "https://ddownload.com/abcdefabcdef/backup.part1.rar"
    assert len(backup.links) == 2  # javascript:-URL verworfen
    # Der Schlüssel (letzte 88 Zeichen) geht an den Dienst
    req = seen[0]
    assert str(req.url).startswith(SERVICE + "?")
    assert req.url.params["data"] == raw.decode()[-88:]
    assert req.url.params["srcType"] == "dlc" and req.url.params["destType"] == "pylo"


def test_whitespace_and_newlines_are_ignored():
    raw, rc = make_container()
    wrapped = b"\n".join(raw[i:i + 76] for i in range(0, len(raw), 76)) + b"\r\n"
    assert len(run(wrapped, rc)) == 2


def test_without_service_address_nothing_is_sent():
    raw, rc = make_container()
    seen = []
    with pytest.raises(ContainerError, match="needs a decryption service"):
        run(raw, rc, seen, service="")
    assert seen == []


@pytest.mark.parametrize("value, stored", [
    ("", ""),
    ("  https://dlc-key.example/service.php \n", "https://dlc-key.example/service.php"),
    ("http://dlc-key.example:8080/a?b=c", "http://dlc-key.example:8080/a?b=c"),
    ("dlc-key.example/service.php", ""),
    ("ftp://dlc-key.example/", ""),
    ("https://", ""),
    ("https://dlc key.example/", ""),
    (None, ""),
])
def test_service_address_setting_is_checked(value, stored):
    assert Settings.from_dict({"dlc_service_url": value}).dlc_service_url == stored
    assert Settings().dlc_service_url == ""  # HydraDL bringt keine Adresse mit


def test_service_without_key():
    raw, _ = make_container()
    with pytest.raises(ContainerError, match="returned no key"):
        run(raw, None)


def test_wrong_key_gives_clear_error():
    raw, _ = make_container()
    with pytest.raises(ContainerError):
        run(raw, os.urandom(16))


def test_not_a_dlc():
    with pytest.raises(ContainerError, match="Not a valid DLC"):
        run(b"<html>hallo</html>", b"x" * 16)


def test_entities_rejected():
    xml = '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><dlc><content></content></dlc>'
    raw, rc = make_container(xml)
    with pytest.raises(ContainerError, match="forbidden XML"):
        run(raw, rc)


def test_single_password_and_plain_fields():
    assert dlc._passwords("nur-eins") == ["nur-eins"]
    assert dlc._passwords('{"a","b\\"c",""}') == ["a", 'b"c']
    assert dlc._text("kein base64!") == "kein base64!"
