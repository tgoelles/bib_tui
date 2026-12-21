"""``bibtui settings``: the Settings dialog from the shell, for agents doing setup."""

import json
import os
from pathlib import Path

import pytest
from click.testing import CliRunner

from bibtui.app import BibTuiApp
from bibtui.main import main
from bibtui.utils import config as config_module
from bibtui.utils.config import load_config, save_config

BIB = "tests/bib_examples/MyCollection.bib"


def run(*args: str):
    return CliRunner().invoke(main, list(args))


def test_shows_every_setting_as_json() -> None:
    result = run("settings", "--json")
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["config_file"] == str(config_module.CONFIG_PATH)
    assert list(data["settings"]) == list(config_module.SETTINGS_FIELDS)


def test_sets_settings(tmp_path) -> None:
    pdfs = tmp_path / "papers"
    pdfs.mkdir()
    result = run(
        "settings",
        f"pdf_base_dir={pdfs}",
        "unpaywall_email=me@example.org",
        "auto_fetch_pdf=no",
        "default_citation_style=apa",
        "--json",
    )
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["changed"]["auto_fetch_pdf"] == {"old": True, "new": False}
    config = load_config()
    assert config.pdf_base_dir == str(pdfs)
    assert config.unpaywall_email == "me@example.org"
    assert config.auto_fetch_pdf is False
    assert config.default_citation_style == "apa"


def test_directories_become_absolute(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    result = run("settings", "pdf_base_dir=papers")
    assert result.exit_code == 0
    assert load_config().pdf_base_dir == str(tmp_path / "papers")
    assert "does not exist yet" in result.stderr


def test_api_key_is_never_printed_in_full() -> None:
    result = run("settings", "openalex_api_key=secret-abcd", "--json")
    assert "secret" not in result.stdout
    assert json.loads(result.stdout)["settings"]["openalex_api_key"] == "…abcd"
    assert load_config().openalex_api_key == "secret-abcd"
    assert "secret" not in run("settings").stdout


def test_dry_run_writes_nothing() -> None:
    before = config_module.CONFIG_PATH.read_bytes()
    result = run("settings", "check_for_updates=true", "--dry-run")
    assert result.exit_code == 0
    assert "check_for_updates: false → true" in result.stdout
    assert config_module.CONFIG_PATH.read_bytes() == before


@pytest.mark.parametrize(
    "assignment",
    [
        "nope=1",
        "theme=dark",  # the TUI's own state, not a setting
        "auto_fetch_pdf=maybe",
        "unpaywall_email=not-an-email",
        "default_citation_style=no-such-style",
        "pdf_base_dir",
    ],
)
def test_rejects(assignment: str) -> None:
    before = config_module.CONFIG_PATH.read_bytes()
    result = run("settings", assignment, "--json")
    assert result.exit_code == 2
    assert json.loads(result.stdout)["status"] == "error"
    assert config_module.CONFIG_PATH.read_bytes() == before


def test_keeps_the_tui_state() -> None:
    config = load_config()
    config.recent_files = ["/x/refs.bib"]
    config.sort_column = "year"
    save_config(config)
    run("settings", "unpaywall_email=me@example.org")
    config = load_config()
    assert config.recent_files == ["/x/refs.bib"]
    assert config.sort_column == "year"


def test_missing_pdf_dir_names_the_settings_command(tmp_path) -> None:
    run("settings", "pdf_base_dir=")
    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    bib = tmp_path / "refs.bib"
    bib.write_text("", encoding="utf-8")
    result = run("import", str(bib), str(pdf))
    assert result.exit_code == 2
    assert "bibtui settings pdf_base_dir=" in result.stderr


async def test_open_tui_picks_up_and_keeps_changed_settings(tmp_path) -> None:
    app = BibTuiApp(BIB)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        # Another program (an agent) changes a setting while the TUI runs.
        run("settings", f"pdf_base_dir={tmp_path}")
        later = config_module.CONFIG_PATH.stat().st_mtime + 5
        os.utime(config_module.CONFIG_PATH, (later, later))
        # The TUI saves its own state (here the split size) right away,
        # before its periodic check has noticed: the setting must survive.
        app.action_adjust_split(5)
        await pilot.pause()
        assert app._config.pdf_base_dir == str(tmp_path)
    assert load_config().pdf_base_dir == str(tmp_path)


async def test_periodic_check_takes_over_changed_settings(tmp_path) -> None:
    app = BibTuiApp(BIB)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        run("settings", "default_citation_style=apa")
        later = config_module.CONFIG_PATH.stat().st_mtime + 5
        os.utime(config_module.CONFIG_PATH, (later, later))
        app._check_disk()
        await pilot.pause()
        assert app._config.default_citation_style == "apa"
    assert Path(BIB).exists()
