"""DiskState notices files changed by other programs (#92)."""

import os

from bibtui.utils.filestate import DiskState


def test_unchanged(tmp_path) -> None:
    path = tmp_path / "a.bib"
    path.write_text("one")
    assert not DiskState.of(str(path)).changed()


def test_content_change(tmp_path) -> None:
    path = tmp_path / "a.bib"
    path.write_text("one")
    state = DiskState.of(str(path))
    path.write_text("one two")
    assert state.changed()
    assert state.changed()  # stays changed until a new snapshot


def test_same_size_change_is_noticed(tmp_path) -> None:
    path = tmp_path / "a.bib"
    path.write_text("aaa")
    state = DiskState.of(str(path))
    st = os.stat(path)
    path.write_text("bbb")
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    assert state.changed()


def test_touch_without_content_change(tmp_path) -> None:
    path = tmp_path / "a.bib"
    path.write_text("one")
    state = DiskState.of(str(path))
    st = os.stat(path)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    assert not state.changed()
    assert state.stat == (os.stat(path).st_mtime_ns, os.stat(path).st_size)


def test_deleted_file_counts_as_changed(tmp_path) -> None:
    path = tmp_path / "a.bib"
    path.write_text("one")
    state = DiskState.of(str(path))
    path.unlink()
    assert state.changed()
