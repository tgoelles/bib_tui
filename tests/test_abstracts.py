"""Abstracts from CrossRef (JATS) and OpenAlex (inverted index) (#92)."""

from unittest.mock import patch

import httpx
import pytest

from bibtui.bib.abstracts import (
    clean_abstract,
    fetch_openalex_abstract,
    from_inverted_index,
)


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        (
            "<jats:title>Abstract</jats:title><jats:p>Dust &amp; soot darken ice.</jats:p>",
            r"Dust \& soot darken ice.",
        ),
        ("<jats:p>First.</jats:p><jats:p>Second.</jats:p>", "First. Second."),
        ("Abstract: 50% of melt refreezes.", r"50\% of melt refreezes."),
        ("Already \\% escaped, #1", r"Already \% escaped, \#1"),
        ("Set {A} and {B", "Set (A) and (B"),  # unbalanced braces would break the file
        ("Keeps {LiDAR} braces", "Keeps {LiDAR} braces"),
        ("  78°03′ N,\n\n  1490 m a.s.l. ", "78°03′ N, 1490 m a.s.l."),
        ("Abstracts of talks", "Abstracts of talks"),  # not a label
        ("", ""),
    ],
)
def test_clean_abstract(raw: str, clean: str) -> None:
    assert clean_abstract(raw) == clean


def test_from_inverted_index() -> None:
    index = {"Dust": [0], "darkens": [1], "the": [2, 4], "ice": [3], "sheet.": [5]}
    assert from_inverted_index(index) == "Dust darkens the ice the sheet."
    assert from_inverted_index(None) == ""


def _response(status: int, payload: dict | None = None) -> httpx.Response:
    request = httpx.Request("GET", "https://api.openalex.org/works/doi:x")
    return httpx.Response(status, json=payload or {}, request=request)


def test_fetch_openalex_abstract() -> None:
    payload = {"abstract_inverted_index": {"Ice": [0], "melts": [1], "100%": [2]}}
    with patch(
        "bibtui.bib.abstracts.httpx.get", return_value=_response(200, payload)
    ) as get:
        assert fetch_openalex_abstract("10.1/x") == r"Ice melts 100\%"
    assert get.call_args.args[0] == "https://api.openalex.org/works/doi:10.1/x"


def test_fetch_openalex_unknown_doi_is_empty() -> None:
    with patch("bibtui.bib.abstracts.httpx.get", return_value=_response(404)):
        assert fetch_openalex_abstract("10.1/x") == ""


def test_fetch_openalex_server_error_raises() -> None:
    with (
        patch("bibtui.bib.abstracts.httpx.get", return_value=_response(503)),
        pytest.raises(httpx.HTTPStatusError),
    ):
        fetch_openalex_abstract("10.1/x")
