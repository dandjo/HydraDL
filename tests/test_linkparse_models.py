import pytest

from hydradl.core.linkparse import extract_urls, guess_package_name, strip_archive_suffix


def test_extract_urls_from_text():
    text = """Teil 1: https://ddownload.com/abc123def456/backup.part1.rar,
    (siehe https://example.org/x_(1).zip) und nochmal https://ddownload.com/abc123def456/backup.part1.rar.
    <a href="https://ddl.to/zzz">link</a> ftp://nein.example"""
    assert extract_urls(text) == [
        "https://ddownload.com/abc123def456/backup.part1.rar",
        "https://example.org/x_(1).zip",
        "https://ddl.to/zzz",
    ]


@pytest.mark.parametrize("name,base", [
    ("backup.part01.rar", "backup"), ("backup.7z.001", "backup"), ("backup.z01", "backup"), ("backup.zip", "backup"),
    ("backup.tar.gz", "backup"), ("backup.r00", "backup"), ("Urlaub.2026.mkv", "Urlaub.2026"),
])
def test_strip_archive_suffix(name, base):
    assert strip_archive_suffix(name) == base


def test_guess_package_name():
    assert guess_package_name(["a.part1.rar", "a.part2.rar"]) == "a"
    assert guess_package_name(["Vortrag.Teil01.mp4", "Vortrag.Teil02.mp4"]) == "Vortrag.Teil0"
    assert guess_package_name([]) == "New package"


def test_tree_model_updates():
    QtCore = pytest.importorskip("PySide6.QtCore")
    from hydradl.ui.models import ID_ROLE, PackageTreeModel

    model = PackageTreeModel("queue")
    pkg = {"id": "p1", "name": "P", "stage": "queue", "total_size": 100, "total_downloaded": 50,
           "links": [{"id": "l1", "url": "u1", "name": "a.rar", "size": 60, "state": "finished"},
                     {"id": "l2", "url": "u2", "name": "b.rar", "size": 40, "state": "downloading",
                      "downloaded": 10, "speed": 5.0}]}
    model.reset([pkg, {**pkg, "id": "p2", "stage": "collector"}])
    assert model.rowCount() == 1
    top = model.index(0, 0)
    assert model.rowCount(top) == 2
    child = model.index(1, 0, top)
    assert model.parent(child) == top
    assert model.data(child, ID_ROLE) == "l2"
    status_col = [k for k, _ in model._columns].index("status")
    assert model.data(model.index(1, status_col, top)) == "Downloading"

    model.update_link("p1", {**pkg["links"][1], "state": "failed", "message": "broken"})
    assert model.data(model.index(1, status_col, top)) == "Error: broken"
    assert model.linkIdsFor(["p1"]) == ["l1", "l2"]
    assert model.packageIdsFor(["l2"]) == ["p1"]
    model.remove_link("p1", "l1")
    assert model.rowCount(model.index(0, 0)) == 1
    model.remove_package("p1")
    assert model.rowCount() == 0
