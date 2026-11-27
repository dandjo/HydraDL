"""Entpacken von Archiven (Multipart-Erkennung und 7-Zip-Anbindung).

Befunde zu 7-Zip 26.00 (verifiziert):
* Gesplittete ZIPs (``name.z01``, ``name.z02``, ``name.zip``; erzeugt mit
  ``zip -s 100k``) öffnet 7z direkt über ``name.zip`` - ein Merge mit
  ``zip -s 0`` ist nicht nötig.
* 7z entfernt absolute Pfade und ``..`` beim Entpacken selbst; Einträge wie
  ``../evil.txt`` landen innerhalb des Zielordners.
* Ohne ``-p`` fragt 7z bei Passwortbedarf auf stdin nach; deshalb wird immer
  ein ``-p`` übergeben (ggf. ein Dummy-Passwort).
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from ..i18n import _

# ---------------------------------------------------------------------------
# Gruppierung
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ArchiveGroup:
    first: str
    volumes: tuple[str, ...]
    kind: str  # "rar-part", "rar-old", "zip-split", "split", "single"
    base: str
    complete: bool


_RE_RAR_PART = re.compile(r"^(?P<base>.+)\.part(?P<n>\d+)\.rar$", re.I)
_RE_RAR_OLD = re.compile(r"^(?P<base>.+)\.(?:(?P<rar>rar)|r(?P<n>\d{2}))$", re.I)
_RE_ZIP = re.compile(r"^(?P<base>.+)\.(?:(?P<zip>zip)|z(?P<n>\d{2}))$", re.I)
_RE_SPLIT = re.compile(r"^(?P<base>.+)\.(?P<n>\d{3})$")
_RE_SINGLE = re.compile(
    r"^(?P<base>.+)\.(?:7z|tar\.gz|tar\.bz2|tar\.xz|tar|tgz|tbz2|txz)$", re.I
)
_INNER_EXT = re.compile(
    r"\.(?:zip|7z|rar|tar|tar\.gz|tar\.bz2|tar\.xz|tgz|tbz2|txz)$", re.I
)


def _consecutive(nums: Iterable[int], start: int) -> bool:
    s = sorted(set(nums))
    return bool(s) and s == list(range(start, start + len(s)))


def group_archives(names: Iterable[str]) -> list[ArchiveGroup]:
    """Gruppiert Dateinamen zu Archivsätzen (reine Funktion, ohne Dateizugriff)."""
    # Schlüssel (Familie, base.lower()) -> {"base": str, "vols": [(nr, name)]}
    sets: dict[tuple[str, str], dict] = {}

    def add(family: str, base: str, nr: int, name: str, key: str | None = None) -> None:
        k = (family, (key if key is not None else base).lower())
        entry = sets.setdefault(k, {"base": base, "vols": []})
        entry["vols"].append((nr, name))

    for name in dict.fromkeys(names):
        if m := _RE_RAR_PART.match(name):
            add("rar-part", m["base"], int(m["n"]), name)
        elif m := _RE_RAR_OLD.match(name):
            add("rar-old", m["base"], 0 if m["rar"] else int(m["n"]) + 1, name)
        elif m := _RE_ZIP.match(name):
            # .zip kommt zuletzt, wird aber als Startvolume geführt (Nr. 0)
            add("zip", m["base"], 0 if m["zip"] else int(m["n"]), name)
        elif m := _RE_SPLIT.match(name):
            full = m["base"]
            base = _INNER_EXT.sub("", full)
            add("split", base, int(m["n"]), name, key=full)
        elif m := _RE_SINGLE.match(name):
            add("single", m["base"], 0, name, key=name)

    groups: list[ArchiveGroup] = []
    for (family, _), entry in sets.items():
        vols = sorted(entry["vols"])
        nums = [n for n, _ in vols]
        base = entry["base"]
        names_sorted = tuple(n for _, n in vols)
        if family == "rar-part":
            kind = "rar-part"
            complete = 1 in nums and _consecutive(nums, 1)
        elif family == "rar-old":
            has_rar = 0 in nums
            if len(vols) == 1 and has_rar:
                kind, complete = "single", True
            else:
                kind = "rar-old"
                complete = has_rar and _consecutive(nums, 0)
        elif family == "zip":
            has_zip = 0 in nums
            if len(vols) == 1 and has_zip:
                kind, complete = "single", True
            else:
                kind = "zip-split"
                complete = has_zip and _consecutive([n for n in nums if n], 1)
        elif family == "split":
            kind = "split"
            complete = 1 in nums and _consecutive(nums, 1)
        else:
            kind, complete = "single", True
        groups.append(ArchiveGroup(names_sorted[0], names_sorted, kind, base, complete))

    groups.sort(key=lambda g: g.first)
    return groups


# ---------------------------------------------------------------------------
# 7z-Aufruf
# ---------------------------------------------------------------------------


def find_7z() -> str | None:
    """Pfad zu 7zz / 7z / 7za (in dieser Reihenfolge) oder None."""
    for exe in ("7zz", "7z", "7za"):
        if path := shutil.which(exe):
            return path
    return None


class ExtractError(Exception):
    """Allgemeiner Fehler beim Entpacken."""


class WrongPasswordError(ExtractError):
    """Kein Passwort passt bzw. Passwort erforderlich."""


class MissingVolumeError(ExtractError):
    """Ein Teilarchiv fehlt oder das Archiv endet unerwartet."""


class SevenZipNotFoundError(ExtractError):
    """7-Zip ist nicht installiert."""


@dataclass
class ArchiveInfo:
    encrypted: bool
    headers_encrypted: bool
    files: int
    total_size: int


# Passt zu keinem realen Passwort; verhindert die Passwortabfrage auf stdin.
_DUMMY_PASSWORD = "§hydradl-kein-passwort-7f3a9c2e41b8§"

_RE_PERCENT = re.compile(r"(\d{1,3})%")
_RE_SPLIT_CHUNKS = re.compile(rb"[\r\b\n]")


def _resolve(seven_zip: str | None) -> str:
    exe = seven_zip or find_7z()
    if not exe:
        raise SevenZipNotFoundError(
            _("7-Zip was not found. Please install the 7zip package (7z/7zz).")
        )
    return exe


async def _run(
    exe: str, args: Sequence[str], on_percent: Callable[[int], None] | None = None
) -> tuple[int, str]:
    """Startet 7z, liefert (Exitcode, Ausgabe). Bei Abbruch wird der Prozess beendet."""
    env = dict(os.environ, LC_ALL="C.UTF-8", LANG="C.UTF-8")
    try:
        proc = await asyncio.create_subprocess_exec(
            exe,
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=env,
        )
    except OSError as exc:
        raise SevenZipNotFoundError(_("7-Zip could not be started: {error}").format(error=exc)) from exc

    chunks: list[bytes] = []
    pending = b""
    try:
        assert proc.stdout is not None
        while data := await proc.stdout.read(65536):
            chunks.append(data)
            if on_percent is not None:
                pending += data
                parts = _RE_SPLIT_CHUNKS.split(pending)
                pending = parts.pop()
                for part in parts:
                    if m := _RE_PERCENT.search(part.decode("utf-8", "replace")):
                        on_percent(min(int(m[1]), 100))
        if on_percent is not None and pending:
            if m := _RE_PERCENT.search(pending.decode("utf-8", "replace")):
                on_percent(min(int(m[1]), 100))
        rc = await proc.wait()
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await asyncio.shield(proc.wait())
    return rc, b"".join(chunks).decode("utf-8", "replace")


def _classify(rc: int, out: str, action: str) -> ExtractError:
    low = out.lower()
    if "wrong password" in low:
        return WrongPasswordError(
            _("Password required or wrong (the archive is encrypted)")
        )
    if any(
        s in low
        for s in (
            "missing volume",
            "unexpected end of archive",
            "cannot find volume",
            "can not find volume",
        )
    ):
        return MissingVolumeError(
            _("A part of the archive is missing or the archive is incomplete")
        )
    if rc == 255:
        return ExtractError({
            "read": _("Reading the archive was aborted"),
            "check": _("The password check was aborted"),
        }.get(action) or _("Extraction was aborted"))
    if rc == 8:
        return ExtractError({
            "read": _("Reading the archive failed because of insufficient memory"),
            "check": _("The password check failed because of insufficient memory"),
        }.get(action) or _("Extraction failed because of insufficient memory"))
    lines = [
        ln.strip()
        for ln in re.split(r"[\r\b\n]", out)
        if "error" in ln.lower() and ln.strip()
    ]
    if action == "read":
        text = _("Reading the archive failed: {detail}") if lines else _("Reading the archive failed (exit code {detail})")
    elif action == "check":
        text = _("The password check failed: {detail}") if lines else _("The password check failed (exit code {detail})")
    else:
        text = _("Extraction failed: {detail}") if lines else _("Extraction failed (exit code {detail})")
    return ExtractError(text.format(detail=lines[-1] if lines else rc))


# ---------------------------------------------------------------------------
# Probe
# ---------------------------------------------------------------------------


def _parse_listing(out: str) -> tuple[ArchiveInfo, list[tuple[str, int]]]:
    """Parst `7z l -slt`; liefert Info und verschlüsselte Dateien (Name, Größe)."""
    _, sep, body = out.partition("\n----------")
    files = total = 0
    encrypted = False
    enc_files: list[tuple[str, int]] = []
    if sep:
        for block in re.split(r"\n\s*\n", body):
            props: dict[str, str] = {}
            for line in block.splitlines():
                key, eq, val = line.partition(" = ")
                if eq:
                    props[key.strip()] = val.strip()
            if "Path" not in props:
                continue
            attr = props.get("Attributes", "")
            is_dir = props.get("Folder") == "+" or (
                bool(attr) and ("D" in attr.split()[0] or attr.split()[-1].startswith("d"))
            )
            if is_dir:
                continue
            try:
                size = int(props.get("Size") or 0)
            except ValueError:
                size = 0
            files += 1
            total += size
            if props.get("Encrypted") == "+":
                encrypted = True
                enc_files.append((props["Path"], size))
    return ArchiveInfo(encrypted, False, files, total), enc_files


async def _list(
    exe: str, archive: Path, password: str
) -> tuple[ArchiveInfo, list[tuple[str, int]]]:
    rc, out = await _run(
        exe, ["l", "-slt", "-y", "-sccUTF-8", f"-p{password}", "--", str(archive)]
    )
    if rc not in (0, 1):
        raise _classify(rc, out, "read")
    return _parse_listing(out)


async def probe(
    archive: Path, password: str | None = None, *, seven_zip: str | None = None
) -> ArchiveInfo:
    """Liest den Archivinhalt (`7z l -slt`) und liefert Eckdaten."""
    return (await _probe(archive, password, seven_zip))[0]


async def _probe(archive: Path, password: str | None, seven_zip: str | None):
    exe = _resolve(seven_zip)
    try:
        info, enc = await _list(exe, archive, _DUMMY_PASSWORD)
    except WrongPasswordError:
        if not password:
            raise WrongPasswordError(
                _("The file list is encrypted; a password is required")
            ) from None
        info, enc = await _list(exe, archive, password)
        info.encrypted = True
        info.headers_encrypted = True
    return info, enc


async def find_password(
    archive: Path, candidates: Sequence[str], *, seven_zip: str | None = None
) -> str | None:
    """None bei unverschlüsseltem Archiv, sonst das erste passende Passwort."""
    exe = _resolve(seven_zip)
    cands = [c for c in dict.fromkeys(candidates) if c]
    try:
        info, enc = await _probe(archive, None, exe)
    except WrongPasswordError:
        for cand in cands:
            try:
                await _list(exe, archive, cand)
                return cand
            except WrongPasswordError:
                continue
        raise WrongPasswordError(
            _("No known password matches the encrypted archive data")
        ) from None
    if not info.encrypted:
        return None
    nonempty = [e for e in enc if e[1] > 0]
    if not nonempty:
        return None
    target = min(nonempty, key=lambda e: e[1])[0]
    for cand in cands:
        rc, out = await _run(
            exe,
            ["t", "-y", "-spd", "-sccUTF-8", f"-p{cand}", "--", str(archive), target],
        )
        if rc in (0, 1):
            return cand
        err = _classify(rc, out, "check")
        if isinstance(err, WrongPasswordError):
            continue
        raise err
    raise WrongPasswordError(_("No known password matches the archive"))


# ---------------------------------------------------------------------------
# Entpacken
# ---------------------------------------------------------------------------

_OVERWRITE = {"overwrite": "-aoa", "skip": "-aos", "rename": "-aou"}


async def extract(
    archive: Path,
    dest: Path,
    *,
    passwords: Sequence[str] = (),
    overwrite: str = "overwrite",
    progress: Callable[[float], None] | None = None,
    seven_zip: str | None = None,
) -> str | None:
    """Entpackt `archive` (erstes Volume) nach `dest`; liefert das benutzte Passwort."""
    if overwrite not in _OVERWRITE:
        raise ExtractError(_("Unknown overwrite mode: {mode}").format(mode=repr(overwrite)))
    exe = _resolve(seven_zip)
    password = await find_password(archive, passwords, seven_zip=exe)
    dest.mkdir(parents=True, exist_ok=True)

    last = 0.0

    def report(value: float) -> None:
        nonlocal last
        if progress is not None and value >= last:
            last = value
            progress(value)

    report(0.0)
    rc, out = await _run(
        exe,
        [
            "x",
            "-y",
            "-bsp1",
            "-bso1",
            "-bse1",
            "-sccUTF-8",
            _OVERWRITE[overwrite],
            f"-o{dest}",
            f"-p{password or _DUMMY_PASSWORD}",
            "--",
            str(archive),
        ],
        on_percent=lambda p: report(p / 100),
    )
    if rc not in (0, 1):
        raise _classify(rc, out, "extract")
    report(1.0)
    return password
