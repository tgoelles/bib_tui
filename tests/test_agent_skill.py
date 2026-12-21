"""The agent skill: shipped in the package, installed by ``bibtui skill`` or the TUI."""

import json
import os
from pathlib import Path

from click.testing import CliRunner

from bibtui import agent_skill
from bibtui.app import BibTuiApp
from bibtui.main import main
from bibtui.utils.config import load_config, save_config
from bibtui.widgets.modals import ConfirmModal

REPO = Path(__file__).resolve().parents[1]
BIB = "tests/bib_examples/MyCollection.bib"


def _claude_dir() -> Path:
    return Path(os.environ["CLAUDE_CONFIG_DIR"])


def test_repository_copy_matches_the_packaged_skill() -> None:
    """skills/bibtui/SKILL.md is for reading on GitHub; edit the packaged one
    (src/bibtui/agent_skill/SKILL.md) and copy it over."""
    repo_copy = (REPO / "skills" / "bibtui" / "SKILL.md").read_bytes()
    assert repo_copy == agent_skill.skill_bytes()


def test_skill_has_a_header_and_body_leaves_it_out() -> None:
    text = agent_skill.skill_text()
    assert text.startswith("---\nname: bibtui\ndescription: ")
    body = agent_skill.skill_body()
    assert body.startswith("# bibtui\n")
    assert "description:" not in body
    assert text.endswith(body)


def test_global_path_follows_claude_config_dir(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cc"))
    assert agent_skill.global_skill_path() == tmp_path / "cc/skills/bibtui/SKILL.md"
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    assert agent_skill.global_skill_path() == (
        Path.home() / ".claude/skills/bibtui/SKILL.md"
    )


def test_install_status_cycle(tmp_path) -> None:
    path = tmp_path / "skills" / "bibtui" / "SKILL.md"
    assert agent_skill.skill_status(path) == "missing"
    assert agent_skill.install_skill(path, dry_run=True) == "installed"
    assert not path.exists()
    assert agent_skill.install_skill(path) == "installed"
    assert agent_skill.skill_status(path) == "current"
    assert agent_skill.install_skill(path) == "unchanged"
    path.write_text("an older skill\n", encoding="utf-8")
    assert agent_skill.skill_status(path) == "outdated"
    assert agent_skill.install_skill(path) == "updated"
    assert path.read_bytes() == agent_skill.skill_bytes()


# --- bibtui skill -------------------------------------------------------------


def test_skill_prints_the_skill() -> None:
    result = CliRunner().invoke(main, ["skill"])
    assert result.exit_code == 0
    assert result.output == agent_skill.skill_text()
    result = CliRunner().invoke(main, ["skill", "--body"])
    assert result.output == agent_skill.skill_body()


def test_skill_install_writes_to_claude_dir() -> None:
    target = _claude_dir() / "skills" / "bibtui" / "SKILL.md"
    result = CliRunner().invoke(main, ["skill", "install", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["status"] == "installed"
    assert data["path"] == str(target)
    assert data["dry_run"] is False
    assert target.read_bytes() == agent_skill.skill_bytes()

    result = CliRunner().invoke(main, ["skill", "install"])
    assert "already this version's" in result.output


def test_skill_install_dry_run_writes_nothing() -> None:
    result = CliRunner().invoke(main, ["skill", "install", "--dry-run"])
    assert result.exit_code == 0
    assert "Would install" in result.output
    assert not _claude_dir().exists()


def test_skill_install_project(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(main, ["skill", "install", "--project"])
    assert result.exit_code == 0, result.output
    assert (tmp_path / ".claude/skills/bibtui/SKILL.md").exists()
    assert not _claude_dir().exists()


def test_skill_status_reports_outdated(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    target = _claude_dir() / "skills" / "bibtui" / "SKILL.md"
    target.parent.mkdir(parents=True)
    target.write_text("old\n", encoding="utf-8")
    result = CliRunner().invoke(main, ["skill", "status", "--json"])
    places = {p["where"]: p["status"] for p in json.loads(result.output)["places"]}
    assert places == {"global": "outdated", "project": "missing"}
    result = CliRunner().invoke(main, ["skill", "status"])
    assert "bibtui skill install` to update" in result.output
    assert "not installed" in result.output


def test_skill_install_error_is_json(tmp_path, monkeypatch) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(blocker))
    result = CliRunner().invoke(main, ["skill", "install", "--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["status"] == "error"


# --- the TUI ------------------------------------------------------------------


async def test_hint_is_shown_once_to_claude_code_users() -> None:
    _claude_dir().mkdir(parents=True)
    app = BibTuiApp(BIB)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        titles = [n.title for n in app._notifications]
        assert "Tip: Claude Code" in titles
    assert load_config().agent_skill_hint_shown

    app = BibTuiApp(BIB)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert "Tip: Claude Code" not in [n.title for n in app._notifications]


async def test_no_hint_without_claude_code() -> None:
    app = BibTuiApp(BIB)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert "Tip: Claude Code" not in [n.title for n in app._notifications]
    assert not load_config().agent_skill_hint_shown


async def test_no_hint_when_skill_installed() -> None:
    agent_skill.install_skill(agent_skill.global_skill_path())
    app = BibTuiApp(BIB)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert "Tip: Claude Code" not in [n.title for n in app._notifications]


async def test_palette_action_installs_after_confirming() -> None:
    config = load_config()
    config.agent_skill_hint_shown = True
    save_config(config)
    path = agent_skill.global_skill_path()
    app = BibTuiApp(BIB)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        app.action_install_agent_skill()
        await pilot.pause()
        assert isinstance(app.screen, ConfirmModal)
        await pilot.click("#btn-no")
        await pilot.pause()
        assert not path.exists()

        app.action_install_agent_skill()
        await pilot.pause()
        await pilot.click("#btn-yes")
        await pilot.pause()
        assert path.read_bytes() == agent_skill.skill_bytes()

        app.action_install_agent_skill()
        await pilot.pause()
        assert not isinstance(app.screen, ConfirmModal)
        assert "up to date" in str(list(app._notifications)[-1].message)


async def test_palette_lists_the_skill_command() -> None:
    from bibtui.app import BibTuiCommands

    app = BibTuiApp(BIB)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        provider = BibTuiCommands(app.screen)
        labels = [c[0] for c in provider._commands()]
        assert "AI agents: Install the bibtui skill for Claude Code" in labels


# --- other agents: --dir ------------------------------------------------------


def test_dir_skill_path(tmp_path) -> None:
    expected = tmp_path / "skills" / "bibtui" / "SKILL.md"
    assert agent_skill.dir_skill_path(tmp_path / "skills") == expected
    # A folder that is already the skill's own is used as it is.
    assert agent_skill.dir_skill_path(tmp_path / "skills" / "bibtui") == expected


def test_skill_install_into_another_agents_folder(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(
        main, ["skill", "install", "--dir", ".github/skills", "--json"]
    )
    assert result.exit_code == 0, result.output
    target = tmp_path / ".github/skills/bibtui/SKILL.md"
    assert json.loads(result.stdout)["path"] == str(target)
    assert target.read_bytes() == agent_skill.skill_bytes()
    assert not _claude_dir().exists()

    result = CliRunner().invoke(
        main, ["skill", "status", "--dir", ".github/skills", "--json"]
    )
    places = json.loads(result.stdout)["places"]
    assert places[-1] == {"where": "dir", "path": str(target), "status": "current"}


def test_skill_install_project_and_dir_conflict(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(main, ["skill", "install", "--project", "--dir", "x"])
    assert result.exit_code == 2
    assert not (tmp_path / "x").exists()


def test_outdated_dir_status_names_the_right_command(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "agent/bibtui/SKILL.md"
    target.parent.mkdir(parents=True)
    target.write_text("old\n", encoding="utf-8")
    result = CliRunner().invoke(main, ["skill", "status", "--dir", "agent"])
    assert "`bibtui skill install --dir agent` to update" in result.output
