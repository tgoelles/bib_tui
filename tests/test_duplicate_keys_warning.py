"""Opening a library with repeated cite keys warns that some entries are
hidden (#83)."""

from bibtui.app import BibTuiApp


async def test_app_warns_about_duplicate_cite_keys(tmp_path) -> None:
    path = tmp_path / "dup.bib"
    path.write_text(
        "@article{a, title={First}}\n@article{a, title={Second}}\n"
        "@article{b, title={B}}\n",
        encoding="utf-8",
    )
    app = BibTuiApp(str(path))
    async with app.run_test() as pilot:
        await pilot.pause()
        warnings = [n for n in app._notifications if n.severity == "warning"]
        assert [n.title for n in warnings] == ["Duplicate cite keys"]
        assert "2 entries share the cite key 'a'" in warnings[0].message
        assert [e.key for e in app._entries] == ["a", "b"]


async def test_no_warning_without_duplicate_keys(tmp_path) -> None:
    path = tmp_path / "ok.bib"
    path.write_text(
        "@article{a, title={A}}\n@article{b, title={B}}\n", encoding="utf-8"
    )
    app = BibTuiApp(str(path))
    async with app.run_test() as pilot:
        await pilot.pause()
        assert not [n for n in app._notifications if n.severity == "warning"]
