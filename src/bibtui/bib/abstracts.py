"""Abstracts from CrossRef and OpenAlex, cleaned for a .bib file (#92).

CrossRef gives abstracts as JATS XML (``<jats:p>…</jats:p>``), when the
publisher deposited one. OpenAlex has many more, stored as an "inverted
index" (word → positions) for licensing reasons. Both become plain text with
LaTeX's bare specials escaped, so they can be written to the .bib file.
"""

import html
import re

import httpx

_TAG_RE = re.compile(r"<[^>]+>")
_LEADING_LABEL_RE = re.compile(r"^\s*(abstract|summary)\s*[:.]?\s+", re.IGNORECASE)
# The same three as validate._BARE_SPECIAL_RE: & % # are never intended bare.
_BARE_SPECIAL_RE = re.compile(r"(?<!\\)([&%#])")

OPENALEX_URL = "https://api.openalex.org/works/doi:{doi}"
USER_AGENT = "bibtui (https://github.com/tgoelles/bib_tui)"


def _braces_balanced(text: str) -> bool:
    depth = 0
    for ch in text:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def clean_abstract(text: str) -> str:
    """Plain text from a JATS/HTML abstract, safe to store in a .bib field.

    Tags are dropped, entities decoded, whitespace collapsed, a leading
    "Abstract" label removed, and ``& % #`` escaped. Unbalanced braces, which
    would break the entry, become parentheses.
    """
    if not text:
        return ""
    # Paragraph and title ends become spaces, so words don't run together.
    text = re.sub(r"</(jats:)?(p|title|sec)>", " ", text, flags=re.IGNORECASE)
    text = html.unescape(_TAG_RE.sub("", text))
    text = " ".join(text.split())
    text = _LEADING_LABEL_RE.sub("", text, count=1)
    text = _BARE_SPECIAL_RE.sub(r"\\\1", text)
    if not _braces_balanced(text):
        text = text.replace("{", "(").replace("}", ")")
    return text


def from_inverted_index(index: dict[str, list[int]] | None) -> str:
    """OpenAlex's ``abstract_inverted_index`` back to running text."""
    if not index:
        return ""
    positions = [(pos, word) for word, places in index.items() for pos in places]
    return " ".join(word for _, word in sorted(positions))


def fetch_openalex_abstract(doi: str, timeout: float = 20) -> str:
    """The abstract OpenAlex has for *doi*, cleaned; ``""`` if it has none.

    Raises ``httpx.HTTPError`` on network failure. An unknown DOI is not an
    error: OpenAlex then simply has no abstract.
    """
    response = httpx.get(
        OPENALEX_URL.format(doi=doi),
        headers={"User-Agent": USER_AGENT},
        timeout=timeout,
        follow_redirects=True,
    )
    if response.status_code == 404:
        return ""
    response.raise_for_status()
    data = response.json()
    return clean_abstract(from_inverted_index(data.get("abstract_inverted_index")))
