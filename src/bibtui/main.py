import json

import click

from bibtui import __version__
from bibtui.cli import COMMANDS, error_json


# ``bibtui --help`` lists the commands in these groups, in this order, as the
# TUI is used: find entries, add them, change them.
COMMAND_SECTIONS = (
    ("Find", ("search", "show")),
    ("Add", ("import",)),
    ("Change", ("edit", "keywords")),
    ("Other", ("open", "settings", "skill")),
)


class _DefaultToOpen(click.Group):
    """A group where anything that isn't a subcommand opens the TUI.

    ``bibtui refs.bib`` and plain ``bibtui`` keep working as they always did;
    ``bibtui search refs.bib …`` runs a subcommand.
    """

    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        if not args or (args[0] not in self.commands and not args[0].startswith("-")):
            args = ["open", *args]
        ctx.meta["bibtui.json"] = "--json" in args
        return super().parse_args(ctx, args)

    def format_commands(self, ctx: click.Context, formatter) -> None:
        """List the commands by section (see ``COMMAND_SECTIONS``)."""
        listed: set[str] = set()
        width = formatter.width - 6 - max(len(n) for n in self.commands)
        for title, names in COMMAND_SECTIONS:
            rows = []
            for name in names:
                command = self.get_command(ctx, name)
                if command is None or command.hidden:
                    continue
                listed.add(name)
                rows.append((name, command.get_short_help_str(limit=width)))
            if rows:
                with formatter.section(title):
                    formatter.write_dl(rows)
        rest = [n for n in self.list_commands(ctx) if n not in listed]
        if rest:
            with formatter.section("More"):
                formatter.write_dl(
                    [(n, self.get_command(ctx, n).get_short_help_str()) for n in rest]
                )

    def invoke(self, ctx: click.Context):
        """With ``--json``, report errors on stdout as JSON too.

        Click prints them on stderr only, so a program reading stdout would
        get nothing; usage errors (a bad option, a missing file) are caught
        here as well as the commands' own.
        """
        try:
            return super().invoke(ctx)
        except click.ClickException as e:
            if ctx.meta.get("bibtui.json"):
                click.echo(json.dumps(error_json(e), ensure_ascii=False))
            raise


@click.group(cls=_DefaultToOpen)
@click.version_option(__version__, prog_name="bibtui")
def main() -> None:
    """Browse and manage BibTeX bibliography files.

    Run without a command to open the TUI, or use a command to work with a
    .bib file from the shell, a script or an AI agent.

    \b
    Examples:
      bibtui                                open the TUI with a file picker
      bibtui references.bib                 open the TUI on a file
      bibtui search references.bib 'k:firn' --json
      bibtui import references.bib 10.5194/tc-15-1-2021
      bibtui COMMAND --help                 options of a command

    \b
    Docs & source: https://github.com/tgoelles/bib_tui
    """


@main.command("open", short_help="Open the TUI (the default without a command).")
@click.argument(
    "bib_file",
    type=click.Path(exists=True, readable=True, dir_okay=False),
    required=False,
    default=None,
)
def open_cmd(bib_file: str | None) -> None:
    """Open BIB_FILE in the TUI (the default when no command is given).

    If BIB_FILE is omitted, an interactive file picker is shown on startup.
    """
    from bibtui.app import BibTuiApp

    BibTuiApp(bib_file).run()


for _command in COMMANDS:
    main.add_command(_command)


if __name__ == "__main__":
    main()
