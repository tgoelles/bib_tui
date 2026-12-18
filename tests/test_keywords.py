"""Keyword operations shared by the TUI and the CLI (#92)."""

from bibtui.bib.keywords import (
    delete_keywords,
    keyword_counts,
    rename_keyword,
    split_keywords,
    tag_entry,
)
from bibtui.bib.models import BibEntry


def _e(key: str, keywords: str) -> BibEntry:
    return BibEntry(key=key, entry_type="article", keywords=keywords)


def test_split() -> None:
    assert split_keywords(" a, b,,c ") == ["a", "b", "c"]


def test_counts_most_used_first_then_alphabetical() -> None:
    entries = [_e("a", "ice, Snow"), _e("b", "ice, firn"), _e("c", "snow")]
    assert keyword_counts(entries) == [
        ("ice", 2),
        ("firn", 1),
        ("Snow", 1),
        ("snow", 1),
    ]


def test_tag_adds_without_case_duplicates() -> None:
    e = _e("a", "Greenland")
    assert tag_entry(e, add=["greenland", "firn"])
    assert e.keywords == "Greenland, firn"


def test_tag_remove_ignores_case() -> None:
    e = _e("a", "Ice, snow")
    assert tag_entry(e, remove=["ice"])
    assert e.keywords == "snow"


def test_tag_exact_case_when_asked() -> None:
    e = _e("a", "Ice")
    assert not tag_entry(e, remove=["ice"], ignore_case=False)
    assert tag_entry(e, add=["ice"], ignore_case=False)
    assert e.keywords_list == ["Ice", "ice"]


def test_unchanged_entry_keeps_its_formatting() -> None:
    e = _e("a", "ice,snow")
    assert not tag_entry(e, add=["ice"])
    assert e.keywords == "ice,snow"


def test_delete_returns_changed_entries_only() -> None:
    a, b = _e("a", "ice,snow"), _e("b", "Todo, ice")
    assert delete_keywords([a, b], ["todo"]) == [b]
    assert a.keywords == "ice,snow"
    assert b.keywords == "ice"


def test_rename_merges_and_unifies_case() -> None:
    a, b, c = (
        _e("a", "greenland, ice"),
        _e("b", "Greenland"),
        _e("c", "GREENLAND, Greenland"),
    )
    changed = rename_keyword([a, b, c], "greenland", "Greenland")
    assert changed == [a, c]
    assert a.keywords == "Greenland, ice"
    assert c.keywords == "Greenland"


def test_rename_into_existing_keyword_merges() -> None:
    e = _e("a", "remote-sensing, remote sensing, ice")
    assert rename_keyword([e], "remote-sensing", "remote sensing") == [e]
    assert e.keywords == "remote sensing, ice"
