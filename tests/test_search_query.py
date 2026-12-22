"""Unit tests for the search/filter query syntax (bibtui.widgets.entry_list)."""

import re

import pytest

from bibtui.bib.models import BibEntry
from bibtui.bib.search import QueryError, compile_query, matches_query


def _entry(**kwargs) -> BibEntry:
    kwargs.setdefault("entry_type", "article")
    kwargs.setdefault("key", "Test2020")
    return BibEntry(**kwargs)


# ---------------------------------------------------------------------------
# Existing prefixes still work (regression guard)
# ---------------------------------------------------------------------------


def test_plain_words_match_across_title_author_keywords_key() -> None:
    e = _entry(title="Glacier melt", author="Smith", keywords="ice", key="Smith2020")
    assert matches_query(e, "glacier")
    assert matches_query(e, "smith")
    assert not matches_query(e, "nonexistent")


def test_field_prefix_author() -> None:
    e = _entry(author="Jones, A.")
    assert matches_query(e, "a:jones")
    assert not matches_query(e, "a:smith")


def test_closed_year_range_still_works() -> None:
    e = _entry(year="2015")
    assert matches_query(e, "y:2010-2020")
    assert not matches_query(e, "y:2021-2030")


def test_multiple_terms_are_anded() -> None:
    e = _entry(author="Smith", journal="Nature", year="2025")
    assert matches_query(e, "a:smith j:nature y:2025")
    assert not matches_query(e, "a:smith j:nature y:2020")


def test_and_keyword_is_ignored() -> None:
    e = _entry(journal="Nature", year="2025")
    assert matches_query(e, "j:nature AND y:2025")


# ---------------------------------------------------------------------------
# New: open year ranges and comparisons
# ---------------------------------------------------------------------------


def test_open_lower_bound_year_range() -> None:
    assert matches_query(_entry(year="2010"), "y:2010-")
    assert matches_query(_entry(year="2015"), "y:2010-")
    assert not matches_query(_entry(year="2005"), "y:2010-")


def test_open_upper_bound_year_range() -> None:
    assert matches_query(_entry(year="2010"), "y:-2010")
    assert matches_query(_entry(year="2005"), "y:-2010")
    assert not matches_query(_entry(year="2015"), "y:-2010")


def test_year_greater_than() -> None:
    assert matches_query(_entry(year="2015"), "y:>2010")
    assert not matches_query(_entry(year="2010"), "y:>2010")


def test_year_greater_than_or_equal() -> None:
    assert matches_query(_entry(year="2010"), "y:>=2010")
    assert not matches_query(_entry(year="2009"), "y:>=2010")


def test_year_less_than() -> None:
    assert matches_query(_entry(year="2005"), "y:<2010")
    assert not matches_query(_entry(year="2010"), "y:<2010")


def test_year_less_than_or_equal() -> None:
    assert matches_query(_entry(year="2010"), "y:<=2010")
    assert not matches_query(_entry(year="2011"), "y:<=2010")


def test_entry_without_year_never_matches_a_range_or_comparison() -> None:
    e = _entry(year="")
    assert not matches_query(e, "y:2010-")
    assert not matches_query(e, "y:-2010")
    assert not matches_query(e, "y:>2010")
    assert not matches_query(e, "y:<2010")


# ---------------------------------------------------------------------------
# New: quoted values
# ---------------------------------------------------------------------------


def test_quoted_keyword_value_keeps_the_space() -> None:
    e = _entry(keywords="sea ice, climate")
    assert matches_query(e, 'k:"sea ice"')
    assert not matches_query(e, 'k:"lake ice"')


def test_unbalanced_quote_falls_back_instead_of_raising() -> None:
    e = _entry(keywords="sea ice")
    # Must not raise, even mid-typing with an open quote.
    matches_query(e, 'k:"sea ice')


def test_hash_in_query_is_not_treated_as_a_comment() -> None:
    # A citekey or title containing '#' must search in full, not get
    # silently truncated at the '#' as a shell-style comment would be.
    e = _entry(key="rfc-2119#section3")
    assert matches_query(e, "c:rfc-2119#section3")


# ---------------------------------------------------------------------------
# New: read state and priority/urgency prefixes
# ---------------------------------------------------------------------------


def test_read_state_prefix_exact_match() -> None:
    e = _entry(read_state="to-read")
    assert matches_query(e, "r:to-read")
    assert not matches_query(e, "r:read")  # not a substring match


def test_read_state_long_form_prefixes() -> None:
    e = _entry(read_state="skimmed")
    assert matches_query(e, "state:skimmed")
    assert matches_query(e, "read:skimmed")


def test_priority_prefix_matches_label() -> None:
    e = _entry(priority=1)  # "high"
    assert matches_query(e, "pr:high")
    assert matches_query(e, "priority:high")
    assert matches_query(e, "urgency:high")
    assert not matches_query(e, "pr:low")


def test_priority_unset_label() -> None:
    e = _entry(priority=0)
    assert matches_query(e, "pr:unset")


# ---------------------------------------------------------------------------
# Boolean operators (#88)
# ---------------------------------------------------------------------------

SMITH = _entry(
    key="Smith2020",
    author="Smith, John",
    title="Glacier melt",
    keywords="ice",
    journal="Nature",
    year="2020",
    read_state="read",
)
JONES = _entry(
    key="Jones2016",
    author="Jones, Ann",
    title="Ice sheet dynamics",
    keywords="ice, snow",
    journal="Science",
    year="2016",
    read_state="to-read",
)
BROWN = _entry(
    key="Brown2010",
    author="Brown, Bo",
    title="Snow cover",
    keywords="snow",
    journal="Nature",
    year="2010",
)
LIBRARY = [SMITH, JONES, BROWN]


def _keys(query: str) -> list[str]:
    matcher = compile_query(query)
    return [e.key for e in LIBRARY if matcher(e)]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("a:smith OR a:jones", ["Smith2020", "Jones2016"]),
        ("a:smith or a:jones", ["Smith2020", "Jones2016"]),
        ("a:(smith OR jones)", ["Smith2020", "Jones2016"]),
        ("a:(smith OR jones) k:snow", ["Jones2016"]),
        ("k:ice NOT r:read", ["Jones2016"]),
        ("NOT j:nature", ["Jones2016"]),
        ("NOT NOT j:nature", ["Smith2020", "Brown2010"]),
        ("j:(nature OR science) y:2015-", ["Smith2020", "Jones2016"]),
        ('(t:glacier OR t:"ice sheet") y:2015-', ["Smith2020", "Jones2016"]),
        # AND binds tighter than OR, NOT tighter than AND.
        ("k:snow y:2016 OR a:smith", ["Smith2020", "Jones2016"]),
        ("k:snow (y:2016 OR a:smith)", ["Jones2016"]),
        ("k:snow AND NOT y:2016 OR a:smith", ["Smith2020", "Brown2010"]),
        # A prefixed term inside a field group keeps its own field.
        ("a:(smith OR t:snow)", ["Smith2020", "Brown2010"]),
        # Year groups use the range syntax.
        ("y:(2010 OR 2020)", ["Smith2020", "Brown2010"]),
    ],
)
def test_boolean_queries(query: str, expected: list[str]) -> None:
    assert _keys(query) == expected


def test_operators_are_terms_when_quoted_or_prefixed() -> None:
    e = _entry(title="To be or not to be")
    assert matches_query(e, 't:"or"')
    assert matches_query(e, "t:not")
    assert not matches_query(_entry(title="Glacier"), "t:not")


def test_quoted_parentheses_are_literal() -> None:
    e = _entry(title="The (in)stability of ice")
    assert matches_query(e, 't:"(in)stability"')


def test_apostrophe_is_an_ordinary_character() -> None:
    e = _entry(author="O'Brien, Pat")
    assert matches_query(e, "a:o'brien")


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        # Half-typed queries filter as if the missing part weren't there yet.
        ("a:smith OR", ["Smith2020"]),
        ("a:smith OR (", ["Smith2020"]),
        ("a:(smith OR jones", ["Smith2020", "Jones2016"]),
        ("(k:snow", ["Jones2016", "Brown2010"]),
        ("k:ice NOT", ["Smith2020", "Jones2016"]),
        ("a:(", ["Smith2020", "Jones2016", "Brown2010"]),
        ("NOT", ["Smith2020", "Jones2016", "Brown2010"]),
        ('t:"ice sheet', ["Jones2016"]),
        # A leading or doubled AND has always been ignored.
        ("AND a:smith", ["Smith2020"]),
        ("a:smith AND AND y:2020", ["Smith2020"]),
    ],
)
def test_incomplete_queries_still_filter(query: str, expected: list[str]) -> None:
    assert _keys(query) == expected


@pytest.mark.parametrize(
    ("query", "message"),
    [
        ("OR a:smith", "OR needs a term on both sides"),
        ("a:smith OR OR a:jones", "OR needs a term on both sides"),
        ("(a:smith OR)", "OR needs a term on both sides"),
        ("a:smith)", "')' without a matching '('"),
        ("()", "empty parentheses"),
        ("a:() k:ice", "empty parentheses"),
        ("NOT OR a:smith", "NOT needs a term after it"),
        ("(NOT)", "NOT needs a term after it"),
    ],
)
def test_invalid_queries_raise(query: str, message: str) -> None:
    with pytest.raises(QueryError, match=re.escape(message)):
        compile_query(query)


def test_empty_query_matches_everything() -> None:
    assert _keys("") == ["Smith2020", "Jones2016", "Brown2010"]


# ---------------------------------------------------------------------------
# Rating
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "matching_ratings"),
    [
        ("rt:3", [3]),
        ("rating:3", [3]),
        ("rank:3", [3]),
        ("rt:0", [0]),
        ("rt:>=3", [3, 4, 5]),
        ("rt:>3", [4, 5]),
        ("rt:<=2", [0, 1, 2]),
        ("rt:<2", [0, 1]),
        ("rt:2-4", [2, 3, 4]),
        ("rt:4-", [4, 5]),
        ("rt:-1", [0, 1]),
        ("rt:>=1", [1, 2, 3, 4, 5]),  # rated at all
        ("rt:>=4 OR rt:0", [0, 4, 5]),
        ("NOT rt:0", [1, 2, 3, 4, 5]),
        # Not a number or range: matches nothing rather than everything.
        ("rt:high", []),
        ("rt:>x", []),
        ("rt:a-b", []),
        ("rt:-", []),
    ],
)
def test_rating_prefix(query: str, matching_ratings: list[int]) -> None:
    matcher = compile_query(query)
    entries = [_entry(key=f"R{n}", rating=n) for n in range(6)]
    assert [e.rating for e in entries if matcher(e)] == matching_ratings


def test_rating_combines_with_other_fields() -> None:
    assert matches_query(_entry(rating=4, read_state="to-read"), "rt:>=4 r:to-read")
    assert not matches_query(_entry(rating=4, read_state="read"), "rt:>=4 r:to-read")


# ---------------------------------------------------------------------------
# Whole words, * truncation and phrases (#88, step 2)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "title", "matches"),
    [
        # Whole words: no hits inside other words.
        ("t:ice", "Ice cores", True),
        ("t:ice", "The price of ice-sheet loss", True),
        ("t:ice", "Price of tea", False),
        ("t:ice", "Icebergs", False),
        ("t:glacier", "Glaciers", False),
        # * truncation, anywhere in the word.
        ("t:ice*", "Icebergs", True),
        ("t:ice*", "Ice cores", True),
        ("t:ice*", "Price of tea", False),
        ("t:glacier*", "Glaciers", True),
        ("t:*berg", "Icebergs and the berg", True),
        ("t:*bergs", "Icebergs", True),
        ("t:gla*er", "Glacier", True),
        ("t:*", "Anything", True),
        # Phrases: words in this order, any punctuation between them.
        ('t:"sea ice"', "Arctic sea ice", True),
        ('t:"sea ice"', "Arctic sea-ice extent", True),
        ('t:"sea ice"', "Ice on the sea", False),
        ('t:"sea ic*"', "Sea icebergs", True),
        ("t:ice-sheet", "Ice sheet dynamics", True),
        ("t:ice-sheet", "Ice-sheet dynamics", True),
        # Punctuation at the edges must be there as typed.
        ("t:c++", "Fast C++ code", True),
        ("t:c++", "Fast C code", False),
        # No word characters: plain substring.
        ("t:#", "Issue #5", True),
        # Matching is on the decoded title.
        ("t:façades", r"LiDAR of Fa\c{c}ades", True),
    ],
)
def test_whole_word_matching(query: str, title: str, matches: bool) -> None:
    assert matches_query(_entry(title=title), query) is matches


def test_whole_words_apply_to_free_terms_and_every_text_field() -> None:
    e = _entry(
        key="Price2020",
        title="Glacier melt",
        author="Price, Ann",
        keywords="sea ice",
        journal="Nature Geoscience",
    )
    assert matches_query(e, "melt")
    assert not matches_query(e, "mel")
    assert matches_query(e, "a:price") and not matches_query(e, "a:pri")
    assert matches_query(e, "k:ice") and not matches_query(e, "k:ic")
    assert matches_query(e, "j:nature") and not matches_query(e, "j:geo")
    assert matches_query(e, "j:geo*")


def test_author_matches_decoded_latex() -> None:
    e = _entry(author=r"Sch{\"o}ner, Wolfgang and O'Brien, Pat")
    assert matches_query(e, "a:schöner")
    assert matches_query(e, "a:o'brien")
    assert matches_query(e, "a:o’brien")  # typographic apostrophe


def test_cite_keys_and_urls_keep_matching_any_part() -> None:
    e = _entry(key="Goelles2025a", url="https://doi.org/10.5194/tc-2024")
    assert matches_query(e, "c:2025")
    assert matches_query(e, "c:oell")
    assert matches_query(e, "u:5194/tc")


def test_star_is_ignored_in_cite_keys_and_urls() -> None:
    e = _entry(key="Smith2020a", url="https://arxiv.org/abs/1")
    assert matches_query(e, "c:smith*")
    assert matches_query(e, "c:*2020*")
    assert matches_query(e, "u:arxiv*")
    assert not matches_query(e, "c:jones*")


@pytest.mark.parametrize(
    ("query", "matches"),
    [
        # Letters and digits are separate words of a cite key.
        ("smith", True),
        ("2020", True),
        ("smith2020", True),
        ("smith2020a", True),
        ("smi*", True),
        ("*ith", True),
        # No hits inside a word of the key.
        ("ith", False),
        ("202", False),
        ("smith202", False),
    ],
)
def test_plain_word_matches_whole_words_of_the_cite_key(
    query: str, matches: bool
) -> None:
    e = _entry(key="Smith2020a", title="", author="", keywords="")
    assert matches_query(e, query) is matches


def test_plain_word_does_not_match_inside_a_cite_key() -> None:
    e = _entry(key="Price2020", title="Glaciers")
    assert not matches_query(e, "ice")


@pytest.mark.parametrize(
    ("query", "title", "matches"),
    [
        # Several stars, and stars with common letters between them, used to
        # backtrack exponentially and freeze the search box.
        ("t:**********x", "a" * 200, False),
        ("t:*a*a*a*a*a*a*a*a*q", "a" * 200, False),
        ("t:*a*a*a*a*a*a*a*a*q", "a" * 200 + "q", True),
        ('t:"*a*a*a*a*q *a*a*a*a*q"', " ".join(["a" * 60] * 4), False),
        # Same results as one \w* per star.
        ("t:**ice**", "Icebergs", True),
        ("t:g*a*r", "Glacier", True),
        ("t:g*a*r", "Glaciers", False),
        ("t:g*c*s", "Glaciers", True),
        ("t:a*a", "Aa", True),
        ("t:a*a*a", "Aa", False),
    ],
)
def test_wildcards_are_fast_and_exact(query: str, title: str, matches: bool) -> None:
    assert matches_query(_entry(title=title), query) is matches


def test_plain_wildcard_matches_cite_key() -> None:
    assert matches_query(_entry(key="Iceberg2020", title="Melt"), "ice*")


# ---------------------------------------------------------------------------
# ab: / abstract: (#92 — agents answering "what is related to X")
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("prefix", ["ab", "abs", "abstract", "AB"])
def test_abstract_prefix(prefix: str) -> None:
    e = _entry(title="Surface processes", abstract="Mineral {D}ust darkens bare ice.")
    assert matches_query(e, f"{prefix}:dust")
    assert matches_query(e, f'{prefix}:"dust darkens"')
    assert matches_query(e, f"{prefix}:dark*")
    assert not matches_query(e, f"{prefix}:surface")


def test_plain_words_still_skip_the_abstract() -> None:
    e = _entry(title="Surface processes", abstract="Mineral dust darkens bare ice.")
    assert not matches_query(e, "dust")


def test_abstract_group() -> None:
    e = _entry(abstract="Black carbon on snow.")
    assert matches_query(e, 'ab:(dust OR "black carbon")')


@pytest.mark.parametrize(
    ("query", "unknown"),
    [
        ("abstrct:dust", ["abstrct"]),
        ("foo:(a OR b) k:ice bar:x foo:y", ["foo", "bar"]),
        ("ab:dust t:ice y:2015- AB:x", []),
        ("u:https://example.org/x", []),
        ('"note: quoted" k:"a: b"', []),
        ("10.1000:xyz dust", []),
        ("dust", []),
    ],
)
def test_unknown_prefixes(query: str, unknown: list[str]) -> None:
    from bibtui.bib.search import unknown_prefixes

    assert unknown_prefixes(query) == unknown


@pytest.mark.parametrize(
    ("query", "with_abstract", "without_abstract"),
    [
        ("ab:*", True, False),
        ("ab:**", True, False),
        ("NOT ab:*", False, True),
        ("k:* NOT ab:*", False, True),
    ],
)
def test_star_alone_means_the_field_is_not_empty(
    query: str, with_abstract: bool, without_abstract: bool
) -> None:
    has = _entry(abstract="Dust darkens ice.", keywords="dust")
    lacks = _entry(abstract="  ", keywords="dust")  # blank counts as empty
    assert matches_query(has, query) is with_abstract
    assert matches_query(lacks, query) is without_abstract


def test_star_alone_in_journal_and_plain() -> None:
    e = _entry(title="Firn", journal="")
    assert not matches_query(e, "j:*")
    assert matches_query(e, "NOT j:*")
    assert matches_query(e, "*")  # a plain star: any of the searched fields


# ---------------------------------------------------------------------------
# Search box: the word being typed matches word starts
# ---------------------------------------------------------------------------


def _typed(entry: BibEntry, query: str) -> bool:
    return compile_query(query, typing=True)(entry)


@pytest.mark.parametrize(
    "query",
    [
        "a:Dil",
        "Dil",
        "author:dil",
        "a:(smith OR dil",
        "glacier dil",
        't:"surface ho',  # an unclosed phrase is still being typed
        "t:surf",
        "ho",
        "k:snow-alb",
        'j:"the cry',
    ],
)
def test_typing_last_word_matches_word_start(query: str) -> None:
    e = _entry(
        author="Dillon, Jane",
        title="Mapping surface hoar on a glacier",
        keywords="snow-albedo",
        journal="The Cryosphere",
        key="Dillon2024",
    )
    assert _typed(e, query)


@pytest.mark.parametrize(
    "query",
    [
        "a:Dil ",  # a space completes the word
        "a:(Dil)",  # so does a closing parenthesis
        'a:"Dil"',  # and a closing quote
        "a:Dil t:mapping",  # only the last word is a prefix
        "a:lon",  # a word start, not any part of a word
    ],
)
def test_typing_completed_words_match_whole_words(query: str) -> None:
    e = _entry(author="Dillon, Jane", title="Mapping surface hoar", key="X2024")
    assert not _typed(e, query)


def test_typing_only_affects_the_search_box() -> None:
    e = _entry(author="Dillon, Jane", key="X2024")
    assert not matches_query(e, "a:Dil")  # saved filters and the CLI
    assert not compile_query("a:Dil")(e)
    assert _typed(e, "a:Dil")


@pytest.mark.parametrize(
    ("query", "matches"),
    [
        ("y:201", True),  # years keep their own matching: a "*" would break it
        ("y:2015-", True),
        ("y:(201", True),  # also inside a group, where the field comes later
        ("rt:4", True),
        ("r:rea", False),  # read states are exact
        ("c:Dil", True),  # cite keys already match any part
    ],
)
def test_typing_leaves_non_text_fields_alone(query: str, matches: bool) -> None:
    e = _entry(author="Dillon", year="2015", key="Dillon2015", rating=4)
    assert _typed(e, query) is matches


def test_typing_negated_last_word_excludes_word_starts() -> None:
    e = _entry(title="Iceberg calving", key="X2024")
    assert not _typed(e, "NOT ice")
    assert _typed(e, "NOT ice ")
