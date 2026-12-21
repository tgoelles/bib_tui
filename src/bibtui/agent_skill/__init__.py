"""The agent skill that ships with bibtui.

``SKILL.md`` in this package teaches an AI agent (Claude Code, or any agent
reading ``AGENTS.md``) when and how to use bibtui's commands. It ships inside
the package, so the skill an agent gets always describes the commands of the
bibtui that is installed. ``skills/bibtui/SKILL.md`` in the repository is a
copy for reading on GitHub; a test keeps the two the same.

Nothing here imports Textual: ``bibtui skill`` and the TUI both use it.
"""

import os
from importlib.resources import files
from pathlib import Path
from typing import Literal

SKILL_NAME = "bibtui"
SKILL_FILE = "SKILL.md"

SkillStatus = Literal["missing", "current", "outdated"]
InstallResult = Literal["installed", "updated", "unchanged"]


def skill_bytes() -> bytes:
    """The skill exactly as shipped, header included."""
    return files(__package__).joinpath(SKILL_FILE).read_bytes()


def skill_text() -> str:
    """The skill as shipped, header included."""
    return skill_bytes().decode("utf-8")


def skill_body() -> str:
    """The skill without its ``---`` header, for ``AGENTS.md`` and the like."""
    text = skill_text()
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            text = text[text.index("\n", end + 1) + 1 :]
    return text.lstrip("\n")


def claude_config_dir() -> Path:
    """Claude Code's configuration directory: ``$CLAUDE_CONFIG_DIR`` or ``~/.claude``."""
    configured = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(configured).expanduser() if configured else Path.home() / ".claude"


def global_skill_path() -> Path:
    """Where Claude Code finds the skill for all projects."""
    return claude_config_dir() / "skills" / SKILL_NAME / SKILL_FILE


def project_skill_path(project: Path | str = ".") -> Path:
    """Where Claude Code finds the skill for the project in *project*."""
    return Path(project).resolve() / ".claude" / "skills" / SKILL_NAME / SKILL_FILE


def dir_skill_path(skills_dir: Path | str) -> Path:
    """Where the skill goes in an agent's skills folder *skills_dir*.

    Agent Skills live in a folder of their own, named after the skill:
    <skills_dir>/bibtui/SKILL.md. A *skills_dir* that already is that
    folder (…/skills/bibtui) is used as it is.
    """
    folder = Path(skills_dir).expanduser().resolve()
    if folder.name != SKILL_NAME:
        folder = folder / SKILL_NAME
    return folder / SKILL_FILE


def skill_status(path: Path) -> SkillStatus:
    """Whether the skill at *path* is missing, this version's, or another one.

    ``outdated`` means the file differs from the skill shipped with this
    bibtui: written by another version, or edited by hand.
    """
    try:
        installed = path.read_bytes()
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "outdated"
    return "current" if installed == skill_bytes() else "outdated"


def install_skill(path: Path, dry_run: bool = False) -> InstallResult:
    """Write the shipped skill to *path*, creating its directories.

    A file that is already this version's is left alone. With *dry_run*,
    nothing is written; the result says what would happen.
    """
    status = skill_status(path)
    if status == "current":
        return "unchanged"
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(skill_bytes())
    return "installed" if status == "missing" else "updated"


def display_path(path: Path) -> str:
    """*path* with the home directory written as ``~``."""
    path = path.resolve()
    try:
        return "~/" + str(path.relative_to(Path.home().resolve()))
    except ValueError:
        return str(path)
