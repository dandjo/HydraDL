"""Beobachteter Ordner: neue DLC-Dateien genau einmal melden, Vorhandenes nicht anfassen."""

from hydradl.core.watch import FolderWatch


def settle(watch):
    """Zwei Abfragen: die erste sieht die Datei, die zweite bestätigt, dass sie fertig ist."""
    return watch.poll() + watch.poll()


def test_existing_files_are_ignored_new_ones_reported_once(tmp_path):
    (tmp_path / "alt.dlc").write_bytes(b"alt")
    watch = FolderWatch(tmp_path)
    assert settle(watch) == []
    (tmp_path / "neu.dlc").write_bytes(b"neu")
    assert watch.poll() == []  # erst nach gleichbleibender Größe
    assert watch.poll() == [tmp_path / "neu.dlc"]
    assert settle(watch) == []
    assert (tmp_path / "neu.dlc").read_bytes() == b"neu"  # Datei bleibt, wo sie ist


def test_only_finished_dlc_files_count(tmp_path):
    watch = FolderWatch(tmp_path)
    (tmp_path / "liste.txt").write_text("https://example.org/a")
    (tmp_path / "container.dlc.part").write_bytes(b"halb")
    (tmp_path / "container.dlc").write_bytes(b"")  # Platzhalter des Browsers
    (tmp_path / "ordner.dlc").mkdir()
    assert settle(watch) == []
    (tmp_path / "container.dlc.part").rename(tmp_path / "container.dlc")
    (tmp_path / "GROSS.DLC").write_bytes(b"x")
    assert settle(watch) == [tmp_path / "GROSS.DLC", tmp_path / "container.dlc"]


def test_changed_or_recreated_file_counts_again(tmp_path):
    watch = FolderWatch(tmp_path)
    path = tmp_path / "a.dlc"
    path.write_bytes(b"1")
    assert settle(watch) == [path]
    path.write_bytes(b"22")
    assert settle(watch) == [path]
    path.unlink()
    assert settle(watch) == []
    path.write_bytes(b"333")
    assert settle(watch) == [path]


def test_unreadable_folder_keeps_what_is_known(tmp_path):
    folder = tmp_path / "browser"
    folder.mkdir()
    (folder / "alt.dlc").write_bytes(b"alt")
    watch = FolderWatch(folder)
    folder.rename(tmp_path / "weg")  # z. B. Netzlaufwerk kurz nicht da
    assert settle(watch) == []
    (tmp_path / "weg").rename(folder)
    assert settle(watch) == []  # die alte Datei kommt nicht als neu zurück


def test_missing_folder_at_start(tmp_path):
    folder = tmp_path / "spaeter"
    watch = FolderWatch(folder)
    assert settle(watch) == []
    folder.mkdir()
    (folder / "a.dlc").write_bytes(b"a")
    assert settle(watch) == [folder / "a.dlc"]
