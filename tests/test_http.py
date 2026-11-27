import asyncio

import pytest

from hydradl.core.http import (PART_SUFFIX, download_file, filename_from_disposition, make_client,
                               sanitize_filename, unique_path)
from hydradl.hosters.base import DirectDownload, FileOfflineError, TemporaryError


def run(coro):
    return asyncio.run(coro)


async def _download(url, folder, name="", **kw):
    seen = []
    async with make_client() as client:
        result = await download_file(client, DirectDownload(url=url, **kw), folder, name,
                                     progress=lambda d, t: seen.append((d, t)))
    return result, seen


def test_full_download(file_server, tmp_path, random_bytes):
    data = random_bytes(700_000)
    url = file_server.add("a.bin", data)
    (part, name, size), seen = run(_download(url, tmp_path, "a.bin"))
    assert part == tmp_path / ("a.bin" + PART_SUFFIX)
    assert part.read_bytes() == data and size == len(data) and name == "a.bin"
    assert seen[-1] == (len(data), len(data))


def test_resume_uses_range(file_server, tmp_path, random_bytes):
    data = random_bytes(500_000)
    url = file_server.add("b.bin", data)
    (tmp_path / ("b.bin" + PART_SUFFIX)).write_bytes(data[:123_456])
    (part, _, size), _ = run(_download(url, tmp_path, "b.bin"))
    assert part.read_bytes() == data
    assert file_server.requests[-1][1].get("Range") == "bytes=123456-"


def test_server_without_range_restarts(file_server, tmp_path, random_bytes):
    data = random_bytes(200_000)
    url = file_server.add("c.bin", data, ranges=False)
    (tmp_path / ("c.bin" + PART_SUFFIX)).write_bytes(b"x" * 5000)
    (part, _, _), _ = run(_download(url, tmp_path, "c.bin"))
    assert part.read_bytes() == data


def test_already_complete_part_416(file_server, tmp_path, random_bytes):
    data = random_bytes(10_000)
    url = file_server.add("d.bin", data)
    (tmp_path / ("d.bin" + PART_SUFFIX)).write_bytes(data)
    (part, _, size), _ = run(_download(url, tmp_path, "d.bin"))
    assert size == len(data) and part.read_bytes() == data


def test_broken_connection_then_resume(file_server, tmp_path, random_bytes):
    data = random_bytes(400_000)
    url = file_server.add("e.bin", data, cut=150_000)
    with pytest.raises(TemporaryError):
        run(_download(url, tmp_path, "e.bin"))
    part = tmp_path / ("e.bin" + PART_SUFFIX)
    assert part.stat().st_size == 150_000
    (part, _, _), _ = run(_download(url, tmp_path, "e.bin"))
    assert part.read_bytes() == data


def test_404_is_offline(file_server, tmp_path):
    with pytest.raises(FileOfflineError):
        run(_download(file_server.base + "/missing", tmp_path, "x"))


def test_name_from_content_disposition(file_server, tmp_path):
    url = file_server.add("dl", b"hello", disposition="attachment; filename*=UTF-8''Gr%C3%BC%C3%9Fe.txt")
    (part, name, _), _ = run(_download(url, tmp_path, ""))
    assert name == "Grüße.txt" and part.name == "Grüße.txt" + PART_SUFFIX


def test_html_instead_of_file_is_temporary(file_server, tmp_path):
    url = file_server.add("page", b"<html>login</html>", type="text/html")
    with pytest.raises(TemporaryError):
        run(_download(url, tmp_path, "holiday.mkv"))


def test_sanitize_filename():
    assert sanitize_filename("../../etc/passwd") == "_.._etc_passwd"
    assert sanitize_filename("..") == "download"
    assert sanitize_filename("a\x00b/c\\d") == "a_b_c_d"
    long = "ä" * 300 + ".part01.rar"
    cleaned = sanitize_filename(long)
    assert cleaned.endswith(".rar") and len((cleaned + PART_SUFFIX).encode()) <= 255


def test_disposition_plain():
    assert filename_from_disposition('attachment; filename="a b.zip"') == "a b.zip"
    assert filename_from_disposition(None) is None


def test_unique_path(tmp_path):
    (tmp_path / "x.zip").write_text("1")
    (tmp_path / "x (1).zip").write_text("2")
    assert unique_path(tmp_path / "x.zip").name == "x (2).zip"
