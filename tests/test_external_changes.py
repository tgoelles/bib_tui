"""The TUI notices when another program changes the open .bib file (#92).

Saving patches the file on disk from the TUI's copy, so without this an entry
added meanwhile by the CLI, an agent or ``git pull`` would be dropped.
"""

from pathlib import Path

from textual.widgets import DataTable

from bibtui.app import BibTuiApp
from bibtui.widgets.entry_list import EntryList
from bibtui.widgets.modals import FileChangedModal

SOURCE = """\
@article{Alpha2020,
  title = {First},
  year = {2020},
}

@article{Beta2021,
  title = {Second},
  year = {2021},
}
"""

ADDED = """
@article{Gamma2022,
  title = {Added by an agent},
  year = {2022},
}
"""


def _bib(tmp_path: Path) -> Path:
    path = tmp_path / "lib.bib"
    path.write_text(SOURCE, encoding="utf-8")
    return path


def _add_externally(path: Path) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(ADDED)


def _keys(app) -> list[str]:
    return [e.key for e in app._entries]


async def _select(app, pilot, key: str) -> None:
    el = app.query_one(EntryList)
    idx = next(i for i, e in enumerate(el._filtered) if e.key == key)
    app.query_one(DataTable).move_cursor(row=idx)
    app.query_one(DataTable).focus()
    await pilot.pause()


async def test_clean_library_reloads_and_keeps_cursor(tmp_path) -> None:
    path = _bib(tmp_path)
    app = BibTuiApp(str(path))
    async with app.run_test() as pilot:
        await pilot.pause()
        await _select(app, pilot, "Beta2021")
        _add_externally(path)
        app._check_disk()
        await pilot.pause()
        assert _keys(app) == ["Alpha2020", "Beta2021", "Gamma2022"]
        assert app.query_one(EntryList).selected_entry.key == "Beta2021"
        assert not app._dirty


async def test_no_change_no_reload(tmp_path) -> None:
    path = _bib(tmp_path)
    app = BibTuiApp(str(path))
    async with app.run_test() as pilot:
        await pilot.pause()
        before = app._entries
        app._check_disk()
        assert app._entries is before


async def test_own_write_is_not_an_external_change(tmp_path) -> None:
    path = _bib(tmp_path)
    app = BibTuiApp(str(path))
    async with app.run_test() as pilot:
        await pilot.pause()
        await _select(app, pilot, "Alpha2020")
        await pilot.press("3")
        await pilot.press("w")
        await pilot.pause()
        assert not isinstance(app.screen, FileChangedModal)
        before = app._entries
        app._check_disk()
        assert app._entries is before


async def test_dirty_library_is_not_reloaded_and_warns_once(tmp_path) -> None:
    path = _bib(tmp_path)
    app = BibTuiApp(str(path))
    async with app.run_test() as pilot:
        await pilot.pause()
        await _select(app, pilot, "Alpha2020")
        await pilot.press("3")
        _add_externally(path)
        app._check_disk()
        app._check_disk()
        await pilot.pause()
        assert _keys(app) == ["Alpha2020", "Beta2021"]
        assert app._dirty
        warnings = [n for n in app._notifications if "changed by another" in n.message]
        assert len(warnings) == 1


async def test_no_reload_while_a_dialog_is_open(tmp_path) -> None:
    path = _bib(tmp_path)
    app = BibTuiApp(str(path))
    async with app.run_test() as pilot:
        await pilot.pause()
        await _select(app, pilot, "Alpha2020")
        await pilot.press("e")  # edit dialog holds the entry
        await pilot.pause()
        assert len(app.screen_stack) > 1
        _add_externally(path)
        app._check_disk()
        assert _keys(app) == ["Alpha2020", "Beta2021"]
        await pilot.press("escape")
        await pilot.pause()
        app._check_disk()
        assert "Gamma2022" in _keys(app)


async def _dirty_then_external_then_write(app, pilot, path: Path) -> None:
    await pilot.pause()
    await _select(app, pilot, "Alpha2020")
    await pilot.press("3")
    _add_externally(path)
    await pilot.press("w")
    await pilot.pause()
    assert isinstance(app.screen, FileChangedModal)


async def test_write_asks_and_cancel_keeps_both(tmp_path) -> None:
    path = _bib(tmp_path)
    app = BibTuiApp(str(path))
    async with app.run_test() as pilot:
        await _dirty_then_external_then_write(app, pilot, path)
        await pilot.press("escape")
        await pilot.pause()
        assert app._dirty
        assert "Gamma2022" in path.read_text(encoding="utf-8")
        assert "rank3" not in path.read_text(encoding="utf-8")


async def test_write_reload_discards_mine(tmp_path) -> None:
    path = _bib(tmp_path)
    app = BibTuiApp(str(path))
    async with app.run_test() as pilot:
        await _dirty_then_external_then_write(app, pilot, path)
        await pilot.click("#btn-reload")
        await pilot.pause()
        assert not app._dirty
        assert _keys(app) == ["Alpha2020", "Beta2021", "Gamma2022"]
        assert app._entries[0].rating == 0
        assert "rank3" not in path.read_text(encoding="utf-8")


async def test_write_overwrite_discards_theirs(tmp_path) -> None:
    path = _bib(tmp_path)
    app = BibTuiApp(str(path))
    async with app.run_test() as pilot:
        await _dirty_then_external_then_write(app, pilot, path)
        await pilot.click("#btn-overwrite")
        await pilot.pause()
        assert not app._dirty
        text = path.read_text(encoding="utf-8")
        assert "rank3" in text
        assert "Gamma2022" not in text
        # The written file is the new baseline: no prompt on the next check.
        before = app._entries
        app._check_disk()
        assert app._entries is before
