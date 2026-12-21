"""Scriptable subcommands, for agents, scripts and the shell (#92).

Every command reads the .bib file with the same parser the TUI uses and never
prompts. ``--json`` prints machine-readable output on stdout; warnings and
errors go to stderr. Commands that change the file take ``--dry-run``.

The commands follow the TUI: ``search`` and ``show`` find entries, ``import``
adds them (Add entry → Import by DOI / from PDF / .bib file), ``edit`` changes
their fields (Edit entry), and ``keywords`` manages keywords (Edit keywords).

Exit codes:

0  success (an empty search is a success too)
1  some sources of ``import`` were not imported, or a lookup of
   ``edit --fill`` failed
2  bad usage: missing file, unknown option or field, invalid query
3  not found: a cite key that isn't in the file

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


class CliError(click.ClickException):
    """An error that ends a command with *exit_code*.

    With ``--json``, the command group also prints it on stdout as
    ``{"status": "error", "message": …, "exit_code": …}``, plus *data*, so a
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


# Pause between metadata lookups of one import or fill run, as in the TUI.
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
    "urgency",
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
        "urgency": entry.priority_label if entry.priority else "",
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


# ── Find: search, show ─────────────────────────────────────────────────────


@click.command("search", short_help="Find entries; without a query, list them all.")
@BIB_FILE
@click.argument("query", required=False, default="")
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
    """Find entries of BIB_FILE matching QUERY; without QUERY, every entry.

    QUERY uses the TUI's search syntax: plain words match title, author,
    keywords and cite key; prefixes pick one field (t: title, a: author,
    j: journal, ab: abstract, k: keywords, y: year, c: cite key, r: read
    state, pr: urgency, rt: rating); AND, OR, NOT and parentheses combine
    terms. An unknown prefix is an error (exit status 2). A large library
    gives a lot of output: check the size with --count first.

    \b
    Examples:
      bibtui search refs.bib 'k:firn y:2015-'
      bibtui search refs.bib '(t:dust OR ab:dust) greenland' --count
      bibtui search refs.bib 'a:(smith OR jones) NOT r:read' --json
      bibtui search refs.bib --count
    """
    selected = _parse_fields(fields)
    entries = _load(bib_file)
    if query.strip():
        matcher = _compile_query(query)
        entries = [e for e in entries if matcher(e)]
    if limit is not None and not count:
        entries = entries[:limit]
    _print_entries(entries, selected, as_json, count)


@click.command("show", short_help="Print entries with all their fields.")
@BIB_FILE
@click.argument("keys", nargs=-1, required=True)
@JSON_OPTION
@click.option("--raw", is_flag=True, help="Print the BibTeX source, like the raw view.")
def show_cmd(bib_file: str, keys: tuple[str, ...], as_json: bool, raw: bool) -> None:
    """Print the entries of BIB_FILE with the cite keys KEYS, with all fields.

    Prints every entry found; if any key is missing, says so on stderr and
    exits with status 3.
    """
    if as_json and raw:
        raise click.UsageError("use either --json or --raw")
    by_key = {e.key: e for e in _load(bib_file)}
    found = [by_key[k] for k in keys if k in by_key]
    missing = [k for k in keys if k not in by_key]

    if as_json:
        # "other" holds the remaining BibTeX fields (pages, volume, …).
        _print_json([{**entry_to_dict(e), "other": dict(e.raw_fields)} for e in found])
    elif raw:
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


# ── Change: keywords ───────────────────────────────────────────────────────


class _DefaultSubcommand(click.Group):
    """A group that runs its *default* command when given no command name.

    ``bibtui keywords refs.bib`` lists the keywords, like
    ``bibtui keywords list refs.bib``.
    """

    def __init__(self, *args, default: str, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.default = default

    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        if args and args[0] not in self.commands and not args[0].startswith("-"):
            args = [self.default, *args]
        return super().parse_args(ctx, args)


@click.group(
    "keywords",
    cls=_DefaultSubcommand,
    default="list",
    short_help="List, add, remove, rename or delete keywords.",
)
def keywords_cmd() -> None:
    """List keywords, add or remove them on entries, rename or delete them.

    \b
    bibtui keywords list   refs.bib                          what's in use
    bibtui keywords edit   refs.bib KEY... --add firn --remove todo
    bibtui keywords rename refs.bib remote-sensing "remote sensing"
    bibtui keywords delete refs.bib todo tmp

    Like the TUI's Edit keywords, matching ignores case: adding "greenland"
    to an entry with "Greenland" changes nothing, and renaming greenland
    changes every spelling of it.
    """


@keywords_cmd.command("list", short_help="List keywords and how many entries use each.")
@BIB_FILE
@JSON_OPTION
def keywords_list_cmd(bib_file: str, as_json: bool) -> None:
    """List the keywords of BIB_FILE with the number of entries using each.

    Most used first. Before adding keywords to entries, reuse these rather
    than inventing near-duplicates.
    """
    ranked = keyword_counts(_load(bib_file))
    if as_json:
        _print_json([{"keyword": k, "count": n} for k, n in ranked])
    else:
        for k, n in ranked:
            click.echo(f"{n}\t{k}")


@keywords_cmd.command("edit")
@BIB_FILE
@click.argument("keys", nargs=-1, required=True)
@click.option("--add", "add", metavar="KW,...", help="Keywords to add.")
@click.option("--remove", "remove", metavar="KW,...", help="Keywords to remove.")
@DRY_RUN_OPTION
@JSON_OPTION
def keywords_edit_cmd(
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
    `bibtui keywords list FILE` first to reuse existing keywords. If any key
    is missing, nothing is changed and the exit status is 3.

    \b
    Example:
      bibtui keywords edit refs.bib Smith2020 Jones2015 --add firn,Greenland --remove todo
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


@keywords_cmd.command("rename")
@BIB_FILE
@click.argument("old")
@click.argument("new")
@DRY_RUN_OPTION
@JSON_OPTION
def keywords_rename_cmd(
    bib_file: str, old: str, new: str, dry_run: bool, as_json: bool
) -> None:
    """Rename the keyword OLD to NEW in every entry of BIB_FILE.

    Any case of OLD is renamed, so this also unifies the case. An entry that
    already has NEW keeps it once: renaming merges the two keywords.

    \b
    Examples:
      bibtui keywords rename refs.bib remote-sensing "remote sensing"
      bibtui keywords rename refs.bib greenland Greenland   # unify the case
    """
    old, new = old.strip(), new.strip()
    if not old or not new or "," in old or "," in new:
        raise click.BadParameter(
            "give one keyword each, without commas", param_hint="OLD NEW"
        )
    entries = _load(bib_file)
    changed = rename_keyword(entries, old, new)
    _write(entries, bib_file, dry_run, bool(changed))
    _report_changed(changed, dry_run, as_json)


@keywords_cmd.command("delete")
@BIB_FILE
@click.argument("keywords", nargs=-1, required=True)
@DRY_RUN_OPTION
@JSON_OPTION
def keywords_delete_cmd(
    bib_file: str, keywords: tuple[str, ...], dry_run: bool, as_json: bool
) -> None:
    """Remove the KEYWORDS from every entry of BIB_FILE (any case).

    \b
    Example:
      bibtui keywords delete refs.bib todo tmp --dry-run
    """
    deleted = split_keywords(",".join(keywords))
    if not deleted:
        raise click.BadParameter("give at least one keyword", param_hint="KEYWORDS")
    entries = _load(bib_file)
    changed = delete_keywords(entries, deleted)
    _write(entries, bib_file, dry_run, bool(changed))
    _report_changed(changed, dry_run, as_json)


# ── Add: import ────────────────────────────────────────────────────────────

_ARXIV_ID_RE = re.compile(
    r"^(?:arxiv:|https?://arxiv\.org/(?:abs|pdf)/)?"
    r"(\d{4}\.\d{4,5}(?:v\d+)?|[a-z-]+(?:\.[a-z]{2})?/\d{7}(?:v\d+)?)(?:\.pdf)?$",
    re.IGNORECASE,
)
_EXPLICIT_PREFIX_RE = re.compile(r"^(doi|arxiv|isbn):\s*(.+)$", re.IGNORECASE)
# Statuses after which a source counts as imported.
_IMPORT_OK = {"added", "linked", "already_present"}


def _classify_source(source: str) -> tuple[str, str]:
    """``(kind, value)`` for an ``import`` SOURCE; a usage error if unknown.

    The kind is ``doi``, ``arxiv``, ``isbn``, ``pdf`` or ``bibtex``. A
    ``doi:``, ``arxiv:`` or ``isbn:`` prefix says which one it is.
    """
    from bibtui.bib.library import _DOI_SHAPE_RE
    from bibtui.utils.doi import normalize_doi
    from bibtui.utils.isbn import normalize_isbn

    text = source.strip()
    if text == "-":
        return "bibtex", "-"
    path = Path(text).expanduser()
    if path.is_file():
        return ("pdf" if path.suffix.lower() == ".pdf" else "bibtex"), str(path)

    explicit = _EXPLICIT_PREFIX_RE.match(text)
    kind = explicit.group(1).lower() if explicit else None
    value = explicit.group(2).strip() if explicit else text
    if kind in (None, "doi"):
        doi = normalize_doi(value, lower=False)
        if _DOI_SHAPE_RE.match(doi):
            return "doi", doi
    if kind in (None, "arxiv"):
        m = _ARXIV_ID_RE.match(value if kind is None else f"arxiv:{value}")
        if m:
            return "arxiv", m.group(1)
    if kind in (None, "isbn") and normalize_isbn(value):
        return "isbn", value
    if kind:
        raise click.BadParameter(f"not a valid {kind}: {value!r}", param_hint="SOURCE")
    if path.suffix.lower() in (".pdf", ".bib"):
        raise click.BadParameter(f"no such file: {text}", param_hint="SOURCE")
    raise click.BadParameter(
        f"{text!r} is not a DOI, arXiv id, ISBN, PDF or .bib file", param_hint="SOURCE"
    )


def _fetch_identifier(kind: str, value: str) -> BibEntry:
    from bibtui.bib.arxiv import fetch_by_arxiv_id
    from bibtui.bib.doi import fetch_by_doi
    from bibtui.bib.isbn import fetch_by_isbn

    fetch = {"doi": fetch_by_doi, "arxiv": fetch_by_arxiv_id, "isbn": fetch_by_isbn}
    return fetch[kind](value)


def _read_bibtex(value: str) -> list[BibEntry]:
    """The entries of the .bib file *value*, or of standard input for ``-``."""
    if value == "-":
        return parser.bibtex_str_to_entries(click.get_text_stream("stdin").read())
    return _quiet_parse(lambda: parser.load_library(value)[0])


def _quiet_parse(load):
    """Run *load* with bibtexparser's own error logging silenced."""
    log = logging.getLogger("bibtexparser")
    level = log.level
    log.setLevel(logging.CRITICAL)
    try:
        return load()
    finally:
        log.setLevel(level)


class _Importer:
    """Adds entries to *entries* the way the TUI's Import does, one at a time."""

    def __init__(
        self,
        entries: list[BibEntry],
        *,
        base_dir: str,
        keywords: list[str],
        dry_run: bool,
    ) -> None:
        from bibtui.pdf.import_scan import entry_identity_keys

        self.entries = entries
        self.base_dir = base_dir
        self.keywords = keywords
        self.dry_run = dry_run
        self.changed = False
        # Identity (DOI, arXiv DOI, ISBN) → entry, for PDF import's checks.
        self.existing: dict[str, BibEntry] = {}
        for e in entries:
            for identity in entry_identity_keys(e):
                self.existing.setdefault(identity, e)
        self.seen: set[str] = set()

    def _remember(self, entry: BibEntry) -> None:
        from bibtui.pdf.import_scan import entry_identity_keys

        for identity in entry_identity_keys(entry):
            self.existing.setdefault(identity, entry)
            self.seen.add(identity)

    def add(
        self, entry: BibEntry, result: dict, *, key: str | None, pdf: str | None
    ) -> None:
        """Add *entry* (unless it is already there) and update *result*."""
        from bibtui.bib.library import _normalized_title, prepare_import

        existing = _find_existing(entry, self.entries) or next(
            (
                e
                for e in self.entries
                if e.key == entry.key
                and _normalized_title(e.title) == _normalized_title(entry.title)
            ),
            None,
        )
        if existing is not None:
            result.update(status="already_present", key=existing.key)
            result["title"] = existing.title_plain
            if pdf and not existing.file:
                self._link(Path(pdf), existing, result)
                if result["status"] != "failed":
                    result["status"] = "linked"
            return
        if key:
            entry.key = key.strip()
        proposed_key = entry.key
        error = prepare_import(entry, self.entries)
        if error:
            result.update(status="failed", message=error)
            return
        tag_entry(entry, self.keywords)
        if pdf:
            self._link(Path(pdf), entry, result)
            if result.get("status") == "failed":
                return
        self.entries.append(entry)
        self._remember(entry)
        self.changed = True
        result.update(status="added", key=entry.key, title=entry.title_plain)
        if entry.key != proposed_key:
            result["renamed_from"] = proposed_key

    def _link(self, pdf: Path, entry: BibEntry, result: dict) -> None:
        try:
            _link_pdf(pdf, entry, self.base_dir, self.dry_run)
        except click.ClickException as e:
            result.update(status="failed", message=e.message)
            return
        result["file"] = entry.file
        self.changed = True

    def import_pdf(self, path: str, result: dict) -> bool:
        """Import the PDF *path*; whether its metadata was looked up online."""
        from bibtui.pdf.import_scan import ImportStatus, process_pdf

        row = process_pdf(path, self.existing, self.seen)
        result.update(status=str(row.status), message=row.message)
        if row.candidates:
            result["candidates"] = row.candidates
        entry = row.entry
        if row.status == ImportStatus.MATCHED and entry is not None:
            del result["message"]
            self.add(entry, result, key=None, pdf=path)
        elif row.status == ImportStatus.LINK_EXISTING and entry is not None:
            del result["message"]
            self._link(Path(path), entry, result)
            if result.get("status") != "failed":
                result.update(status="linked", key=entry.key, title=entry.title_plain)
                self.seen.update(_identities(entry))
        elif entry is not None:
            result.update(key=entry.key, title=entry.title_plain)
        return row.status in (ImportStatus.MATCHED, ImportStatus.LOOKUP_FAILED)


def _identities(entry: BibEntry) -> list[str]:
    from bibtui.pdf.import_scan import entry_identity_keys

    return entry_identity_keys(entry)


@click.command(
    "import", short_help="Import entries from DOIs, arXiv ids, ISBNs, PDFs, .bib files."
)
@BIB_FILE
@click.argument("sources", nargs=-1, required=True)
@click.option("--keywords", metavar="KW,...", help="Keywords for the new entries.")
@click.option(
    "--key", help="Cite key for the new entry (with one DOI, arXiv id, ISBN or entry)."
)
@click.option(
    "--pdf",
    type=click.Path(exists=True, dir_okay=False),
    help="A PDF of the work (with one DOI, arXiv id, ISBN or entry); it is moved "
    "into the PDF directory and linked.",
)
@PDF_DIR_OPTION
@DRY_RUN_OPTION
@JSON_OPTION
def import_cmd(
    bib_file: str,
    sources: tuple[str, ...],
    keywords: str | None,
    key: str | None,
    pdf: str | None,
    pdf_dir: str | None,
    dry_run: bool,
    as_json: bool,
) -> None:
    """Import entries into BIB_FILE from DOIs, arXiv ids, ISBNs, PDFs or .bib files.

    Each SOURCE is recognised by its form: a DOI (10.… or a doi.org link), an
    arXiv id (2101.00001, hep-th/9711200), an ISBN, a PDF file, a .bib file,
    or - for BibTeX on standard input. A doi:, arxiv: or isbn: prefix says
    which it is. Like the TUI's Import, metadata is fetched online, and a
    PDF's DOI, arXiv id or ISBN is found in the PDF; imported PDFs are moved
    into the PDF directory and linked.

    A work already in the library (same DOI, arXiv id or ISBN, or same cite
    key and title) is not added again. A taken cite key gets a letter
    (Smith2020a). Statuses: added, linked (a PDF linked to an entry that had
    none), already_present, ambiguous (a PDF naming several DOIs),
    no_identifier, not_found, lookup_failed, invalid, failed. Exit status 1
    unless every source was added, linked or already present.

    \b
    Examples:
      bibtui import refs.bib 10.5194/tc-15-1-2021 --keywords firn
      bibtui import refs.bib 2101.00001 978-0-12-369461-4
      bibtui import refs.bib ~/Downloads/*.pdf --dry-run
      bibtui import refs.bib 10.1000/xyz --pdf ~/Downloads/paper.pdf
      bibtui import refs.bib colleague.bib
      printf '%s' "$BIBTEX" | bibtui import refs.bib -
    """
    classified = [(source, *_classify_source(source)) for source in sources]
    if sum(1 for _, kind, value in classified if value == "-") > 1:
        raise click.BadParameter("- can be given only once", param_hint="SOURCE")
    if key or pdf:
        option = "--key" if key else "--pdf"
        if len(classified) != 1 or classified[0][1] == "pdf":
            raise click.UsageError(
                f"{option} needs exactly one DOI, arXiv id, ISBN or BibTeX entry"
            )
    needs_pdf_dir = bool(pdf) or any(kind == "pdf" for _, kind, _ in classified)
    base_dir = _pdf_dir(pdf_dir, required=needs_pdf_dir and not dry_run)
    # pypdf logs its own warnings about damaged files ("invalid pdf header");
    # each file's status already says what went wrong.
    logging.getLogger("pypdf").setLevel(logging.ERROR)

    entries = _load(bib_file)
    importer = _Importer(
        entries,
        base_dir=base_dir,
        keywords=split_keywords(keywords or ""),
        dry_run=dry_run,
    )
    online = sum(1 for _, kind, _ in classified if kind != "bibtex")
    looked_up = 0
    results: list[dict] = []
    for source, kind, value in classified:
        if kind != "bibtex":
            if looked_up:
                time.sleep(_LOOKUP_PAUSE_SECONDS)
            looked_up += 1
            if online > 1:
                click.echo(f"[{looked_up}/{online}] {source}", err=True)
        if kind == "pdf":
            result = {"source": source, "kind": kind, "status": "", "key": ""}
            importer.import_pdf(value, result)
            results.append(result)
        elif kind == "bibtex":
            results += _import_bibtex(importer, source, value, key=key, pdf=pdf)
        else:
            result = {"source": source, "kind": kind, "status": "", "key": ""}
            try:
                entry = _fetch_identifier(kind, value)
            except LookupError as e:
                result.update(status="not_found", message=str(e))
            except ValueError as e:  # an invalid ISBN
                result.update(status="invalid", message=str(e))
            except Exception as e:  # noqa: BLE001 — httpx, or httpx2 from habanero
                result.update(
                    status="lookup_failed", message=f"could not fetch metadata: {e}"
                )
            else:
                importer.add(entry, result, key=key, pdf=pdf)
            results.append(result)

    _write(entries, bib_file, dry_run, importer.changed)
    if as_json:
        _print_json({"dry_run": dry_run, "results": results})
    else:
        for r in results:
            detail = r.get("key") or r.get("message", "")
            if r.get("candidates"):
                detail += " " + ", ".join(r["candidates"])
            if r.get("renamed_from"):
                detail += f" (key {r['renamed_from']} was taken)"
            click.echo(f"{r['status']}\t{r['source']}\t{detail}")
        _dry_run_note(dry_run)
    if any(r["status"] not in _IMPORT_OK for r in results):
        sys.exit(EXIT_FAILED)


def _import_bibtex(
    importer: _Importer, source: str, value: str, *, key: str | None, pdf: str | None
) -> list[dict]:
    """Import every entry of a .bib file (or standard input); one result each."""
    try:
        new_entries = _read_bibtex(value)
    except Exception as e:  # noqa: BLE001 — bibtexparser raises many kinds
        return [
            {
                "source": source,
                "kind": "bibtex",
                "status": "invalid",
                "key": "",
                "message": f"could not read BibTeX: {e}",
            }
        ]
    if not new_entries:
        return [
            {
                "source": source,
                "kind": "bibtex",
                "status": "invalid",
                "key": "",
                "message": "no BibTeX entry found",
            }
        ]
    if (key or pdf) and len(new_entries) > 1:
        option = "--key" if key else "--pdf"
        raise click.UsageError(
            f"{option} needs exactly one entry; {source} has {len(new_entries)}"
        )
    results = []
    for entry in new_entries:
        result = {"source": source, "kind": "bibtex", "status": "", "key": entry.key}
        importer.add(entry, result, key=key, pdf=pdf)
        results.append(result)
    return results


# ── Change: edit ───────────────────────────────────────────────────────────

# Fields edit stores somewhere else than the field of the same name, with
# what they accept.
_SPECIAL_SET_FIELDS = {
    "rating": "0 to 5",
    "read_state": "to-read, skimmed, read or empty",
    "urgency": "high, medium, low or unset",
}
# Other names for them: JabRef's field names.
_FIELD_ALIASES = {"priority": "urgency", "readstatus": "read_state"}
_FIELD_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")


def _parse_edit_items(
    items: tuple[str, ...], stdin_field: str | None
) -> tuple[list[str], list[tuple[str, str]]]:
    """Split ``edit``'s arguments into cite keys and ``(field, value)`` pairs."""
    keys: list[str] = []
    pairs: list[tuple[str, str]] = []
    for item in items:
        name, sep, value = item.partition("=")
        if sep:
            pairs.append((name.strip().lower(), value.strip()))
        else:
            keys.append(item)
    if stdin_field:
        pairs.append(
            (stdin_field.strip().lower(), click.get_text_stream("stdin").read().strip())
        )
    checked = []
    for name, value in pairs:
        name = _FIELD_ALIASES.get(name, name)
        if name in ("key", "id", "entrytype"):
            raise click.BadParameter(
                "the cite key can't be changed with edit; change it in the TUI",
                param_hint="FIELD=VALUE",
            )
        if name == "keywords":
            raise click.BadParameter(
                "change keywords with `bibtui keywords edit`",
                param_hint="FIELD=VALUE",
            )
        if not _FIELD_NAME_RE.match(name):
            raise click.BadParameter(
                f"not a field name: {name!r}", param_hint="FIELD=VALUE"
            )
        checked.append((name, value))
    return keys, checked


def _parse_fill_fields(value: str) -> list[str]:
    from bibtui.bib.library import FILLABLE_FIELDS

    names = split_keywords(value)
    if names == ["all"]:
        return list(FILLABLE_FIELDS)
    unknown = [n for n in names if n not in FILLABLE_FIELDS]
    if unknown or not names:
        raise click.BadParameter(
            f"can't fill {', '.join(unknown) or 'nothing'}; choose from "
            f"{', '.join(FILLABLE_FIELDS)} or all",
            param_hint="--fill",
        )
    return names


@click.command("edit", short_help="Set fields, or fill them in from the DOI.")
@BIB_FILE
@click.argument("items", nargs=-1, metavar="[KEY...] [FIELD=VALUE...]")
@click.option("--query", help="Edit the entries matching this search query.")
@click.option("--all", "edit_all", is_flag=True, help="Edit every entry in the file.")
@click.option(
    "--fill",
    "fill_fields",
    metavar="FIELD,...",
    help="Fill in these fields, if missing, from each entry's DOI, or 'all': "
    "abstract, title, author, year, journal, volume, number, pages, publisher, url.",
)
@click.option(
    "--stdin",
    "stdin_field",
    metavar="FIELD",
    help="Read FIELD's value from standard input (for long text; one entry only).",
)
@DRY_RUN_OPTION
@JSON_OPTION
def edit_cmd(
    bib_file: str,
    items: tuple[str, ...],
    query: str | None,
    edit_all: bool,
    fill_fields: str | None,
    stdin_field: str | None,
    dry_run: bool,
    as_json: bool,
) -> None:
    """Change fields of entries in BIB_FILE: set them, or fill them in from the DOI.

    Choose the entries with cite keys, --query or --all (with keys and
    --query, the keys that match). Then:

    \b
    FIELD=VALUE    stores VALUE as written, as BibTeX (LaTeX stays as it is).
                   FIELD= with nothing after it removes the field, and type=
                   changes the entry type. read_state (to-read, skimmed, read),
                   urgency (high, medium, low, unset) and rating (0-5) are
                   checked, as in the TUI.
    --fill FIELDS  looks up each entry's DOI (CrossRef or doi.org; abstracts
                   also from OpenAlex) and fills in the fields it doesn't have
                   yet. A field that has a value is never changed.

    Values you give are set first, so a corrected DOI is used to fill. The
    cite key can't be changed here; keywords are changed with
    `bibtui keywords edit`. A value that would break the file is refused.

    Fill statuses: filled, nothing_found (no source had it), complete,
    no_doi, not_found (the DOI is unknown), failed (network). Exit status 1
    if any lookup failed or a DOI was unknown.

    \b
    Examples:
      bibtui edit refs.bib Smith2020 year=2021 urgency=high rating=4
      bibtui edit refs.bib --query 'k:albedo' read_state=read --dry-run
      bibtui edit refs.bib --query 'NOT ab:*' --fill abstract
      bibtui edit refs.bib Smith2020 doi=10.5194/tc-15-1-2021 --fill all
      cat abstract.txt | bibtui edit refs.bib Smith2020 --stdin abstract
    """
    keys, pairs = _parse_edit_items(items, stdin_field)
    names = _parse_fill_fields(fill_fields) if fill_fields is not None else []
    if not pairs and not names:
        raise click.UsageError("give FIELD=VALUE, --stdin FIELD or --fill FIELDS")
    if not (keys or query or edit_all):
        # An empty key list from a failed search must not mean the whole
        # library.
        raise click.UsageError(
            "give cite keys, --query QUERY, or --all for every entry"
        )
    if keys and edit_all:
        raise click.UsageError("give cite keys or --all, not both")
    if stdin_field and (len(keys) != 1 or query or edit_all):
        raise click.UsageError("--stdin needs exactly one cite key")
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

    changed = _set_fields(targets, pairs) if pairs else []
    fill: dict | None = None
    if names:
        results, summary = _fill_entries(targets, names, report_all=bool(keys))
        fill = {"summary": summary, "results": results}
    filled = bool(fill and fill["summary"]["filled"])
    _write(entries, bib_file, dry_run, bool(changed) or filled)

    if as_json:
        out: dict = {"dry_run": dry_run, "changed": changed}
        if fill is not None:
            out["fill"] = fill
        _print_json(out)
    else:
        for item in changed:
            for name, change in item["fields"].items():
                click.echo(
                    f"{item['key']}\t{name}: {_short(change['old'])} → "
                    f"{_short(change['new'])}"
                )
        if pairs:
            noun = "entry" if len(changed) == 1 else "entries"
            click.echo(f"{len(changed)} {noun} changed", err=True)
        if fill is not None:
            for r in fill["results"]:
                detail = ", ".join(r.get("fields", {})) or r.get("message", "")
                click.echo(f"{r['status']}\t{r['key']}\t{detail}")
            click.echo(
                "fill: "
                + (
                    ", ".join(f"{n} {s}" for s, n in fill["summary"].items() if n)
                    or "no entries"
                ),
                err=True,
            )
        _dry_run_note(dry_run)
    if fill and (fill["summary"]["failed"] or fill["summary"]["not_found"]):
        sys.exit(EXIT_FAILED)


def _set_fields(targets: list[BibEntry], pairs: list[tuple[str, str]]) -> list[dict]:
    """Set *pairs* on every entry of *targets*; the entries that changed.

    If any entry would no longer be valid BibTeX, every entry is restored
    and the command fails, so nothing is written.
    """
    import copy

    before = {id(e): copy.deepcopy(e) for e in targets}
    changed: list[dict] = []
    try:
        for entry in targets:
            fields: dict[str, dict[str, str]] = {}
            for name, value in pairs:
                old, new = _set_field(entry, name, value)
                if old != new:
                    fields[name] = {"old": old, "new": new}
            if fields and not _serializable(entry):
                _fail(
                    EXIT_USAGE,
                    "these values would break the .bib file (unbalanced braces?)",
                )
            if fields:
                changed.append({"key": entry.key, "fields": fields})
    except click.ClickException:
        for entry in targets:
            entry.__dict__.update(before[id(entry)].__dict__)
        raise
    return changed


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
    if name == "urgency":
        by_label = {label: n for n, label in PRIORITY_LABELS.items()}
        number = by_label.get(value.lower() or "unset")
        if number is None:
            raise click.BadParameter(
                f"{value!r}; use {_SPECIAL_SET_FIELDS['urgency']}",
                param_hint="urgency",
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
            "no PDF directory: pass --pdf-dir, or set one with "
            "`bibtui settings pdf_base_dir=DIR`"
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


def _find_existing(entry: BibEntry, entries: list[BibEntry]) -> BibEntry | None:
    """The entry of *entries* for the same work (same DOI, arXiv id or ISBN)."""
    from bibtui.pdf.import_scan import entry_identity_keys

    wanted = set(entry_identity_keys(entry))
    if not wanted:
        return None
    return next(
        (e for e in entries if wanted.intersection(entry_identity_keys(e))), None
    )


# ── Other: settings ────────────────────────────────────────────────────────

# What each setting holds, by its name in config (see SETTINGS_FIELDS).
_SETTING_KINDS = {
    "pdf_base_dir": "dir",
    "pdf_download_dir": "dir",
    "unpaywall_email": "email",
    "openalex_api_key": "secret",
    "auto_fetch_pdf": "bool",
    "check_for_updates": "bool",
    "default_citation_style": "style",
}
_TRUE = {"true", "yes", "on", "1"}
_FALSE = {"false", "no", "off", "0"}


def _citation_styles() -> list[str]:
    """The CSL styles in ~/.config/bibtui/csl, by key (file name)."""
    from bibtui.utils.config import csl_dir, ensure_csl_styles

    ensure_csl_styles()
    return sorted(p.stem for p in csl_dir().glob("*.csl"))


def _setting_value(name: str, raw: str):
    """*raw* checked and converted for the setting *name*."""
    kind = _SETTING_KINDS[name]
    value = raw.strip()
    if kind == "bool":
        if value.lower() in _TRUE:
            return True
        if value.lower() in _FALSE:
            return False
        raise click.BadParameter(f"{value!r}; use true or false", param_hint=name)
    if kind == "dir" and value:
        # Absolute, so the TUI finds it whatever directory it is started in.
        return str(Path(value).expanduser().resolve())
    if kind == "email" and value and ("@" not in value or " " in value):
        raise click.BadParameter(f"not an email address: {value!r}", param_hint=name)
    if kind == "style":
        styles = _citation_styles()
        if value not in styles:
            raise click.BadParameter(
                f"{value!r}; installed styles: {', '.join(styles)}", param_hint=name
            )
    return value


def _shown_setting(name: str, value):
    """*value* as printed: an API key only by its last characters."""
    if _SETTING_KINDS[name] == "secret" and value:
        return "…" + value[-4:]
    return value


def _setting_text(value, empty: str = "(empty)") -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value) if value else empty


@click.command(
    "settings", short_help="Show or change the settings, as in the Settings dialog."
)
@click.argument("assignments", nargs=-1, metavar="[NAME=VALUE...]")
@DRY_RUN_OPTION
@JSON_OPTION
def settings_cmd(assignments: tuple[str, ...], dry_run: bool, as_json: bool) -> None:
    """Show the settings, or change them with NAME=VALUE.

    These are the settings of the TUI's Settings dialog (Ctrl+P → Settings),
    stored in ~/.config/bibtui/config.toml:

    \b
    pdf_base_dir            where PDFs are stored and looked up
    pdf_download_dir        where Add PDF looks for PDFs (default ~/Downloads)
    unpaywall_email         email for open-access lookups at Unpaywall
    openalex_api_key        free OpenAlex API key, for more PDFs (optional)
    auto_fetch_pdf          fetch the PDF after Import by DOI (true/false)
    check_for_updates       check PyPI for new releases (true/false)
    default_citation_style  style of the citation preview, e.g. apa

    Directories are stored as absolute paths. NAME= with nothing after it
    clears a text setting. The API key is printed only by its last
    characters. An open TUI picks up the changes within a few seconds.

    \b
    Examples:
      bibtui settings --json
      bibtui settings pdf_base_dir=~/papers unpaywall_email=me@example.org
      bibtui settings auto_fetch_pdf=false --dry-run
    """
    from bibtui.utils.config import CONFIG_PATH, load_config, save_config

    pairs: list[tuple[str, str]] = []
    for item in assignments:
        name, sep, value = item.partition("=")
        name = name.strip().lower()
        if not sep:
            raise click.BadParameter(
                f"expected NAME=VALUE, got {item!r}", param_hint="NAME=VALUE"
            )
        if name not in _SETTING_KINDS:
            raise click.BadParameter(
                f"no setting {name!r}; choose from {', '.join(_SETTING_KINDS)}",
                param_hint="NAME=VALUE",
            )
        pairs.append((name, value))
    if dry_run and not pairs:
        raise click.UsageError("--dry-run needs NAME=VALUE")

    config = load_config()
    changed: dict[str, dict] = {}
    warnings: list[str] = []
    for name, raw in pairs:
        value = _setting_value(name, raw)
        old = getattr(config, name)
        if value != old:
            setattr(config, name, value)
            changed[name] = {
                "old": _shown_setting(name, old),
                "new": _shown_setting(name, value),
            }
        if _SETTING_KINDS[name] == "dir" and value and not Path(value).is_dir():
            warnings.append(f"{name}: {value} does not exist yet")
    if changed and not dry_run:
        save_config(config)

    settings = {n: _shown_setting(n, getattr(config, n)) for n in _SETTING_KINDS}
    for warning in warnings:
        click.echo(f"warning: {warning}", err=True)
    if as_json:
        out: dict = {"config_file": str(CONFIG_PATH), "settings": settings}
        if pairs:
            out = {"dry_run": dry_run, "changed": changed, **out}
        if warnings:
            out["warnings"] = warnings
        _print_json(out)
        return
    if pairs:
        for name, change in changed.items():
            old, new = _setting_text(change["old"]), _setting_text(change["new"])
            click.echo(f"{name}: {old} → {new}")
        if not changed:
            click.echo("nothing changed", err=True)
        _dry_run_note(dry_run)
        return
    for name, value in settings.items():
        click.echo(f"{name} = {_setting_text(value, empty='')}")
    click.echo(f"(stored in {CONFIG_PATH})", err=True)


def _skill_target(project: bool, skills_dir: str | None) -> tuple[Path, str]:
    """The SKILL.md to install, and the flag that names it (for messages)."""
    from bibtui.agent_skill import dir_skill_path, global_skill_path, project_skill_path

    if project and skills_dir:
        raise click.UsageError("give --project or --dir, not both")
    if skills_dir:
        return dir_skill_path(skills_dir), f" --dir {skills_dir}"
    if project:
        return project_skill_path(), " --project"
    return global_skill_path(), ""


@click.group(
    "skill",
    invoke_without_command=True,
    short_help="Print or install the skill that teaches AI agents bibtui.",
)
@click.option(
    "--body",
    is_flag=True,
    help="Leave out the header between the --- lines, for AGENTS.md.",
)
@click.pass_context
def skill_cmd(ctx: click.Context, body: bool) -> None:
    """Print the skill that teaches AI agents to use bibtui, or install it.

    The skill is an Agent Skill (agentskills.io): a SKILL.md file that Claude
    Code, Codex, GitHub Copilot, Cursor and other agents read from their
    skills folder, and use when you ask about a .bib file.

    \b
    bibtui skill install                    Claude Code, all your projects
    bibtui skill install --project          Claude Code, this project only
    bibtui skill install --dir .github/skills    any agent's skills folder
    bibtui skill status                     is it installed, and up to date?
    bibtui skill --body >> AGENTS.md        agents without skill support

    The skill ships with bibtui, so it always describes the commands of the
    version you have. After upgrading bibtui, install it again.
    """
    if ctx.invoked_subcommand is not None:
        return
    from bibtui.agent_skill import skill_body, skill_text

    click.echo(skill_body() if body else skill_text(), nl=False)


PROJECT_OPTION = click.option(
    "--project",
    is_flag=True,
    help="Claude Code's skills folder in this project: .claude/skills/.",
)
DIR_OPTION = click.option(
    "--dir",
    "skills_dir",
    type=click.Path(file_okay=False),
    help="Another agent's skills folder; the skill goes into DIR/bibtui/.",
)


@skill_cmd.command("install")
@PROJECT_OPTION
@DIR_OPTION
@DRY_RUN_OPTION
@JSON_OPTION
def skill_install_cmd(
    project: bool, skills_dir: str | None, dry_run: bool, as_json: bool
) -> None:
    """Install the skill, or update it to this version.

    Without options, for Claude Code in all your projects
    (~/.claude/skills/, or $CLAUDE_CONFIG_DIR/skills/). --project puts it in
    .claude/skills/ here; --dir in any agent's skills folder, such as
    .github/skills for GitHub Copilot. See your agent's documentation, or
    agentskills.io, for where it looks for skills.
    """
    from bibtui import __version__
    from bibtui.agent_skill import display_path, install_skill

    path, _ = _skill_target(project, skills_dir)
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
    agent = "Your agent" if skills_dir else "Claude Code"
    click.echo(f"{agent} now uses bibtui when you ask about a .bib file.")


@skill_cmd.command("status")
@click.option(
    "--dir",
    "skills_dirs",
    multiple=True,
    type=click.Path(file_okay=False),
    help="Also check this skills folder. Repeatable.",
)
@JSON_OPTION
def skill_status_cmd(skills_dirs: tuple[str, ...], as_json: bool) -> None:
    """Show where the skill is installed and whether it is up to date.

    Checks Claude Code's folders (all projects, and this project), plus each
    --dir.
    """
    from bibtui import __version__
    from bibtui.agent_skill import display_path, skill_status

    places = [
        ("global", *_skill_target(False, None)),
        ("project", *_skill_target(True, None)),
        *(("dir", *_skill_target(False, d)) for d in skills_dirs),
    ]
    rows = [
        {"where": where, "path": str(path), "status": skill_status(path), "flag": flag}
        for where, path, flag in places
    ]
    if as_json:
        _print_json(
            {
                "version": __version__,
                "places": [
                    {k: r[k] for k in ("where", "path", "status")} for r in rows
                ],
            }
        )
        return
    for r in rows:
        label = {
            "missing": "not installed",
            "current": "up to date",
            "outdated": f"differs from bibtui {__version__}'s skill: run "
            f"`bibtui skill install{r['flag']}` to update it",
        }[r["status"]]
        click.echo(f"{r['where']:8} {display_path(Path(r['path']))}: {label}")


COMMANDS = (
    search_cmd,
    show_cmd,
    import_cmd,
    edit_cmd,
    keywords_cmd,
    settings_cmd,
    skill_cmd,
)
