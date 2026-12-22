"""The search query language, shared by the live search box and saved filters.

A query is a list of terms. A term is a plain word (searched in title, author,
keywords and cite key) or ``prefix:value`` for one field (``a:smith``,
``y:2010-``, ``ab:dust`` for the abstract). Text matches whole words, as in Web of Science: ``ice`` finds
"ice" and "ice-sheet" but not "price" or "iceberg"; ``ice*`` finds words
starting with "ice"; ``"sea ice"`` finds the phrase. A plain word also finds
whole words of the cite key, where letters and digits are separate words
(``smith``, ``2020`` and ``smith2020`` find "Smith2020a"). The ``c:`` and
``u:`` prefixes match any part (``c:oell``). Terms combine with boolean
operators, as in Web of Science's Advanced Search::

    a:(smith OR jones) k:ice              either author, tagged ice
    (t:glacier OR t:"ice sheet") y:2015-  either topic, 2015 or later
    k:ice NOT r:read                      ice papers not yet read
    rt:>=4 OR pr:high                     well rated, or urgent

Grammar — ``NOT`` binds tightest, then ``AND`` (also implied between terms),
then ``OR``::

    or_expr  := and_expr ("OR" and_expr)*
    and_expr := not_expr (["AND"] not_expr)*
    not_expr := "NOT" not_expr | primary
    primary  := "(" or_expr ")" | prefix ":(" or_expr ")" | term

``AND``/``OR``/``NOT`` are operators only as bare words, in any case; quoted
(``"or"``) or prefixed (``t:not``) they are ordinary search terms.

The search box filters on every keystroke, so a half-typed query must still
work: an unclosed ``(`` is closed at the end, and a trailing operator or empty
group (``a:smith OR``, ``NOT``, ``(``) is ignored. Only a query that can't be
completed by typing more — ``OR OR``, a stray ``)``, ``()`` — raises
:class:`QueryError`.

In the search box (``compile_query(..., typing=True)``) the last word is
matched as the start of a word while it is still being typed: ``a:Dil`` finds
"Dillon", ``t:glac`` finds "glacier". A space, a closing quote or ``)`` after
it completes the word, and it matches whole words again. Saved filters and the
command line always match whole words.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

from bibtui.bib.latex import decode_latex
from bibtui.bib.models import BibEntry

Matcher = Callable[[BibEntry], bool]

FIELD_PREFIXES: dict[str, str] = {
    "t": "title",
    "title": "title",
    "a": "author",
    "author": "author",
    "j": "journal",
    "journal": "journal",
    "ab": "abstract",
    "abs": "abstract",
    "abstract": "abstract",
    "k": "keywords",
    "kw": "keywords",
    "keyword": "keywords",
    "keywords": "keywords",
    "y": "year",
    "year": "year",
    "u": "url",
    "url": "url",
    "c": "citekey",
    "citekey": "citekey",
    "key": "citekey",
    "r": "read_state",
    "state": "read_state",
    "read": "read_state",
    "pr": "priority",
    "priority": "priority",
    "urgency": "priority",
    "rt": "rating",
    "rating": "rating",
    "rank": "rating",
}

_OPERATORS = {"AND", "OR", "NOT"}


class QueryError(ValueError):
    """The query is malformed in a way that typing more cannot fix."""


# ---------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Token:
    # "term", "op", "(", ")", or "group" (a field prefix opening a group: a:( )
    kind: str
    value: str = ""
    field: str | None = None
    # The last word of the search box, still being typed: matches word starts.
    partial: bool = False


def _term_token(text: str) -> _Token:
    """A ``prefix:value`` field term, or a plain word.

    An unknown prefix or an empty value (``foo:bar``, ``a:``) is searched as
    plain text, exactly as typed.
    """
    prefix, sep, value = text.partition(":")
    field = FIELD_PREFIXES.get(prefix.lower()) if sep else None
    if field and value:
        return _Token("term", value.lower(), field)
    return _Token("term", text.lower())


def _tokenize(query: str) -> list[_Token]:
    """Split *query* into terms, operators and parentheses.

    Double quotes keep spaces and parentheses inside one value
    (``k:"sea ice"``, ``t:"(in)stability"``); an unclosed quote runs to the end
    of the query, as it does while it is still being typed. Apostrophes are
    ordinary characters, so ``a:o'brien`` works.
    """
    tokens: list[_Token] = []
    i, n = 0, len(query)
    while i < n:
        ch = query[i]
        if ch.isspace():
            i += 1
            continue
        if ch in "()":
            tokens.append(_Token(ch))
            i += 1
            continue

        parts: list[str] = []
        quoted = False
        while i < n and not query[i].isspace() and query[i] not in "()":
            if query[i] == '"':
                end = query.find('"', i + 1)
                if end == -1:
                    end = n
                parts.append(query[i + 1 : end])
                quoted = True
                i = end + 1
            else:
                parts.append(query[i])
                i += 1
        text = "".join(parts)

        if i < n and query[i] == "(" and not quoted and text.endswith(":"):
            field = FIELD_PREFIXES.get(text[:-1].lower())
            if field:
                tokens.append(_Token("group", field=field))
                i += 1
                continue
        if not quoted and text.upper() in _OPERATORS:
            tokens.append(_Token("op", text.upper()))
            continue
        tokens.append(_term_token(text))
    return tokens


# ---------------------------------------------------------------------------
# Matching one term
# ---------------------------------------------------------------------------


def _year_matches(entry_year: str, value: str) -> bool:
    """Match a ``y:`` filter value against an entry's year.

    Supports an exact/substring match (``2010``), a closed range
    (``2010-2020``), an open range (``2010-`` = 2010 or later, ``-2010`` = up
    to 2010), and comparisons (``>2010``, ``>=2010``, ``<2010``, ``<=2010``).
    A non-numeric entry year never satisfies a range or comparison — only
    the plain substring form can match it.
    """
    for op, op_len in ((">=", 2), ("<=", 2), (">", 1), ("<", 1)):
        if value.startswith(op):
            bound_str = value[op_len:]
            if not bound_str.isdigit() or not entry_year.isdigit():
                return False
            bound, year = int(bound_str), int(entry_year)
            if op == ">=":
                return year >= bound
            if op == "<=":
                return year <= bound
            if op == ">":
                return year > bound
            return year < bound

    if "-" in value:
        y_min_str, _, y_max_str = value.partition("-")
        if entry_year.isdigit():
            year = int(entry_year)
            try:
                if y_min_str and y_max_str:
                    return int(y_min_str) <= year <= int(y_max_str)
                if y_min_str:  # "2010-" → 2010 or later
                    return year >= int(y_min_str)
                if y_max_str:  # "-2010" → up to 2010
                    return year <= int(y_max_str)
            except ValueError:
                pass
        return value in entry_year

    return value in entry_year


def _rating_matches(rating: int, value: str) -> bool:
    """Match a ``rating:`` value: ``3`` (exactly), ``>=3``, ``>3``, ``<=2``,
    ``<2``, or a range ``3-5`` / ``4-`` / ``-2``. ``0`` means unrated.

    Unlike a year, a plain number matches exactly: ``rt:3`` must not match 13.
    A value that isn't a number or range matches nothing.
    """
    for op in (">=", "<=", ">", "<"):
        if value.startswith(op):
            bound = value[len(op) :]
            if not bound.isdigit():
                return False
            return {
                ">=": rating >= int(bound),
                "<=": rating <= int(bound),
                ">": rating > int(bound),
                "<": rating < int(bound),
            }[op]
    if "-" in value:
        low, _, high = value.partition("-")
        if (low and not low.isdigit()) or (high and not high.isdigit()):
            return False
        if not (low or high):
            return False
        return (not low or rating >= int(low)) and (not high or rating <= int(high))
    return value.isdigit() and rating == int(value)


# A term splits into words (word characters and "*" wildcards) and the
# punctuation or spaces between them.
_TERM_PARTS = re.compile(r"([^\w*]+)")
_ANY_WORD = re.compile(r"\w")


def _glob_regex(word: str) -> str:
    """The regex for one search word with ``*`` wildcards, without edges.

    Naively each ``*`` becomes ``\\w*``, but several of those in a row (or
    with only common letters between them) backtrack exponentially: ``******x``
    against one long word takes seconds. As in :func:`fnmatch.translate`, the
    text between two stars is instead found at its first occurrence, in an
    atomic group that is never retried. That is always the best place for it,
    so the result is the same, in linear time per start position.
    """
    segments = re.sub(r"\*+", "*", word).split("*")
    regex = re.escape(segments[0])
    for segment in segments[1:-1]:
        regex += rf"(?>\w*?{re.escape(segment)})"
    if len(segments) > 1:
        regex += r"\w*" + re.escape(segments[-1])
    return regex


# Lookarounds for a word edge. In a cite key a switch between letters and
# digits is an edge too, so "smith" and "2020" are words of "smith2020a".
_NOT_AFTER_WORD = r"(?<!\w)"
_NOT_BEFORE_WORD = r"(?!\w)"
_NOT_AFTER_LETTER = r"(?<![^\W\d_])"
_NOT_BEFORE_LETTER = r"(?![^\W\d_])"
_NOT_AFTER_DIGIT = r"(?<!\d)"
_NOT_BEFORE_DIGIT = r"(?!\d)"


def _word_matcher(value: str, *, digit_edges: bool = False) -> Callable[[str], bool]:
    """Return a test for whether a (lower-cased) text contains *value* as
    whole words.

    * Word edges: ``ice`` doesn't match inside "price" or "iceberg".
    * ``*`` stands for any run of word characters: ``ice*``, ``*berg``,
      ``gla*er``.
    * Punctuation or a space between words matches any punctuation or space
      in the text, so ``"sea ice"``, ``ice-sheet`` and ``o'brien`` also find
      "sea-ice", "ice sheet" and "O’Brien" (typographic apostrophe).
    * Punctuation at the start or end must be there as typed (``c++``).
    * With *digit_edges* (for cite keys), a switch between letters and digits
      is also a word edge: ``smith`` and ``2020`` find "smith2020a", ``ice``
      doesn't find "price2020".

    A value with no word characters at all (``#``, ``--``) is matched as a
    plain substring. A value that is only stars (``*``) matches any text with
    a word in it, so ``ab:*`` finds entries that have an abstract and
    ``NOT ab:*`` those that don't.
    """
    if value and not value.strip("*"):
        return lambda text: _ANY_WORD.search(text) is not None
    if not re.search(r"[\w*]", value):
        return lambda text: value in text
    # Words at even indices, separators at odd ones; an empty first or last
    # word means the value starts or ends with punctuation.
    parts = _TERM_PARTS.split(value)
    regex = []
    for i, part in enumerate(parts):
        if i % 2 == 0:
            regex.append(_glob_regex(part))
        elif parts[i - 1] and parts[i + 1]:
            regex.append(r"\W+")
        else:
            regex.append(re.escape(part))
    if re.match(r"\w", value):
        regex.insert(0, _start_edge(value[0], digit_edges))
    if re.search(r"\w$", value):
        regex.append(_end_edge(value[-1], digit_edges))
    search = re.compile("".join(regex)).search
    return lambda text: search(text) is not None


def _start_edge(char: str, digit_edges: bool) -> str:
    """The lookbehind for a word edge before a term starting with *char*."""
    if digit_edges and char.isdigit():
        return _NOT_AFTER_DIGIT
    if digit_edges and char.isalpha():
        return _NOT_AFTER_LETTER
    return _NOT_AFTER_WORD


def _end_edge(char: str, digit_edges: bool) -> str:
    """The lookahead for a word edge after a term ending in *char*."""
    if digit_edges and char.isdigit():
        return _NOT_BEFORE_DIGIT
    if digit_edges and char.isalpha():
        return _NOT_BEFORE_LETTER
    return _NOT_BEFORE_WORD


def _term_matcher(field: str | None, value: str) -> Matcher:
    """A matcher for one (already lower-cased) term in *field* (``None`` for a
    plain word, searched in title, author, keywords and cite key)."""
    if field in (None, "title", "author", "keywords", "journal", "abstract"):
        words = _word_matcher(value)
        if field is None:
            key_words = _word_matcher(value, digit_edges=True)
            return lambda entry: (
                words(entry.title_plain.lower())
                or words(decode_latex(entry.author).lower())
                or words(entry.keywords.lower())
                or key_words(entry.key.lower())
            )
        if field == "title":
            return lambda entry: words(entry.title_plain.lower())
        if field == "author":
            return lambda entry: words(decode_latex(entry.author).lower())
        if field == "keywords":
            return lambda entry: words(entry.keywords.lower())
        if field == "abstract":
            return lambda entry: words(decode_latex(entry.abstract).lower())
        return lambda entry: words(
            decode_latex(entry.journal or entry.raw_fields.get("booktitle", "")).lower()
        )
    if field == "year":
        return lambda entry: _year_matches(entry.year, value)
    if field in ("url", "citekey"):
        # Any part matches already, so a "*" (typed out of habit) adds nothing.
        part = value.replace("*", "")
        if field == "url":
            return lambda entry: part in entry.url.lower()
        return lambda entry: part in entry.key.lower()
    if field == "read_state":
        # Exact match, not substring: "read" and "to-read" are distinct
        # states and a substring match would conflate them.
        return lambda entry: value == entry.read_state.lower()
    if field == "priority":
        return lambda entry: value == entry.priority_label.lower()
    if field == "rating":
        return lambda entry: _rating_matches(entry.rating, value)
    return lambda entry: False


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def _all(matchers: list[Matcher]) -> Matcher:
    if len(matchers) == 1:
        return matchers[0]
    return lambda entry: all(m(entry) for m in matchers)


def _any(matchers: list[Matcher]) -> Matcher:
    if len(matchers) == 1:
        return matchers[0]
    return lambda entry: any(m(entry) for m in matchers)


class _Parser:
    """Recursive-descent parser over the token list.

    Each rule returns a matcher, or ``None`` for an operand that is missing
    only because the query ends there (still being typed).
    """

    def __init__(self, tokens: list[_Token]) -> None:
        self._tokens = tokens
        self._pos = 0

    def _peek(self) -> _Token | None:
        return self._tokens[self._pos] if self._pos < len(self._tokens) else None

    def _at_op(self, op: str) -> bool:
        token = self._peek()
        return token is not None and token.kind == "op" and token.value == op

    def parse(self) -> Matcher | None:
        matcher = self._or_expr(None)
        if self._peek() is not None:  # only a ")" stops the top level early
            raise QueryError("')' without a matching '('")
        return matcher

    def _or_expr(self, field: str | None) -> Matcher | None:
        left = self._and_expr(field)
        alternatives = [left] if left is not None else []
        while self._at_op("OR"):
            self._pos += 1
            if left is None:
                raise QueryError("OR needs a term on both sides")
            right = self._and_expr(field)
            if right is None:
                if self._peek() is None:
                    break  # "a OR" — the second term is still being typed
                raise QueryError("OR needs a term on both sides")
            alternatives.append(right)
            left = right
        return _any(alternatives) if alternatives else None

    def _and_expr(self, field: str | None) -> Matcher | None:
        terms: list[Matcher] = []
        while True:
            if self._at_op("AND"):
                # AND is the default anyway; a leading or doubled one is
                # ignored, as it always has been.
                self._pos += 1
                continue
            token = self._peek()
            if token is None or token.kind == ")" or self._at_op("OR"):
                break
            matcher = self._not_expr(field)
            if matcher is not None:
                terms.append(matcher)
        return _all(terms) if terms else None

    def _not_expr(self, field: str | None) -> Matcher | None:
        if not self._at_op("NOT"):
            return self._primary(field)
        self._pos += 1
        token = self._peek()
        if token is None:
            return None  # trailing NOT
        if token.kind == ")" or self._at_op("AND") or self._at_op("OR"):
            raise QueryError("NOT needs a term after it")
        inner = self._not_expr(field)
        if inner is None:
            return None  # "NOT (" — the group is still being typed
        return lambda entry: not inner(entry)

    def _primary(self, field: str | None) -> Matcher | None:
        token = self._tokens[self._pos]
        self._pos += 1
        if token.kind == "term":
            term_field = token.field or field
            value = token.value
            if token.partial and term_field in _WORD_FIELDS:
                value += "*"  # "dil" while typing finds "dillon"
            return _term_matcher(term_field, value)

        # "(" or "prefix:(" — a prefix applies to the group's plain words;
        # a term with its own prefix inside the group keeps that prefix.
        inner = self._or_expr(token.field if token.kind == "group" else field)
        if self._peek() is None:
            return inner  # unclosed group, closed at the end of the query
        self._pos += 1  # the ")"
        if inner is None:
            raise QueryError("empty parentheses")
        return inner


_QUOTED_RE = re.compile(r'"[^"]*("|$)')
_TERM_PREFIX_RE = re.compile(r"(?:^|[\s(])([A-Za-z]+):")


def unknown_prefixes(query: str) -> list[str]:
    """Prefixes in *query* that aren't field prefixes (``abstrct:x`` → ``abstrct``).

    :func:`compile_query` searches such a term as plain text, which suits the
    search box while typing. A script or agent rather wants to hear that
    ``foo:bar`` doesn't search a field ``foo``. Quoted text is ignored, and so
    is anything after a term's first colon (``u:https://…``).
    """
    unknown: list[str] = []
    for prefix in _TERM_PREFIX_RE.findall(_QUOTED_RE.sub(" ", query)):
        if prefix.lower() not in FIELD_PREFIXES and prefix not in unknown:
            unknown.append(prefix)
    return unknown


# Fields whose terms match whole words, so a half-typed last word can match
# word starts; the others match parts, exact values or numbers.
_WORD_FIELDS = (None, "title", "author", "keywords", "journal", "abstract")


def _mark_last_word_partial(query: str, tokens: list[_Token]) -> list[_Token]:
    """Mark the last term as still being typed.

    Only when the query ends inside that term: not after a space, a ``)`` or a
    closing quote, and not when it ends with ``*`` or punctuation.
    """
    if not tokens or not re.search(r"\w$", query):
        return tokens
    last = tokens[-1]
    if last.kind != "term" or not re.search(r"\w$", last.value):
        return tokens
    return [*tokens[:-1], _Token("term", last.value, last.field, partial=True)]


def compile_query(query: str, *, typing: bool = False) -> Matcher:
    """Turn *query* into a function that tests one entry.

    Parse once and apply the result to every entry. An empty query matches
    everything. Raises :class:`QueryError` for a malformed query.

    With *typing* (the live search box), the last word of the query matches
    the start of a word, as long as it is still being typed (see the module
    docstring). Pass the query as typed, without stripping trailing spaces.
    """
    tokens = _tokenize(query)
    if typing:
        tokens = _mark_last_word_partial(query, tokens)
    matcher = _Parser(tokens).parse()
    return matcher if matcher is not None else (lambda entry: True)


def matches_query(entry: BibEntry, query: str) -> bool:
    """Whether *entry* matches *query*; see :func:`compile_query`."""
    return compile_query(query)(entry)
