"""DLC-Container entschlüsseln.

Aufbau (vgl. pyLoad ``plugins/containers/DLC.py``):
  * Dateiinhalt = Base64-Text; die letzten 88 Zeichen sind der Container-Schlüssel,
    der Rest die verschlüsselten Daten.
  * Der Schlüssel geht an den DLC-Entschlüsselungsdienst, Antwort ``<rc>…</rc>``. Dessen Adresse ist eine
    Einstellung (``dlc_service_url``); HydraDL bringt keine mit.
  * rc (Base64, erste 16 Byte) mit AES-128-CBC und festem Schlüssel/IV entschlüsseln
    → ergibt Schlüssel = IV für die Daten.
  * Daten mit AES-128-CBC entschlüsseln → Base64 → XML.
Im XML sind Paketname, Passwörter, Kommentar, URL, Dateiname und Größe Base64-kodiert.
"""

from __future__ import annotations

import base64
import binascii
import logging
import re
import xml.etree.ElementTree as ET

import httpx
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from ..i18n import _
from .containers import ContainerError, ContainerLink, ContainerPackage

log = logging.getLogger(__name__)

STATIC_KEY = b"cb99b5cbc24db398"
STATIC_IV = b"9bc24cb995cb8db3"
KEY_LENGTH = 88


def _aes_cbc_decrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    if len(data) % 16:
        data = data[: len(data) - len(data) % 16]
    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    return decryptor.update(data) + decryptor.finalize()


def _b64(data: bytes | str) -> bytes:
    """Nachsichtiges Base64 (fehlendes Padding, Zeilenumbrüche, Füllbytes)."""
    if isinstance(data, str):
        data = data.encode("ascii", "ignore")
    data = re.sub(rb"[^A-Za-z0-9+/=_-]", b"", data).rstrip(b"=")
    data += b"=" * (-len(data) % 4)
    if b"-" in data or b"_" in data:
        return base64.urlsafe_b64decode(data)
    return base64.b64decode(data)


def _text(value: str | None) -> str:
    """Base64-Feld → Text; ist es kein Base64, den Rohtext zurückgeben."""
    if not value:
        return ""
    value = value.strip()
    try:
        return _b64(value).decode("utf-8").strip()
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return value


def _passwords(raw: str) -> list[str]:
    """Paketpasswörter: entweder ``{"pw1","pw2"}`` (Liste) oder ein einzelnes Passwort."""
    raw = raw.strip()
    if not raw:
        return []
    if raw.startswith("{") and raw.endswith("}"):
        found = [m.replace('\\"', '"') for m in re.findall(r'"((?:[^"\\]|\\.)*)"', raw)]
        return [p for p in dict.fromkeys(found) if p]
    return [raw]


def split_container(raw: bytes) -> tuple[str, bytes]:
    """Trennt Schlüssel (88 Zeichen) und verschlüsselte Daten."""
    text = re.sub(rb"\s+", b"", raw)
    if len(text) <= KEY_LENGTH or not re.fullmatch(rb"[A-Za-z0-9+/=]+", text):
        raise ContainerError(_("Not a valid DLC file (no Base64 content)"))
    text += b"=" * (-len(text) % 4)
    key = text[-KEY_LENGTH:].decode("ascii")
    try:
        data = base64.b64decode(text[:-KEY_LENGTH])
    except binascii.Error as exc:
        raise ContainerError(_("DLC file is corrupted (Base64)")) from exc
    return key, data


async def fetch_rc(client: httpx.AsyncClient, key: str, service_url: str) -> bytes:
    params = {"srcType": "dlc", "destType": "pylo", "data": key}
    resp = await client.get(service_url, params=params, timeout=30)
    if resp.status_code != 200:
        raise ContainerError(_("DLC service is not responding (HTTP {code}) – try again later").format(code=resp.status_code))
    m = re.search(r"<rc>(.+?)</rc>", resp.text, re.S)
    if not m:
        raise ContainerError(_("DLC service returned no key – container invalid or service malfunctioning"))
    try:
        return _b64(m.group(1))[:16]
    except binascii.Error as exc:
        raise ContainerError(_("DLC service returned an unreadable key")) from exc


def decrypt_payload(data: bytes, rc: bytes) -> str:
    """Entschlüsselt die Containerdaten mit dem Dienst-Schlüssel zu XML-Text."""
    if len(rc) != 16:
        raise ContainerError(_("DLC service returned an incomplete key"))
    key = _aes_cbc_decrypt(STATIC_KEY, STATIC_IV, rc)
    plain = _aes_cbc_decrypt(key, key, data)
    try:
        xml = _b64(plain).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError) as exc:
        raise ContainerError(
            _("DLC could not be decrypted – the DLC service may have reached a limit, try again later")) from exc
    if "<dlc" not in xml and "<content" not in xml:
        raise ContainerError(_("DLC decrypted, but the content is not DLC XML"))
    return xml


def parse_xml(xml: str) -> list[ContainerPackage]:
    if "<!DOCTYPE" in xml or "<!ENTITY" in xml:
        raise ContainerError(_("DLC content contains forbidden XML declarations"))
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ContainerError(_("DLC content is not valid XML ({error})").format(error=exc)) from exc
    content = root if root.tag == "content" else root.find("content")
    if content is None:
        raise ContainerError(_("DLC contains no packages"))
    packages: list[ContainerPackage] = []
    for pnode in content.iter("package"):
        pkg = ContainerPackage(
            name=_text(pnode.get("name")),
            passwords=_passwords(_text(pnode.get("passwords"))),
            comment=_text(pnode.get("comment")),
        )
        for fnode in pnode.iter("file"):
            url = _text(fnode.findtext("url"))
            if not re.match(r"https?://", url, re.I):
                continue
            size_text = _text(fnode.findtext("size"))
            pkg.links.append(ContainerLink(
                url=url,
                name=_text(fnode.findtext("filename")),
                size=int(size_text) if size_text.isdigit() and int(size_text) > 0 else None,
            ))
        packages.append(pkg)
    return packages


async def decrypt_dlc(raw: bytes, client: httpx.AsyncClient, service_url: str) -> list[ContainerPackage]:
    """``service_url``: Adresse des DLC-Entschlüsselungsdienstes aus den Einstellungen."""
    key, data = split_container(raw)
    if not service_url:
        raise ContainerError(_("DLC import needs a decryption service – enter its address in the settings"))
    rc = await fetch_rc(client, key, service_url)
    packages = parse_xml(decrypt_payload(data, rc))
    if not any(p.links for p in packages):
        raise ContainerError(_("DLC contains no links"))
    log.info("DLC: %d packages, %d links", len(packages), sum(len(p.links) for p in packages))
    return packages
