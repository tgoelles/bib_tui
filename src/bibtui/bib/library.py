"""Adding entries to a library, shared by the TUI and the CLI."""

import re
from collections.abc import Iterable
from string import ascii_lowercase

from bibtui.bib.latex import decode_latex
from bibtui.bib.models import BibEntry
from bibtui.utils.dates import extract_date_added, now_date_added_value
from bibtui.utils.doi import normalize_doi


def _normalized_title(title: str) -> str:
    return " ".join(decode_latex(title or "").casefold().split())


def resolve_import_key(
    incoming: BibEntry, entries: list[BibEntry]
) -> tuple[str | None, str | None]:
    """The cite key *incoming* gets in *entries*: ``(key, None)`` or ``(None, error)``.

    A key already taken gets the first free suffix ``a``–``z``, unless the
    entry using it has the same title: then it's most likely the same work,
    and the import is refused.
    """
    base_key = (incoming.key or "").strip()
    if not base_key:
        return None, "Imported entry has no BibTeX key."

    key_collisions = [entry for entry in entries if entry.key == base_key]
    if not key_collisions:
        return base_key, None

    incoming_title = _normalized_title(incoming.title)
    for existing in key_collisions:
        if _normalized_title(existing.title) == incoming_title:
            return (
                None,
                f"BibTeX key '{base_key}' already exists for the same title.",
            )

    used_keys = {entry.key for entry in entries}
    for suffix in ascii_lowercase:
        candidate = f"{base_key}{suffix}"
        if candidate not in used_keys:
            return candidate, None

    return (
        None,
        f"BibTeX key '{base_key}' already exists and all suffixes a-z are used.",
    )


def prepare_import(entry: BibEntry, entries: list[BibEntry]) -> str | None:
    """Make *entry* ready to append to *entries*: a free key, a date-added stamp.

    Returns an error message and leaves *entry* unchanged if it can't be
    added; otherwise ``None``. Does not append.
    """
    key, error = resolve_import_key(entry, entries)
    if error:
        return error
    entry.key = key or entry.key
    # DOI imports already carry a date-added; new and pasted entries don't.
    if not extract_date_added(entry.raw_fields):
        entry.raw_fields["date-added"] = now_date_added_value()
    return None


# ── Filling in missing fields from a DOI ──────────────────────────────────

# Fields ``fill`` can take from the DOI's metadata. Never doi, keywords,
# file or the user's own fields (rating, read state, comment).
FILLABLE_FIELDS = (
    "abstract",
    "title",
    "author",
    "year",
    "journal",
    "volume",
    "number",
    "pages",
    "publisher",
    "url",
)

_DOI_SHAPE_RE = re.compile(r"^10\.\d{4,9}/\S+$")
# Free text from metadata services: & % # are escaped, as the entry form does
# (abstracts are cleaned when fetched, see bibtui.bib.abstracts).
_ESCAPED_FIELDS = frozenset({"title", "journal", "publisher"})
_BARE_SPECIAL_RE = re.compile(r"(?<!\\)([&%#])")


def fillable_doi(entry: BibEntry) -> str:
    """*entry*'s DOI if it looks like one (``10.xxxx/…``), else ``""``.

    Some libraries hold an ISSN or other junk in the doi field; looking that
    up would only fail.
    """
    doi = normalize_doi(entry.doi or "", lower=False)
    return doi if _DOI_SHAPE_RE.match(doi) else ""


def missing_fields(entry: BibEntry, fields: Iterable[str]) -> list[str]:
    return [f for f in fields if not entry.get_field(f).strip()]


def fill_entry(
    entry: BibEntry, fetched: BibEntry, fields: Iterable[str]
) -> dict[str, str]:
    """Copy *fields* that *entry* lacks from *fetched*; the values copied.

    A field that already has a value is never overwritten.
    """
    filled: dict[str, str] = {}
    for name in missing_fields(entry, fields):
        value = fetched.get_field(name).strip()
        if name in _ESCAPED_FIELDS:
            value = _BARE_SPECIAL_RE.sub(r"\\\1", value)
        if value:
            entry.set_field(name, value)
            filled[name] = value
    return filled
