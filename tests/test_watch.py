"""Watched folder: report new DLC files exactly once, leave existing ones alone."""

from hydradl.core.watch import FolderWatch


def settle(watch):
    """Two polls: the first sees the file, the second confirms that it is finished."""
    return watch.poll() + watch.poll()


def test_existing_files_are_ignored_new_ones_reported_once(tmp_path):
    (tmp_path / "alt.dlc").write_bytes(b"alt")
    watch = FolderWatch(tmp_path)
    assert settle(watch) == []
    (tmp_path / "new.dlc").write_bytes(b"new")
    assert watch.poll() == []  # only after the size stays the same
    assert watch.poll() == [tmp_path / "new.dlc"]
    assert settle(watch) == []
    assert (tmp_path / "new.dlc").read_bytes() == b"new"  # the file stays where it is


def test_only_finished_dlc_files_count(tmp_path):
    watch = FolderWatch(tmp_path)
    (tmp_path / "list.txt").write_text("https://example.org/a")
    (tmp_path / "container.dlc.part").write_bytes(b"half")
    (tmp_path / "container.dlc").write_bytes(b"")  # the browser's placeholder
    (tmp_path / "folder.dlc").mkdir()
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
    folder.rename(tmp_path / "gone")  # e.g. a network drive briefly unavailable
    assert settle(watch) == []
    (tmp_path / "gone").rename(folder)
    assert settle(watch) == []  # the old file does not come back as new


def test_missing_folder_at_start(tmp_path):
    folder = tmp_path / "later"
    watch = FolderWatch(folder)
    assert settle(watch) == []
    folder.mkdir()
    (folder / "a.dlc").write_bytes(b"a")
    assert settle(watch) == [folder / "a.dlc"]
