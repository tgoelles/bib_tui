import json

import click

from bibtui import __version__
from bibtui.cli import COMMANDS, error_json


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
      bibtui show references.bib Smith2020

    \b
    Docs & source: https://github.com/tgoelles/bib_tui
    """


@main.command("open")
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
