"""Keyword operations shared by the TUI and the CLI.

Keywords live in an entry's ``keywords`` field as a comma-separated list.
An entry whose keywords don't change is never rewritten, so its formatting
(``a,b`` versus ``a, b``) stays as it was and saving produces no diff for it.
"""

from collections import Counter
from collections.abc import Iterable

from bibtui.bib.models import BibEntry


def split_keywords(text: str) -> list[str]:
    """``"a, b,,c "`` → ``["a", "b", "c"]``."""
    return [k.strip() for k in text.split(",") if k.strip()]


def keyword_counts(entries: Iterable[BibEntry]) -> list[tuple[str, int]]:
    """Each keyword with the number of entries using it, most used first.

    Ties are sorted alphabetically, ignoring case.
    """
    counter: Counter[str] = Counter()
    for e in entries:
        counter.update(dict.fromkeys(e.keywords_list, 1))
    return sorted(counter.items(), key=lambda kv: (-kv[1], kv[0].casefold()))


def _fold(keyword: str, ignore_case: bool) -> str:
    return keyword.casefold() if ignore_case else keyword


def _set_keywords(entry: BibEntry, keywords: list[str]) -> bool:
    """Store *keywords* on *entry*; whether that changed the list."""
    if keywords == entry.keywords_list:
        return False
    entry.keywords = ", ".join(keywords)
    return True


def tag_entry(
    entry: BibEntry,
    add: Iterable[str] = (),
    remove: Iterable[str] = (),
    *,
    ignore_case: bool = True,
) -> bool:
    """Add and remove keywords on *entry*; whether it changed.

    A keyword already present (ignoring case, by default) isn't added again.
    Removing happens before adding.
    """
    drop = {_fold(k, ignore_case) for k in remove}
    kept = [k for k in entry.keywords_list if _fold(k, ignore_case) not in drop]
    present = {_fold(k, ignore_case) for k in kept}
    for k in add:
        if _fold(k, ignore_case) not in present:
            kept.append(k)
            present.add(_fold(k, ignore_case))
    return _set_keywords(entry, kept)


def delete_keywords(
    entries: Iterable[BibEntry], names: Iterable[str], *, ignore_case: bool = True
) -> list[BibEntry]:
    """Remove the keywords *names* from every entry; the entries changed."""
    names = list(names)
    return [e for e in entries if tag_entry(e, remove=names, ignore_case=ignore_case)]


def rename_keyword(
    entries: Iterable[BibEntry], old: str, new: str, *, ignore_case: bool = True
) -> list[BibEntry]:
    """Rename *old* to *new* in every entry; the entries changed.

    Renaming to a keyword an entry already has merges the two. With
    *ignore_case*, every case variant of *old* is renamed, so
    ``rename_keyword(entries, "greenland", "Greenland")`` unifies them.
    """
    target = _fold(old, ignore_case)
    changed = []
    for e in entries:
        current = e.keywords_list
        if not any(_fold(k, ignore_case) == target for k in current):
            continue
        renamed: list[str] = []
        seen: set[str] = set()
        for k in current:
            k = new if _fold(k, ignore_case) == target else k
            if _fold(k, ignore_case) not in seen:
                renamed.append(k)
                seen.add(_fold(k, ignore_case))
        if _set_keywords(e, renamed):
            changed.append(e)
    return changed
