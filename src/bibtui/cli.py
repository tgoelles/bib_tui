"""Scriptable subcommands, for agents, scripts and the shell (#92).

Every command reads the .bib file with the same parser the TUI uses and never
prompts. ``--json`` prints machine-readable output on stdout; warnings and
errors go to stderr. Exit codes: 0 success (an empty search is a success),
2 bad usage or query, 3 a requested cite key does not exist.

Nothing here imports Textual, so a command starts in a fraction of the time
the TUI needs.
"""

import json
import sys
from collections import Counter
from collections.abc import Iterable

import click

from bibtui.bib import parser
from bibtui.bib.models import BibEntry

EXIT_USAGE = 2
EXIT_NOT_FOUND = 3

# Fields of the JSON output, in order. ``title_plain`` is the title with LaTeX
# decoded; ``title`` is the value as stored in the .bib file.
JSON_FIELDS = (
    "key",
    "type",
    "title",
    "title_plain",
    "author",
    "year",
    "journal",
    "doi",
    "url",
    "keywords",
    "abstract",
    "rating",
    "read_state",
    "priority",
    "file",
)
# Without --fields, list and search leave out the long fields, so an agent can
# survey a large library cheaply; show prints everything.
SUMMARY_FIELDS = (
    "key",
    "type",
    "title_plain",
    "author",
    "year",
    "journal",
    "doi",
    "keywords",
)

BIB_FILE = click.argument(
    "bib_file", type=click.Path(exists=True, readable=True, dir_okay=False)
)
JSON_OPTION = click.option("--json", "as_json", is_flag=True, help="Print JSON.")


def entry_to_dict(entry: BibEntry, fields: Iterable[str] = JSON_FIELDS) -> dict:
    """*entry* as a JSON-ready dict holding *fields* (see :data:`JSON_FIELDS`)."""
    values = {
        "key": entry.key,
        "type": entry.entry_type,
        "title": entry.title,
        "title_plain": entry.title_plain,
        "author": entry.author,
        "year": entry.year,
        "journal": entry.journal,
        "doi": entry.doi,
        "url": entry.url,
        "keywords": entry.keywords_list,
        "abstract": entry.abstract,
        "rating": entry.rating,
        "read_state": entry.read_state,
        "priority": entry.priority_label if entry.priority else "",
        "file": entry.file,
    }
    return {f: values[f] for f in fields}


def _load(bib_file: str) -> list[BibEntry]:
    entries, duplicates = parser.load_library(bib_file)
    if duplicates:
        click.echo(f"warning: {parser.duplicate_keys_message(duplicates)}", err=True)
    return entries


def _parse_fields(value: str | None) -> tuple[str, ...]:
    if not value:
        return SUMMARY_FIELDS
    fields = tuple(f.strip() for f in value.split(",") if f.strip())
    unknown = [f for f in fields if f not in JSON_FIELDS]
    if unknown:
        raise click.BadParameter(
            f"unknown field(s) {', '.join(unknown)}; choose from {', '.join(JSON_FIELDS)}",
            param_hint="--fields",
        )
    return fields


def _print_json(data) -> None:
    click.echo(json.dumps(data, ensure_ascii=False, indent=2))


def _print_table(entries: list[BibEntry]) -> None:
    """One tab-separated line per entry: key, year, first author, title."""
    for e in entries:
        click.echo(f"{e.key}\t{e.year}\t{e.authors_short}\t{e.title_short}")


FIELDS_OPTION = click.option(
    "--fields",
    help="Comma-separated JSON fields (default: "
    + ",".join(SUMMARY_FIELDS)
    + "). Available: "
    + ",".join(JSON_FIELDS)
    + ".",
)


@click.command("list")
@BIB_FILE
@JSON_OPTION
@FIELDS_OPTION
def list_cmd(bib_file: str, as_json: bool, fields: str | None) -> None:
    """List every entry of BIB_FILE."""
    selected = _parse_fields(fields)
    entries = _load(bib_file)
    if as_json:
        _print_json([entry_to_dict(e, selected) for e in entries])
    else:
        _print_table(entries)


@click.command("search")
@BIB_FILE
@click.argument("query")
@JSON_OPTION
@FIELDS_OPTION
@click.option("--limit", type=click.IntRange(min=1), help="Print at most N entries.")
def search_cmd(
    bib_file: str, query: str, as_json: bool, fields: str | None, limit: int | None
) -> None:
    """Find entries of BIB_FILE matching QUERY.

    QUERY uses the TUI's search syntax: plain words match title, author,
    keywords and cite key; prefixes pick one field (t: title, a: author,
    j: journal, k: keywords, y: year, c: cite key, r: read state,
    pr: priority, rt: rating); AND, OR, NOT and parentheses combine terms.

    \b
    Examples:
      bibtui search refs.bib 'k:firn y:2015-'
      bibtui search refs.bib 'a:(smith OR jones) NOT r:read' --json
    """
    from bibtui.bib.search import QueryError, compile_query

    selected = _parse_fields(fields)
    try:
        matcher = compile_query(query)
    except QueryError as e:
        click.echo(f"error: invalid query: {e}", err=True)
        sys.exit(EXIT_USAGE)
    found = [e for e in _load(bib_file) if matcher(e)]
    if limit is not None:
        found = found[:limit]
    if as_json:
        _print_json([entry_to_dict(e, selected) for e in found])
    else:
        _print_table(found)


@click.command("show")
@BIB_FILE
@click.argument("keys", nargs=-1, required=True)
@JSON_OPTION
@click.option("--bibtex", is_flag=True, help="Print the BibTeX source.")
def show_cmd(bib_file: str, keys: tuple[str, ...], as_json: bool, bibtex: bool) -> None:
    """Print the entries of BIB_FILE with the cite keys KEYS, with all fields.

    Prints every entry found; if any key is missing, says so on stderr and
    exits with status 3.
    """
    if as_json and bibtex:
        raise click.UsageError("use either --json or --bibtex")
    by_key = {e.key: e for e in _load(bib_file)}
    found = [by_key[k] for k in keys if k in by_key]
    missing = [k for k in keys if k not in by_key]

    if as_json:
        # "other" holds the remaining BibTeX fields (pages, volume, …).
        _print_json([{**entry_to_dict(e), "other": dict(e.raw_fields)} for e in found])
    elif bibtex:
        click.echo(
            "".join(
                parser.entry_to_bibtex_str(e).strip() + "\n\n" for e in found
            ).rstrip()
        )
    else:
        for i, e in enumerate(found):
            if i:
                click.echo()
            items = {**entry_to_dict(e), **e.raw_fields}
            for name, value in items.items():
                if name == "title_plain" or value in ("", [], 0):
                    continue
                if isinstance(value, list):
                    value = ", ".join(value)
                click.echo(f"{name}: {value}")

    if missing:
        click.echo(f"error: no entry with key {', '.join(missing)}", err=True)
        sys.exit(EXIT_NOT_FOUND)


@click.command("keywords")
@BIB_FILE
@JSON_OPTION
def keywords_cmd(bib_file: str, as_json: bool) -> None:
    """List the keywords used in BIB_FILE, most used first, with their counts.

    Before tagging entries, reuse these rather than inventing near-duplicates.
    """
    counts: Counter[str] = Counter()
    for e in _load(bib_file):
        counts.update(e.keywords_list)
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0].lower()))
    if as_json:
        _print_json([{"keyword": k, "count": n} for k, n in ranked])
    else:
        for k, n in ranked:
            click.echo(f"{n}\t{k}")


COMMANDS = (list_cmd, search_cmd, show_cmd, keywords_cmd)
