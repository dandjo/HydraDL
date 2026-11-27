"""Tests for hydradl.core.extract."""

from __future__ import annotations

import asyncio
import os
import shutil
import stat
import subprocess
import zipfile
from pathlib import Path

import pytest

from hydradl.core.extract import (
    ArchiveGroup,
    ExtractError,
    MissingVolumeError,
    WrongPasswordError,
    extract,
    find_7z,
    find_password,
    group_archives,
    probe,
)

SZ = find_7z()
ZIP = shutil.which("zip")
need_7z = pytest.mark.skipif(SZ is None, reason="7z missing")
need_zip = pytest.mark.skipif(SZ is None or ZIP is None, reason="7z/zip missing")


def g(names):
    return {x.first: x for x in group_archives(names)}


#------------------------------------------------------------------- Grouping


def test_rar_part_variants():
    for w in (1, 2, 3):
        names = [f"backup.part{i:0{w}d}.rar" for i in (1, 2, 10, 3)]
        (grp,) = group_archives(names)
        assert grp.kind == "rar-part" and grp.complete is False  # 4..9 missing
        assert grp.first == f"backup.part{1:0{w}d}.rar"
        assert grp.base == "backup"
        assert grp.volumes[:2] == tuple(f"backup.part{i:0{w}d}.rar" for i in (1, 2))
        assert grp.volumes[-1] == f"backup.part{10:0{w}d}.rar"
    (grp,) = group_archives([f"a.part{i:02d}.rar" for i in range(1, 11)][::-1])
    assert grp.complete and grp.volumes[1] == "a.part02.rar" and grp.volumes[-1] == "a.part10.rar"


def test_rar_part_missing_first():
    (grp,) = group_archives(["a.part2.rar", "a.part3.rar"])
    assert not grp.complete and grp.first == "a.part2.rar"


def test_rar_old():
    (grp,) = group_archives(["m.r01", "m.rar", "m.r00", "m.r02"])
    assert grp.kind == "rar-old" and grp.first == "m.rar" and grp.complete
    assert grp.volumes == ("m.rar", "m.r00", "m.r01", "m.r02")
    (grp,) = group_archives(["m.rar", "m.r00", "m.r02"])
    assert not grp.complete
    (grp,) = group_archives(["m.r00", "m.r01"])
    assert grp.kind == "rar-old" and not grp.complete and grp.first == "m.r00"


def test_rar_single_and_part_not_misclassified():
    (grp,) = group_archives(["x.rar"])
    assert grp.kind == "single" and grp.complete and grp.base == "x"
    groups = group_archives(["x.part1.rar", "x.part2.rar"])
    assert len(groups) == 1 and groups[0].kind == "rar-part"


def test_zip_split_and_single():
    (grp,) = group_archives(["a.z02", "a.zip", "a.z01"])
    assert grp.kind == "zip-split" and grp.first == "a.zip" and grp.complete
    assert grp.volumes == ("a.zip", "a.z01", "a.z02")
    (grp,) = group_archives(["a.zip", "a.z01", "a.z03"])
    assert not grp.complete
    (grp,) = group_archives(["a.z01", "a.z02"])
    assert grp.kind == "zip-split" and not grp.complete and grp.first == "a.z01"
    (grp,) = group_archives(["a.zip"])
    assert grp.kind == "single" and grp.complete


def test_split():
    (grp,) = group_archives(["backup.7z.002", "backup.7z.001", "backup.7z.003"])
    assert grp.kind == "split" and grp.first == "backup.7z.001" and grp.base == "backup"
    assert grp.complete
    (grp,) = group_archives(["backup.zip.001", "backup.zip.003"])
    assert not grp.complete and grp.base == "backup"
    (grp,) = group_archives(["raw.001", "raw.002"])
    assert grp.base == "raw" and grp.complete
    (grp,) = group_archives(["raw.002", "raw.003"])
    assert not grp.complete and grp.first == "raw.002"


def test_single_kinds():
    names = ["a.7z", "b.tar", "c.tar.gz", "d.tgz", "e.tar.bz2", "f.tar.xz"]
    groups = group_archives(names)
    assert {x.first for x in groups} == set(names)
    assert all(x.kind == "single" and x.complete for x in groups)
    assert {x.base for x in groups} == {"a", "b", "c", "d", "e", "f"}


def test_ignored():
    assert group_archives(["a.txt", "backup.part1.exe", "x.gz", "y.bz2", "z.xz", "n.mkv"]) == []


def test_mixed_case_and_sets():
    names = ["Backup.PART1.RAR", "Backup.Part2.rar", "Foo.ZIP", "Foo.Z01", "bar.7Z", "readme.txt"]
    groups = group_archives(names)
    assert [x.first for x in groups] == sorted(x.first for x in groups)
    d = {x.first: x for x in groups}
    assert d["Backup.PART1.RAR"].volumes == ("Backup.PART1.RAR", "Backup.Part2.rar")
    assert d["Backup.PART1.RAR"].complete
    assert d["Foo.ZIP"].kind == "zip-split" and d["Foo.ZIP"].volumes == ("Foo.ZIP", "Foo.Z01")
    assert d["bar.7Z"].kind == "single"
    assert isinstance(groups[0], ArchiveGroup)


def test_two_sets_same_dir():
    groups = group_archives(["a.part1.rar", "b.part1.rar", "a.part2.rar", "b.part2.rar"])
    assert [x.base for x in groups] == ["a", "b"]


#------------------------------------------------------------- real archives


def sh(*args, cwd):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True)


def rnd(path: Path, size: int) -> Path:
    path.write_bytes(os.urandom(size))
    return path


@pytest.fixture
def src(tmp_path):
    d = tmp_path / "src"
    d.mkdir()
    rnd(d / "data.bin", 350_000)
    (d / "hello.txt").write_text("Hello world\n")
    return d


@pytest.fixture
def out(tmp_path):
    return tmp_path / "out"


def same(out: Path, src: Path):
    for f in ("data.bin", "hello.txt"):
        assert (out / f).read_bytes() == (src / f).read_bytes()


def mk(tmp_path, *args):
    arc = tmp_path / "arc"
    arc.mkdir(exist_ok=True)
    return arc


@need_7z
def test_plain_zip(tmp_path, src, out):
    arc = mk(tmp_path)
    sh(SZ, "a", "-tzip", str(arc / "p.zip"), "data.bin", "hello.txt", cwd=src)
    info = asyncio.run(probe(arc / "p.zip"))
    assert (info.encrypted, info.headers_encrypted, info.files) == (False, False, 2)
    assert info.total_size == 350_000 + len("Hello world\n")
    calls = []
    pw = asyncio.run(extract(arc / "p.zip", out, passwords=["x"], progress=calls.append))
    assert pw is None
    same(out, src)
    assert calls[0] == 0.0 and calls[-1] == 1.0 and calls == sorted(calls)


@need_7z
def test_zip_password(tmp_path, src, out):
    arc = mk(tmp_path)
    z = arc / "pw.zip"
    sh(SZ, "a", "-tzip", "-psecret", str(z), "data.bin", "hello.txt", cwd=src)
    info = asyncio.run(probe(z))
    assert info.encrypted and not info.headers_encrypted
    assert asyncio.run(find_password(z, ["", "wrong", "wrong", "secret"])) == "secret"
    assert asyncio.run(extract(z, out, passwords=["wrong", "secret"])) == "secret"
    same(out, src)
    with pytest.raises(WrongPasswordError):
        asyncio.run(extract(z, tmp_path / "o2", passwords=["wrong"]))
    with pytest.raises(WrongPasswordError):
        asyncio.run(extract(z, tmp_path / "o3"))
    with pytest.raises(WrongPasswordError):
        asyncio.run(find_password(z, []))


@need_7z
def test_7z_encrypted_headers(tmp_path, src, out):
    arc = mk(tmp_path)
    z = arc / "h.7z"
    sh(SZ, "a", "-t7z", "-mhe=on", "-psecret", str(z), "data.bin", "hello.txt", cwd=src)
    with pytest.raises(WrongPasswordError):
        asyncio.run(probe(z))
    info = asyncio.run(probe(z, "secret"))
    assert info.headers_encrypted and info.encrypted and info.files == 2
    assert asyncio.run(find_password(z, ["wrong", "secret"])) == "secret"
    with pytest.raises(WrongPasswordError):
        asyncio.run(find_password(z, ["wrong"]))
    with pytest.raises(WrongPasswordError):
        asyncio.run(find_password(z, []))
    assert asyncio.run(extract(z, out, passwords=["wrong", "secret"])) == "secret"
    same(out, src)


@need_7z
def test_7z_split_and_missing(tmp_path, src, out):
    arc = mk(tmp_path)
    sh(SZ, "a", "-t7z", "-mx0", "-v100k", str(arc / "s.7z"), "data.bin", "hello.txt", cwd=src)
    names = sorted(p.name for p in arc.iterdir())
    assert len(names) >= 3 and names[0] == "s.7z.001"
    (grp,) = group_archives(names)
    assert grp.kind == "split" and grp.complete and grp.first == "s.7z.001"
    calls = []
    assert asyncio.run(extract(arc / grp.first, out, progress=calls.append)) is None
    same(out, src)
    assert calls[-1] == 1.0
    (arc / "s.7z.002").unlink()
    with pytest.raises(MissingVolumeError):
        asyncio.run(extract(arc / grp.first, tmp_path / "o2"))


@need_zip
def test_zip_split(tmp_path, src, out):
    arc = mk(tmp_path)
    sh(ZIP, "-q", "-s", "100k", str(arc / "z.zip"), "data.bin", "hello.txt", cwd=src)
    names = sorted(p.name for p in arc.iterdir())
    assert "z.z01" in names
    (grp,) = group_archives(names)
    assert grp.kind == "zip-split" and grp.complete and grp.first == "z.zip"
    # 7z opens the split ZIP directly via .zip
    assert asyncio.run(extract(arc / "z.zip", out)) is None
    same(out, src)
    (arc / "z.z02").unlink()
    with pytest.raises(ExtractError):
        asyncio.run(extract(arc / "z.zip", tmp_path / "o2"))


@need_7z
def test_overwrite_modes(tmp_path, src, out):
    arc = mk(tmp_path)
    z = arc / "o.zip"
    sh(SZ, "a", "-tzip", str(z), "hello.txt", cwd=src)
    out.mkdir()
    (out / "hello.txt").write_text("alt")
    asyncio.run(extract(z, out, overwrite="skip"))
    assert (out / "hello.txt").read_text() == "alt"
    asyncio.run(extract(z, out, overwrite="rename"))
    assert len(list(out.iterdir())) == 2
    asyncio.run(extract(z, out, overwrite="overwrite"))
    assert (out / "hello.txt").read_text() == "Hello world\n"
    with pytest.raises(ExtractError):
        asyncio.run(extract(z, out, overwrite="bogus"))


@need_7z
def test_path_traversal(tmp_path):
    z = tmp_path / "evil.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("../evil.txt", "x")
        zf.writestr("/abs_evil.txt", "y")
        zf.writestr("a/../../evil2.txt", "z")
        zf.writestr("ok/f.txt", "ok")
    dest = tmp_path / "work" / "dest"
    asyncio.run(extract(z, dest))
    assert (dest / "ok" / "f.txt").exists()
    outside = [p for p in tmp_path.rglob("*") if dest not in p.parents and p != dest]
    assert not any(p.name.startswith(("evil", "abs_evil")) for p in outside if p != z)
    assert not (tmp_path / "evil.txt").exists() and not (tmp_path / "work" / "evil.txt").exists()
    assert not Path("/abs_evil.txt").exists()


def test_cancel_kills_process(tmp_path):
    fake = tmp_path / "fake7z"
    pidfile = tmp_path / "pid"
    fake.write_text(f"#!/bin/sh\necho $$ > {pidfile}\nexec sleep 60\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)

    async def main():
        task = asyncio.create_task(
            extract(tmp_path / "x.zip", tmp_path / "d", seven_zip=str(fake))
        )
        for _ in range(100):
            if pidfile.exists() and pidfile.read_text().strip():
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return int(pidfile.read_text())

    pid = asyncio.run(main())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_missing_7z(tmp_path):
    from hydradl.core.extract import SevenZipNotFoundError

    with pytest.raises(SevenZipNotFoundError):
        asyncio.run(probe(tmp_path / "a.zip", seven_zip=str(tmp_path / "nix")))
