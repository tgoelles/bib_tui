"""Scriptable subcommands, for agents, scripts and the shell (#92).

Every command reads the .bib file with the same parser the TUI uses and never
prompts. ``--json`` prints machine-readable output on stdout; warnings and
errors go to stderr. Commands that change the file take ``--dry-run``.

Exit codes:

0  success (an empty search is a success too)
1  some PDFs of ``import-pdf`` could not be imported, or a PDF not linked
2  bad usage: missing file, unknown option or field, invalid query
3  not found: a cite key not in the file, or a DOI/arXiv id/ISBN nobody knows
4  already in the library (same DOI, arXiv id or ISBN, or same key and title)
5  network error while fetching metadata

Nothing here imports Textual, so a command starts in a fraction of the time
the TUI needs.
"""

import json
import logging
import re
import sys
import time
from collections.abc import Iterable
from pathlib import Path
from typing import NoReturn

import click

from bibtui.bib import parser
from bibtui.bib.keywords import (
    delete_keywords,
    keyword_counts,
    rename_keyword,
    split_keywords,
    tag_entry,
)
from bibtui.bib.models import BibEntry

EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_NOT_FOUND = 3
EXIT_DUPLICATE = 4
EXIT_NETWORK = 5


class CliError(click.ClickException):
    """An error that ends a command with *exit_code*.

    With ``--json``, the command group also prints it on stdout as
    ``{"status": "error", "message": …, "exit_code": …}``, plus *data*
    (``status="duplicate", key=…`` for a work already in the library), so a
    program reading stdout always gets JSON (see ``bibtui.main``).
    """

    def __init__(self, message: str, exit_code: int, **data) -> None:
        super().__init__(message)
        self.exit_code = exit_code
        self.data = data

    def show(self, file=None) -> None:
        click.echo(f"error: {self.format_message()}", err=True)


def error_json(error: click.ClickException) -> dict:
    """The JSON printed on stdout for *error* when ``--json`` was given."""
    data = getattr(error, "data", {})
    return {
        "status": data.get("status", "error"),
        "message": error.format_message(),
        "exit_code": error.exit_code,
        **{k: v for k, v in data.items() if k != "status"},
    }


# Pause between metadata lookups of one import-pdf run, as in the TUI.
_LOOKUP_PAUSE_SECONDS = 0.2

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
DRY_RUN_OPTION = click.option(
    "--dry-run", is_flag=True, help="Show what would change without writing."
)
PDF_DIR_OPTION = click.option(
    "--pdf-dir",
    type=click.Path(file_okay=False),
    help="Directory for PDFs (default: the PDF base directory from the settings).",
)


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


def _compile_query(query: str):
    """The matcher for *query*; an unknown prefix or bad syntax is a usage error."""
    from bibtui.bib.search import (
        FIELD_PREFIXES,
        QueryError,
        compile_query,
        unknown_prefixes,
    )

    unknown = unknown_prefixes(query)
    if unknown:
        # The first, short prefix of each field: t:, a:, j:, ab:, …
        shortest: dict[str, str] = {}
        for prefix, field in FIELD_PREFIXES.items():
            shortest.setdefault(field, prefix)
        known = " ".join(f"{p}:" for p in shortest.values())
        names = ", ".join(f"{p}:" for p in unknown)
        raise CliError(
            f"unknown field prefix {names} (known: {known}); quote the term "
            "to search for it as text",
            EXIT_USAGE,
        )
    try:
        return compile_query(query)
    except QueryError as e:
        raise CliError(f"invalid query: {e}", EXIT_USAGE) from None


def _print_entries(
    entries: list[BibEntry], fields: tuple[str, ...], as_json: bool, count: bool
) -> None:
    if count:
        if as_json:
            _print_json({"count": len(entries)})
        else:
            click.echo(len(entries))
    elif as_json:
        _print_json([entry_to_dict(e, fields) for e in entries])
    else:
        _print_table(entries)


def _missing_keys_message(missing: list[str], keys: Iterable[str]) -> str:
    """``no entry with key smith2020 (did you mean Smith2020?)``."""
    by_lower: dict[str, str] = {}
    for k in keys:
        by_lower.setdefault(k.lower(), k)
    parts = []
    for k in missing:
        hint = by_lower.get(k.lower())
        parts.append(f"{k} (did you mean {hint}?)" if hint else k)
    return f"no entry with key {', '.join(parts)}; cite keys are case-sensitive"


def _print_table(entries: list[BibEntry]) -> None:
    """One tab-separated line per entry: key, year, first author, title."""
    for e in entries:
        click.echo(f"{e.key}\t{e.year}\t{e.authors_short}\t{e.title_short}")


COUNT_OPTION = click.option(
    "--count",
    is_flag=True,
    help='Print only the number of entries (JSON: {"count": N}).',
)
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
@COUNT_OPTION
def list_cmd(bib_file: str, as_json: bool, fields: str | None, count: bool) -> None:
    """List every entry of BIB_FILE.

    A large library gives a lot of output: to find something, use search.
    """
    selected = _parse_fields(fields)
    _print_entries(_load(bib_file), selected, as_json, count)


@click.command("search")
@BIB_FILE
@click.argument("query")
@JSON_OPTION
@FIELDS_OPTION
@click.option("--limit", type=click.IntRange(min=1), help="Print at most N entries.")
@COUNT_OPTION
def search_cmd(
    bib_file: str,
    query: str,
    as_json: bool,
    fields: str | None,
    limit: int | None,
    count: bool,
) -> None:
    """Find entries of BIB_FILE matching QUERY.

    QUERY uses the TUI's search syntax: plain words match title, author,
    keywords and cite key; prefixes pick one field (t: title, a: author,
    j: journal, ab: abstract, k: keywords, y: year, c: cite key, r: read
    state, pr: priority, rt: rating); AND, OR, NOT and parentheses combine
    terms. An unknown prefix is an error (exit status 2).

    \b
    Examples:
      bibtui search refs.bib 'k:firn y:2015-'
      bibtui search refs.bib '(t:dust OR ab:dust) greenland' --count
      bibtui search refs.bib 'a:(smith OR jones) NOT r:read' --json
    """
    selected = _parse_fields(fields)
    matcher = _compile_query(query)
    found = [e for e in _load(bib_file) if matcher(e)]
    if limit is not None and not count:
        found = found[:limit]
    _print_entries(found, selected, as_json, count)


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
        # Not a CliError: with --json, stdout already holds the entries found.
        click.echo(f"error: {_missing_keys_message(missing, by_key)}", err=True)
        sys.exit(EXIT_NOT_FOUND)


@click.command("keywords")
@BIB_FILE
@JSON_OPTION
@click.option(
    "--rename",
    "renames",
    multiple=True,
    metavar="OLD=NEW",
    help="Rename keyword OLD to NEW in every entry (any case of OLD). Repeatable.",
)
@click.option(
    "--delete",
    "delete",
    metavar="KW,...",
    help="Remove these keywords from every entry (any case).",
)
@DRY_RUN_OPTION
def keywords_cmd(
    bib_file: str,
    as_json: bool,
    renames: tuple[str, ...],
    delete: str | None,
    dry_run: bool,
) -> None:
    """List the keywords used in BIB_FILE, or rename or delete them everywhere.

    Without options, lists each keyword with the number of entries using it,
    most used first. Before tagging entries, reuse these rather than
    inventing near-duplicates.

    \b
    Examples:
      bibtui keywords refs.bib --json
      bibtui keywords refs.bib --rename remote-sensing="remote sensing"
      bibtui keywords refs.bib --rename greenland=Greenland   # unify case
      bibtui keywords refs.bib --delete todo,tmp --dry-run
    """
    pairs = []
    for spec in renames:
        old, sep, new = spec.partition("=")
        if not sep or not old.strip() or not new.strip() or "," in new:
            raise click.BadParameter(
                f"expected OLD=NEW with one keyword each, got {spec!r}",
                param_hint="--rename",
            )
        pairs.append((old.strip(), new.strip()))
    deleted = split_keywords(delete or "")
    entries = _load(bib_file)

    if not pairs and not deleted:
        if dry_run:
            raise click.UsageError("--dry-run needs --rename or --delete")
        ranked = keyword_counts(entries)
        if as_json:
            _print_json([{"keyword": k, "count": n} for k, n in ranked])
        else:
            for k, n in ranked:
                click.echo(f"{n}\t{k}")
        return

    changed: dict[str, BibEntry] = {}
    for old, new in pairs:
        changed.update((e.key, e) for e in rename_keyword(entries, old, new))
    if deleted:
        changed.update((e.key, e) for e in delete_keywords(entries, deleted))
    _write(entries, bib_file, dry_run, bool(changed))
    _report_changed(list(changed.values()), dry_run, as_json)


@click.command("tag")
@BIB_FILE
@click.argument("keys", nargs=-1, required=True)
@click.option("--add", "add", metavar="KW,...", help="Keywords to add.")
@click.option("--remove", "remove", metavar="KW,...", help="Keywords to remove.")
@DRY_RUN_OPTION
@JSON_OPTION
def tag_cmd(
    bib_file: str,
    keys: tuple[str, ...],
    add: str | None,
    remove: str | None,
    dry_run: bool,
    as_json: bool,
) -> None:
    """Add or remove keywords on the entries KEYS of BIB_FILE.

    Matching ignores case: a keyword the entry already has in another case
    isn't added again, and --remove ice also removes "Ice". Run
    `bibtui keywords FILE` first to reuse existing keywords. If any key is
    missing, nothing is changed and the exit status is 3.

    \b
    Example:
      bibtui tag refs.bib Smith2020 Jones2015 --add firn,Greenland --remove todo
    """
    to_add, to_remove = split_keywords(add or ""), split_keywords(remove or "")
    if not to_add and not to_remove:
        raise click.UsageError("give --add and/or --remove")
    entries = _load(bib_file)
    by_key = {e.key: e for e in entries}
    missing = [k for k in keys if k not in by_key]
    if missing:
        _fail(EXIT_NOT_FOUND, _missing_keys_message(missing, by_key))
    targets = [by_key[k] for k in dict.fromkeys(keys)]
    changed = {e.key for e in targets if tag_entry(e, to_add, to_remove)}
    _write(entries, bib_file, dry_run, bool(changed))
    if as_json:
        _print_json(
            {
                "dry_run": dry_run,
                "entries": [
                    {
                        "key": e.key,
                        "keywords": e.keywords_list,
                        "changed": e.key in changed,
                    }
                    for e in targets
                ],
            }
        )
    else:
        for e in targets:
            mark = "changed" if e.key in changed else "unchanged"
            click.echo(f"{e.key}\t{mark}\t{', '.join(e.keywords_list)}")
        _dry_run_note(dry_run)


@click.command("add")
@BIB_FILE
@click.option("--doi", help="Fetch the entry by DOI (CrossRef, DataCite, …).")
@click.option("--arxiv", help="Fetch the entry by arXiv id, e.g. 2101.00001.")
@click.option("--isbn", help="Fetch a book by ISBN (Open Library).")
@click.option(
    "--bibtex",
    type=click.File("r", encoding="utf-8"),
    help="Add the BibTeX entry in this file; '-' reads standard input.",
)
@click.option("--key", help="Cite key to use instead of the generated one.")
@click.option("--keywords", metavar="KW,...", help="Keywords for the new entry.")
@click.option(
    "--pdf",
    type=click.Path(exists=True, dir_okay=False),
    help="A PDF of the work; it is moved into the PDF directory and linked.",
)
@PDF_DIR_OPTION
@DRY_RUN_OPTION
@JSON_OPTION
def add_cmd(
    bib_file: str,
    doi: str | None,
    arxiv: str | None,
    isbn: str | None,
    bibtex,
    key: str | None,
    keywords: str | None,
    pdf: str | None,
    pdf_dir: str | None,
    dry_run: bool,
    as_json: bool,
) -> None:
    """Add one entry to BIB_FILE, fetched by identifier or given as BibTeX.

    Give exactly one of --doi, --arxiv, --isbn or --bibtex. An entry already
    in the library (same DOI, arXiv id or ISBN) is not added again: the exit
    status is 4 and the existing key is printed. A taken cite key gets a
    suffix (Smith2020a).

    \b
    Examples:
      bibtui add refs.bib --doi 10.5194/tc-15-1-2021 --keywords firn
      bibtui add refs.bib --arxiv 2101.00001 --pdf ~/Downloads/paper.pdf
      pbpaste | bibtui add refs.bib --bibtex -
    """
    sources = {"doi": doi, "arxiv": arxiv, "isbn": isbn, "bibtex": bibtex}
    given = [name for name, value in sources.items() if value]
    if len(given) != 1:
        raise click.UsageError("give exactly one of --doi, --arxiv, --isbn, --bibtex")
    base_dir = _pdf_dir(pdf_dir, required=bool(pdf) and not dry_run)

    entry = _fetch_entry(given[0], sources[given[0]])
    if key:
        entry.key = key.strip()
    entries = _load(bib_file)
    existing = _find_existing(entry, entries)
    if existing is not None:
        raise CliError(
            f"already in the library as {existing.key}",
            EXIT_DUPLICATE,
            status="duplicate",
            key=existing.key,
        )

    from bibtui.bib.library import prepare_import

    proposed_key = entry.key
    error = prepare_import(entry, entries)
    if error:
        _fail(EXIT_DUPLICATE, error)
    tag_entry(entry, split_keywords(keywords or ""))
    if pdf:
        _link_pdf(Path(pdf), entry, base_dir, dry_run)
    entries.append(entry)
    _write(entries, bib_file, dry_run, True)

    if as_json:
        out = {"dry_run": dry_run, "status": "added", "entry": entry_to_dict(entry)}
        if entry.key != proposed_key:
            out["renamed_from"] = proposed_key
        _print_json(out)
    else:
        renamed = (
            f" (key {proposed_key} was taken)" if entry.key != proposed_key else ""
        )
        click.echo(f"Added {entry.key}{renamed}: {entry.title_plain}")
        if entry.file:
            click.echo(f"PDF: {entry.file}")
        _dry_run_note(dry_run)


@click.command("import-pdf")
@BIB_FILE
@click.argument(
    "pdfs", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False)
)
@PDF_DIR_OPTION
@DRY_RUN_OPTION
@JSON_OPTION
def import_pdf_cmd(
    bib_file: str,
    pdfs: tuple[str, ...],
    pdf_dir: str | None,
    dry_run: bool,
    as_json: bool,
) -> None:
    """Add PDFs to BIB_FILE: find each one's DOI, arXiv id or ISBN, fetch its
    metadata, and move the PDF into the PDF directory, linked to its entry.

    A PDF of a work already in the library is linked to that entry if it has
    no PDF yet, and otherwise reported as already present. PDFs with no
    identifier or several DOIs are reported and left where they are; for
    those, find the DOI and use `bibtui add --doi DOI --pdf FILE`.

    Exit status 1 if any PDF could not be imported.

    \b
    Example:
      bibtui import-pdf refs.bib ~/Downloads/*.pdf --json
    """
    from bibtui.bib.library import prepare_import
    from bibtui.pdf.import_scan import ImportStatus, entry_identity_keys, process_pdf

    # pypdf logs its own warnings about damaged files ("invalid pdf header");
    # each file's status already says what went wrong.
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    base_dir = _pdf_dir(pdf_dir, required=not dry_run)
    entries = _load(bib_file)
    existing: dict[str, BibEntry] = {}
    for e in entries:
        for identity in entry_identity_keys(e):
            existing.setdefault(identity, e)
    seen: set[str] = set()
    results = []
    changed = False

    for index, path in enumerate(pdfs):
        row = process_pdf(path, existing, seen)
        result = {
            "pdf": path,
            "status": str(row.status),
            "key": "",
            "message": row.message,
        }
        if row.candidates:
            result["candidates"] = row.candidates
        entry = row.entry
        if row.status in (ImportStatus.MATCHED, ImportStatus.LINK_EXISTING) and entry:
            if row.status == ImportStatus.MATCHED:
                error = prepare_import(entry, entries)
                if error:
                    result.update(status="failed", message=error)
                    results.append(result)
                    continue
            try:
                _link_pdf(Path(path), entry, base_dir, dry_run)
            except click.ClickException as e:
                result.update(status="failed", message=e.message)
                results.append(result)
                continue
            if row.status == ImportStatus.MATCHED:
                entries.append(entry)
                result["status"] = "added"
            else:
                result["status"] = "linked"
            seen.update(entry_identity_keys(entry))
            result["key"] = entry.key
            result["file"] = entry.file
            changed = True
        elif entry is not None:
            result["key"] = entry.key
        results.append(result)
        looked_up = row.status in (ImportStatus.MATCHED, ImportStatus.LOOKUP_FAILED)
        if looked_up and index < len(pdfs) - 1:
            time.sleep(_LOOKUP_PAUSE_SECONDS)

    _write(entries, bib_file, dry_run, changed)
    if as_json:
        _print_json({"dry_run": dry_run, "results": results})
    else:
        for r in results:
            detail = r["key"] or r["message"]
            if r.get("candidates"):
                detail += " " + ", ".join(r["candidates"])
            click.echo(f"{r['status']}\t{Path(r['pdf']).name}\t{detail}")
        _dry_run_note(dry_run)
    ok = {"added", "linked", str(ImportStatus.ALREADY_PRESENT)}
    if any(r["status"] not in ok for r in results):
        sys.exit(EXIT_FAILED)


@click.command("fill")
@BIB_FILE
@click.argument("keys", nargs=-1)
@click.option(
    "--fields",
    "fill_fields",
    required=True,
    metavar="FIELD,...",
    help="Fields to fill, or 'all': abstract, title, author, year, journal, "
    "volume, number, pages, publisher, url.",
)
@click.option("--query", help="Only entries matching this search query.")
@click.option(
    "--all",
    "fill_all",
    is_flag=True,
    help="Every entry in the file (needed when no KEYS or --query are given).",
)
@DRY_RUN_OPTION
@JSON_OPTION
def fill_cmd(
    bib_file: str,
    keys: tuple[str, ...],
    fill_fields: str,
    query: str | None,
    fill_all: bool,
    dry_run: bool,
    as_json: bool,
) -> None:
    """Fill in missing fields of entries in BIB_FILE from their DOI.

    Looks up each entry's DOI (CrossRef or doi.org; abstracts also from
    OpenAlex) and copies the requested fields the entry doesn't have yet.
    A field that already has a value is never changed. Give KEYS, --query
    or --all; each entry that lacks one of the fields is looked up, one
    after another, with progress on stderr.

    Statuses: filled, nothing_found (no source had it), no_doi, not_found
    (the DOI is unknown), failed (network). Exit status 1 if any lookup
    failed or a DOI was unknown.

    \b
    Examples:
      bibtui fill refs.bib Smith2020 Jones2015 --fields abstract
      bibtui fill refs.bib --query 'k:albedo' --fields abstract,pages --dry-run
      bibtui fill refs.bib --all --fields all --json
    """
    from bibtui.bib.library import FILLABLE_FIELDS

    names = split_keywords(fill_fields)
    if names == ["all"]:
        names = list(FILLABLE_FIELDS)
    unknown = [n for n in names if n not in FILLABLE_FIELDS]
    if unknown or not names:
        raise click.BadParameter(
            f"can't fill {', '.join(unknown) or 'nothing'}; choose from "
            f"{', '.join(FILLABLE_FIELDS)} or all",
            param_hint="--fields",
        )
    if not (keys or query or fill_all):
        # An empty key list from a failed search must not mean the whole
        # library: that is minutes of lookups nobody asked for.
        raise click.UsageError(
            "give cite keys, --query QUERY, or --all for every entry"
        )
    if keys and fill_all:
        raise click.UsageError("give cite keys or --all, not both")
    matcher = _compile_query(query) if query else None
    entries = _load(bib_file)
    by_key = {e.key: e for e in entries}
    if keys:
        missing = [k for k in keys if k not in by_key]
        if missing:
            _fail(EXIT_NOT_FOUND, _missing_keys_message(missing, by_key))
        targets = [by_key[k] for k in dict.fromkeys(keys)]
    else:
        targets = entries
    if matcher is not None:
        targets = [e for e in targets if matcher(e)]

    results, summary = _fill_entries(targets, names, report_all=bool(keys))
    _write(entries, bib_file, dry_run, summary["filled"] > 0)

    if as_json:
        _print_json({"dry_run": dry_run, "summary": summary, "results": results})
    else:
        for r in results:
            detail = ", ".join(r.get("fields", {})) or r.get("message", "")
            click.echo(f"{r['status']}\t{r['key']}\t{detail}")
        click.echo(
            ", ".join(f"{n} {status}" for status, n in summary.items() if n), err=True
        )
        _dry_run_note(dry_run)
    if summary["failed"] or summary["not_found"]:
        sys.exit(EXIT_FAILED)


def _fill_entries(
    targets: list[BibEntry], names: list[str], *, report_all: bool
) -> tuple[list[dict], dict[str, int]]:
    """Look up and fill *targets*; per-entry results and a summary.

    With *report_all*, entries with nothing missing or no DOI are listed
    too; otherwise only the ones looked up, so a run over a whole library
    stays readable.
    """
    import copy

    from bibtui.bib.abstracts import fetch_openalex_abstract
    from bibtui.bib.doi import fetch_by_doi
    from bibtui.bib.library import fill_entry, fillable_doi, missing_fields

    summary = dict.fromkeys(
        ("filled", "nothing_found", "complete", "no_doi", "not_found", "failed"), 0
    )
    results: list[dict] = []
    looked_up = 0
    to_look_up = sum(1 for e in targets if missing_fields(e, names) and fillable_doi(e))
    for entry in targets:
        need = missing_fields(entry, names)
        doi = fillable_doi(entry)
        if not need or not doi:
            status = "complete" if not need else "no_doi"
            summary[status] += 1
            if report_all:
                results.append({"key": entry.key, "status": status})
            continue
        if looked_up:
            time.sleep(_LOOKUP_PAUSE_SECONDS)
        looked_up += 1
        if to_look_up > 1:
            click.echo(f"[{looked_up}/{to_look_up}] {entry.key}", err=True)
        result: dict = {"key": entry.key, "doi": doi}
        try:
            fetched = fetch_by_doi(doi)
        except LookupError as e:
            result.update(status="not_found", message=str(e))
        except Exception as e:  # noqa: BLE001 — httpx, or httpx2 from habanero
            result.update(status="failed", message=f"could not fetch metadata: {e}")
        else:
            if "abstract" in need and not fetched.abstract:
                try:
                    fetched.abstract = fetch_openalex_abstract(doi)
                except Exception:  # noqa: BLE001 — the abstract is optional
                    pass
            before = copy.deepcopy(entry)
            filled = fill_entry(entry, fetched, need)
            if filled and not _serializable(entry):
                entry.__dict__.update(before.__dict__)
                result.update(
                    status="failed", message="the fetched values would break the file"
                )
            elif filled:
                result.update(status="filled", fields=filled)
            else:
                result.update(
                    status="nothing_found",
                    message=f"no source has {', '.join(need)}",
                )
        summary[result["status"]] += 1
        results.append(result)
    return results, summary


# Fields set stores somewhere else than the field of the same name, with
# what they accept.
_SPECIAL_SET_FIELDS = {
    "rating": "0 to 5",
    "read_state": "to-read, skimmed, read or empty",
    "priority": "high, medium, low or unset",
}
_FIELD_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")


@click.command("set")
@BIB_FILE
@click.argument("key")
@click.argument("assignments", nargs=-1, metavar="FIELD=VALUE...")
@click.option(
    "--stdin",
    "stdin_field",
    metavar="FIELD",
    help="Read FIELD's value from standard input (for long text).",
)
@DRY_RUN_OPTION
@JSON_OPTION
def set_cmd(
    bib_file: str,
    key: str,
    assignments: tuple[str, ...],
    stdin_field: str | None,
    dry_run: bool,
    as_json: bool,
) -> None:
    """Set fields of the entry KEY in BIB_FILE.

    Each FIELD=VALUE stores VALUE as written, as BibTeX (LaTeX stays as it
    is); FIELD= with nothing after it removes the field. `type` changes the
    entry type. rating (0-5), read_state (to-read, skimmed, read) and
    priority (high, medium, low, unset) are checked. The cite key can't be
    changed here. Use `tag` for keywords.

    \b
    Examples:
      bibtui set refs.bib Navari2018 year=2018
      bibtui set refs.bib Smith2020 read_state=read rating=4
      bibtui set refs.bib Smith2020 doi=10.1000/xyz note=
      cat abstract.txt | bibtui set refs.bib Smith2020 --stdin abstract
    """
    pairs: list[tuple[str, str]] = []
    for item in assignments:
        name, sep, value = item.partition("=")
        if not sep:
            raise click.BadParameter(
                f"expected FIELD=VALUE, got {item!r}", param_hint="FIELD=VALUE"
            )
        pairs.append((name.strip().lower(), value.strip()))
    if stdin_field:
        pairs.append(
            (stdin_field.strip().lower(), click.get_text_stream("stdin").read().strip())
        )
    if not pairs:
        raise click.UsageError("give FIELD=VALUE or --stdin FIELD")
    for name, _ in pairs:
        if name in ("key", "id", "entrytype"):
            raise click.BadParameter(
                "the cite key can't be changed with set; edit it in the TUI",
                param_hint="FIELD=VALUE",
            )
        if not _FIELD_NAME_RE.match(name):
            raise click.BadParameter(
                f"not a field name: {name!r}", param_hint="FIELD=VALUE"
            )

    entries = _load(bib_file)
    by_key = {e.key: e for e in entries}
    if key not in by_key:
        _fail(EXIT_NOT_FOUND, _missing_keys_message([key], by_key))
    entry = by_key[key]

    import copy

    before = copy.deepcopy(entry)
    changed: dict[str, dict[str, str]] = {}
    for name, value in pairs:
        old, new = _set_field(entry, name, value)
        if old != new:
            changed[name] = {"old": old, "new": new}
    if changed and not _serializable(entry):
        entry.__dict__.update(before.__dict__)
        _fail(EXIT_USAGE, "these values would break the .bib file (unbalanced braces?)")
    _write(entries, bib_file, dry_run, bool(changed))

    if as_json:
        _print_json({"dry_run": dry_run, "key": key, "changed": changed})
    else:
        for name, change in changed.items():
            click.echo(f"{name}: {_short(change['old'])} → {_short(change['new'])}")
        if not changed:
            click.echo("nothing changed", err=True)
        _dry_run_note(dry_run)


def _short(value: str, width: int = 60) -> str:
    if not value:
        return "(empty)"
    return value if len(value) <= width else value[: width - 1] + "…"


def _set_field(entry: BibEntry, name: str, value: str) -> tuple[str, str]:
    """Set *name* on *entry*; its old and new value, as text."""
    from bibtui.bib.models import PRIORITY_LABELS, READ_STATES
    from bibtui.bib.validate import _normalize_doi

    if name == "type":
        if not value or not _FIELD_NAME_RE.match(value.lower()):
            raise click.BadParameter(f"not an entry type: {value!r}", param_hint="type")
        old, entry.entry_type = entry.entry_type, value.lower()
        return old, entry.entry_type
    if name in ("read_state", "readstatus"):
        value = value.lower()
        if value not in READ_STATES:
            raise click.BadParameter(
                f"{value!r}; use {_SPECIAL_SET_FIELDS['read_state']}",
                param_hint="read_state",
            )
        old, entry.read_state = entry.read_state, value
        return old, value
    if name == "priority":
        by_label = {label: n for n, label in PRIORITY_LABELS.items()}
        number = by_label.get(value.lower() or "unset")
        if number is None:
            raise click.BadParameter(
                f"{value!r}; use {_SPECIAL_SET_FIELDS['priority']}",
                param_hint="priority",
            )
        old = PRIORITY_LABELS[entry.priority]
        entry.priority = number
        return old, PRIORITY_LABELS[number]
    if name == "rating":
        if not (value.isdigit() and 0 <= int(value) <= 5) and value:
            raise click.BadParameter(
                f"{value!r}; use {_SPECIAL_SET_FIELDS['rating']}", param_hint="rating"
            )
        old = str(entry.rating)
        entry.rating = int(value or 0)
        return old, str(entry.rating)
    if name == "doi":
        value = _normalize_doi(value)
    old = entry.get_field(name)
    if value:
        entry.set_field(name, value)
    elif name in entry.raw_fields:
        del entry.raw_fields[name]
    else:
        entry.set_field(name, "")
    return old, entry.get_field(name)


# ── helpers for the commands that write ────────────────────────────────────


def _serializable(entry: BibEntry) -> bool:
    """Whether *entry* can be written; bibtexparser's complaints stay quiet.

    The check parses the entry, and bibtexparser logs its parse error for a
    value that would break the file, which looks like a crash. The command
    says what's wrong itself.
    """
    log = logging.getLogger("bibtexparser")
    level = log.level
    log.setLevel(logging.CRITICAL)
    try:
        return parser.is_serializable_entry(entry)
    finally:
        log.setLevel(level)


def _fail(code: int, message: str) -> NoReturn:
    raise CliError(message, code)


def _dry_run_note(dry_run: bool) -> None:
    if dry_run:
        click.echo("(dry run: nothing was written)", err=True)


def _write(
    entries: list[BibEntry], bib_file: str, dry_run: bool, changed: bool
) -> None:
    if changed and not dry_run:
        parser.save(entries, bib_file)


def _report_changed(changed: list[BibEntry], dry_run: bool, as_json: bool) -> None:
    if as_json:
        _print_json(
            {
                "dry_run": dry_run,
                "changed": [
                    {"key": e.key, "keywords": e.keywords_list} for e in changed
                ],
            }
        )
        return
    for e in changed:
        click.echo(f"{e.key}\t{', '.join(e.keywords_list)}")
    noun = "entry" if len(changed) == 1 else "entries"
    click.echo(f"{len(changed)} {noun} changed.", err=True)
    _dry_run_note(dry_run)


def _pdf_dir(option: str | None, *, required: bool) -> str:
    """The PDF directory: --pdf-dir, else ``pdf_base_dir`` from the config."""
    if option:
        return option
    from bibtui.utils.config import load_config

    base_dir = load_config().pdf_base_dir
    if required and not base_dir:
        raise click.UsageError(
            "no PDF directory: pass --pdf-dir, or set the PDF base directory "
            "in the TUI's settings"
        )
    return base_dir


def _link_pdf(src: Path, entry: BibEntry, base_dir: str, dry_run: bool) -> None:
    """Move *src* into *base_dir* and link it to *entry* (only report on dry run)."""
    from bibtui.pdf.fetcher import FetchError, add_pdf, pdf_filename
    from bibtui.pdf.paths import format_jabref_path

    if dry_run:
        target = Path(base_dir) / pdf_filename(entry) if base_dir else src
        entry.file = format_jabref_path(str(target), base_dir)
        return
    try:
        dest = add_pdf(src, entry, base_dir)
    except FetchError as e:
        raise CliError(str(e), EXIT_FAILED) from None
    entry.file = format_jabref_path(str(dest), base_dir)


def _fetch_entry(source: str, value) -> BibEntry:
    """The entry for ``--doi``, ``--arxiv``, ``--isbn`` or ``--bibtex``."""
    if source == "bibtex":
        try:
            return parser.bibtex_str_to_entry(value.read())
        except ValueError as e:
            _fail(EXIT_USAGE, str(e))

    from bibtui.bib.arxiv import fetch_by_arxiv_id
    from bibtui.bib.doi import fetch_by_doi
    from bibtui.bib.isbn import fetch_by_isbn

    fetch = {"doi": fetch_by_doi, "arxiv": fetch_by_arxiv_id, "isbn": fetch_by_isbn}
    try:
        return fetch[source](value.strip())
    except LookupError as e:
        _fail(EXIT_NOT_FOUND, str(e))
    except ValueError as e:  # an invalid ISBN
        _fail(EXIT_USAGE, str(e))
    except Exception as e:  # noqa: BLE001 — httpx, or httpx2 from newer habanero
        _fail(EXIT_NETWORK, f"could not fetch metadata: {e}")


def _find_existing(entry: BibEntry, entries: list[BibEntry]) -> BibEntry | None:
    """The entry of *entries* for the same work (same DOI, arXiv id or ISBN)."""
    from bibtui.pdf.import_scan import entry_identity_keys

    wanted = set(entry_identity_keys(entry))
    if not wanted:
        return None
    return next(
        (e for e in entries if wanted.intersection(entry_identity_keys(e))), None
    )


PROJECT_OPTION = click.option(
    "--project",
    is_flag=True,
    help="Use .claude/skills/ in the current directory instead of ~/.claude/skills/.",
)


def _skill_path(project: bool) -> Path:
    from bibtui.agent_skill import global_skill_path, project_skill_path

    return project_skill_path() if project else global_skill_path()


@click.group("skill", invoke_without_command=True)
@click.option(
    "--body",
    is_flag=True,
    help="Leave out the header between the --- lines, for AGENTS.md and the like.",
)
@click.pass_context
def skill_cmd(ctx: click.Context, body: bool) -> None:
    """Print the skill that teaches AI agents to use bibtui, or install it.

    \b
    bibtui skill install            for Claude Code, in all your projects
    bibtui skill install --project  for Claude Code, in this project only
    bibtui skill status             is it installed, and up to date?
    bibtui skill --body >> AGENTS.md   for Codex, Cursor and other agents

    The skill ships with bibtui, so it always describes the commands of the
    version you have. After upgrading bibtui, run `bibtui skill install` again.
    """
    if ctx.invoked_subcommand is not None:
        return
    from bibtui.agent_skill import skill_body, skill_text

    click.echo(skill_body() if body else skill_text(), nl=False)


@skill_cmd.command("install")
@PROJECT_OPTION
@DRY_RUN_OPTION
@JSON_OPTION
def skill_install_cmd(project: bool, dry_run: bool, as_json: bool) -> None:
    """Install the skill for Claude Code, or update it to this version."""
    from bibtui import __version__
    from bibtui.agent_skill import display_path, install_skill

    path = _skill_path(project)
    try:
        result = install_skill(path, dry_run=dry_run)
    except OSError as e:
        raise CliError(f"could not write {path}: {e}", EXIT_FAILED) from None
    if as_json:
        _print_json(
            {
                "status": result,
                "path": str(path),
                "version": __version__,
                "dry_run": dry_run,
            }
        )
        return
    where = display_path(path)
    if result == "unchanged":
        click.echo(f"The skill in {where} is already this version's ({__version__}).")
        return
    verb = {"installed": "install", "updated": "update"}[result]
    if dry_run:
        click.echo(f"Would {verb} the skill in {where} (dry run, nothing written).")
        return
    click.echo(f"{result.capitalize()} the skill in {where} (bibtui {__version__}).")
    click.echo("Claude Code now uses bibtui when you ask about a .bib file.")


@skill_cmd.command("status")
@JSON_OPTION
def skill_status_cmd(as_json: bool) -> None:
    """Show where the skill is installed and whether it is up to date."""
    from bibtui import __version__
    from bibtui.agent_skill import display_path, skill_status

    places = {"global": _skill_path(False), "project": _skill_path(True)}
    statuses = {name: skill_status(path) for name, path in places.items()}
    if as_json:
        _print_json(
            {
                "version": __version__,
                **{
                    name: {"path": str(places[name]), "status": status}
                    for name, status in statuses.items()
                },
            }
        )
        return
    labels = {
        "missing": "not installed",
        "current": "up to date",
        "outdated": f"differs from bibtui {__version__}'s skill: run "
        "`bibtui skill install{flag}` to update it",
    }
    for name, status in statuses.items():
        flag = " --project" if name == "project" else ""
        label = labels[status].format(flag=flag)
        click.echo(f"{name:8} {display_path(places[name])}: {label}")


COMMANDS = (
    list_cmd,
    search_cmd,
    show_cmd,
    keywords_cmd,
    tag_cmd,
    add_cmd,
    import_pdf_cmd,
    fill_cmd,
    set_cmd,
    skill_cmd,
)
