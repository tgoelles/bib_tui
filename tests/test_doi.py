"""Unit tests for bib_tui.bib.doi — all network calls mocked."""

import importlib
from contextlib import ExitStack, contextmanager
from unittest.mock import MagicMock, patch

import httpx
from habanero.exceptions import RequestError

import pytest

from bibtui.bib.doi import fetch_by_doi


def _make_msg(**overrides) -> dict:
    """Minimal Crossref message dict for a journal article."""
    base = {
        "type": "journal-article",
        "title": ["Glacial Dynamics in the 21st Century"],
        "author": [
            {"family": "Smith", "given": "John"},
            {"family": "Jones", "given": "Mary"},
        ],
        "published-print": {"date-parts": [[2023, 6, 1]]},
        "container-title": ["Nature"],
        "DOI": "10.1000/test",
    }
    base.update(overrides)
    return base


def _mock_cr(msg: dict):
    cr = MagicMock()
    cr.works.return_value = {"message": msg}
    return cr


# ---------------------------------------------------------------------------
# Basic field extraction
# ---------------------------------------------------------------------------


def test_fetch_title() -> None:
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(_make_msg())):
        e = fetch_by_doi("10.1000/test")
    assert e.title == "Glacial Dynamics in the 21st Century"


def test_fetch_author_string() -> None:
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(_make_msg())):
        e = fetch_by_doi("10.1000/test")
    assert e.author == "Smith, John and Jones, Mary"


def test_fetch_year() -> None:
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(_make_msg())):
        e = fetch_by_doi("10.1000/test")
    assert e.year == "2023"


def test_fetch_journal() -> None:
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(_make_msg())):
        e = fetch_by_doi("10.1000/test")
    assert e.journal == "Nature"


def test_fetch_doi_stored() -> None:
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(_make_msg())):
        e = fetch_by_doi("10.1000/test")
    assert e.doi == "10.1000/test"


def test_fetch_entry_type_article() -> None:
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(_make_msg())):
        e = fetch_by_doi("10.1000/test")
    assert e.entry_type == "article"


def test_citation_key_format() -> None:
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(_make_msg())):
        e = fetch_by_doi("10.1000/test")
    assert e.key == "Smith2023"


def test_citation_key_normalizes_accents_and_braces() -> None:
    msg = _make_msg(author=[{"family": r"G{\"o}lles", "given": "Thomas"}])
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(msg)):
        e = fetch_by_doi("10.1000/test")
    assert e.key == "Goelles2023"


def test_citation_key_normalizes_punctuation() -> None:
    msg = _make_msg(author=[{"family": "O'Neil-Smith", "given": "Jane"}])
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(msg)):
        e = fetch_by_doi("10.1000/test")
    assert e.key == "ONeilSmith2023"


# ---------------------------------------------------------------------------
# Type mapping
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "crossref_type,expected",
    [
        ("journal-article", "article"),
        ("proceedings-article", "inproceedings"),
        ("book", "book"),
        ("book-chapter", "incollection"),
        ("dissertation", "phdthesis"),
        ("report", "techreport"),
        ("dataset", "misc"),
        ("posted-content", "misc"),
        ("unknown-type", "misc"),  # fallback
    ],
)
def test_entry_type_mapping(crossref_type: str, expected: str) -> None:
    msg = _make_msg(type=crossref_type)
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(msg)):
        e = fetch_by_doi("10.1000/test")
    assert e.entry_type == expected


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------


def test_author_family_only() -> None:
    msg = _make_msg(author=[{"family": "Plato"}])
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(msg)):
        e = fetch_by_doi("10.1000/test")
    assert e.author == "Plato"


def test_no_authors_uses_unknown_key() -> None:
    msg = _make_msg(author=[])
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(msg)):
        e = fetch_by_doi("10.1000/test")
    assert e.key.startswith("Unknown")


def test_year_from_published_online() -> None:
    msg = _make_msg()
    del msg["published-print"]
    msg["published-online"] = {"date-parts": [[2022]]}
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(msg)):
        e = fetch_by_doi("10.1000/test")
    assert e.year == "2022"


def test_year_empty_when_no_date() -> None:
    msg = _make_msg()
    del msg["published-print"]
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(msg)):
        e = fetch_by_doi("10.1000/test")
    assert e.year == ""


def test_volume_and_issue_in_raw_fields() -> None:
    msg = _make_msg(volume="12", issue="3")
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(msg)):
        e = fetch_by_doi("10.1000/test")
    assert e.raw_fields.get("volume") == "12"
    assert e.raw_fields.get("number") == "3"


def test_pages_in_raw_fields() -> None:
    msg = _make_msg(page="100-110")
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(msg)):
        e = fetch_by_doi("10.1000/test")
    assert e.raw_fields.get("pages") == "100-110"


def test_publisher_in_raw_fields() -> None:
    msg = _make_msg(publisher="Elsevier")
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(msg)):
        e = fetch_by_doi("10.1000/test")
    assert e.raw_fields.get("publisher") == "Elsevier"


# ---------------------------------------------------------------------------
# Preprint / posted-content (e.g. 10.5194/essd-2025-745)
# ---------------------------------------------------------------------------


def _make_preprint_msg(**overrides) -> dict:
    """Minimal Crossref message dict mimicking a posted-content preprint.

    Matches the real structure of 10.5194/essd-2025-745: no published-print,
    no published-online; year comes from 'issued' (and also 'posted').
    """
    base = {
        "type": "posted-content",
        "subtype": "preprint",
        "title": [
            "Ice thickness and subglacial topography of Swedish reference glaciers"
        ],
        "author": [
            {"family": "Wang", "given": "Zhuo"},
            {"family": "Ross", "given": "Neil"},
        ],
        "issued": {"date-parts": [[2026, 1, 21]]},
        "posted": {"date-parts": [[2026, 1, 21]]},
        "container-title": [],
        "publisher": "Copernicus GmbH",
        "DOI": "10.5194/essd-2025-745",
    }
    base.update(overrides)
    return base


def _mock_cr_copernicus(preprint_msg: dict):
    """Mock that supports the journal-lookup extra calls for Copernicus preprints."""
    cr = MagicMock()

    def works_side_effect(*args, **kwargs):
        if kwargs.get("ids"):
            # Main DOI fetch
            return {"message": preprint_msg}
        # Secondary call: find published journal articles for journal name lookup
        return {
            "message": {
                "items": [
                    {
                        "DOI": "10.5194/essd-10-2275-2018",
                        "container-title": ["Earth System Science Data"],
                    }
                ],
                "total-results": 1,
            }
        }

    cr.works.side_effect = works_side_effect
    cr.journals.return_value = {
        "message": {
            "items": [{"title": "Earth System Science Data Discussions"}],
            "total-results": 1,
        }
    }
    return cr


def test_preprint_entry_type() -> None:
    """posted-content preprints should map to misc."""
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(_make_preprint_msg())):
        e = fetch_by_doi("10.5194/essd-2025-745")
    assert e.entry_type == "misc"


def test_preprint_year_from_issued() -> None:
    """Year should be extracted from 'issued' when published-print/online are absent."""
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(_make_preprint_msg())):
        e = fetch_by_doi("10.5194/essd-2025-745")
    assert e.year == "2026"


def test_preprint_year_from_posted_when_issued_absent() -> None:
    """Year should fall back to 'posted' when issued is also absent."""
    msg = _make_preprint_msg()
    del msg["issued"]
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(msg)):
        e = fetch_by_doi("10.5194/essd-2025-745")
    assert e.year == "2026"


def test_preprint_journal_copernicus() -> None:
    """Journal should be resolved to the Discussions journal for Copernicus preprints."""
    cr_mock = _mock_cr_copernicus(_make_preprint_msg())
    with patch("bibtui.bib.doi.Crossref", return_value=cr_mock):
        e = fetch_by_doi("10.5194/essd-2025-745")
    assert e.journal == "Earth System Science Data Discussions"


def test_preprint_journal_biorxiv() -> None:
    """Journal should come from the institution field for bioRxiv-style preprints."""
    msg = _make_preprint_msg(
        institution=[{"name": "bioRxiv"}], **{"container-title": []}
    )
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(msg)):
        e = fetch_by_doi("10.1101/2021.09.01.458592")
    assert e.journal == "bioRxiv"


def test_preprint_journal_egusphere() -> None:
    """EGUsphere general preprint server should resolve to 'EGUsphere'."""
    msg = _make_preprint_msg(
        **{"DOI": "10.5194/egusphere-2026-485", "container-title": []}
    )
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(msg)):
        e = fetch_by_doi("10.5194/egusphere-2026-485")
    assert e.journal == "EGUsphere"


def test_preprint_journal_empty_when_lookup_fails() -> None:
    """Journal stays empty when the lookup API calls return no usable data."""
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(_make_preprint_msg())):
        e = fetch_by_doi("10.5194/essd-2025-745")
    assert e.journal == ""


def test_preprint_citation_key() -> None:
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(_make_preprint_msg())):
        e = fetch_by_doi("10.5194/essd-2025-745")
    assert e.key == "Wang2026"


def test_preprint_publisher_stored() -> None:
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(_make_preprint_msg())):
        e = fetch_by_doi("10.5194/essd-2025-745")
    assert e.raw_fields.get("publisher") == "Copernicus GmbH"


def test_fetch_by_doi_strips_resolver_url() -> None:
    """Pasting https://doi.org/... must store the bare DOI (issue #73)."""
    cr = _mock_cr(_make_msg(DOI="10.5194/egusphere-2026-3551"))
    with patch("bibtui.bib.doi.Crossref", return_value=cr):
        e = fetch_by_doi("https://doi.org/10.5194/egusphere-2026-3551")
    assert e.doi == "10.5194/egusphere-2026-3551"
    cr.works.assert_called_once_with(ids="10.5194/egusphere-2026-3551")


# ---------------------------------------------------------------------------
# DOIs Crossref doesn't know (DataCite etc.) fall back to doi.org (#90)
# ---------------------------------------------------------------------------

_DATACITE_CSL = {
    "type": "article-journal",
    "author": [
        {"family": "Flores", "given": "Africa"},
        {"family": "Thapa", "given": "Rajesh "},
    ],
    "issued": {"date-parts": [[2019]]},
    "container-title": "NASA",
    "DOI": "10.25966/NR2C-S697",
    "publisher": "NASA",
    "title": "Synthetic Aperture Radar (SAR) Handbook",
    "URL": "https://gis1.servirglobal.net/TrainingMaterials/SAR/SARHB_FullRes.pdf",
}


def _http_error(status: int, url: str = "https://api.crossref.org/works/x"):
    request = httpx.Request("GET", url)
    response = httpx.Response(status, request=request)
    return httpx.HTTPStatusError(str(status), request=request, response=response)


def _crossref_404():
    cr = MagicMock()
    cr.works.side_effect = _http_error(404)
    return cr


def _csl_response(payload: dict, status: int = 200):
    return httpx.Response(
        status, json=payload, request=httpx.Request("GET", "https://doi.org/x")
    )


def test_datacite_doi_falls_back_to_doi_org() -> None:
    with (
        patch("bibtui.bib.doi.Crossref", return_value=_crossref_404()),
        patch(
            "bibtui.bib.doi.httpx.get", return_value=_csl_response(_DATACITE_CSL)
        ) as get,
    ):
        e = fetch_by_doi("https://doi.org/10.25966/nr2c-s697")
    assert get.call_args.args[0] == "https://doi.org/10.25966/nr2c-s697"
    assert "csl+json" in get.call_args.kwargs["headers"]["Accept"]
    assert e.doi == "10.25966/nr2c-s697"
    assert e.title == "Synthetic Aperture Radar (SAR) Handbook"
    assert e.author == "Flores, Africa and Thapa, Rajesh"  # names stripped
    assert e.year == "2019"
    assert e.journal == "NASA"
    assert e.entry_type == "article"
    assert e.key == "Flores2019"
    assert e.raw_fields["publisher"] == "NASA"
    # The registered URL is kept, so the PDF fetcher can download it.
    assert e.url.endswith("SARHB_FullRes.pdf")


@pytest.mark.parametrize(
    ("csl_type", "expected"),
    [
        ("article-journal", "article"),
        ("paper-conference", "inproceedings"),
        ("book", "book"),
        ("chapter", "incollection"),
        ("thesis", "phdthesis"),
        ("report", "techreport"),
        ("dataset", "misc"),
        ("software", "misc"),
    ],
)
def test_csl_entry_types(csl_type: str, expected: str) -> None:
    with (
        patch("bibtui.bib.doi.Crossref", return_value=_crossref_404()),
        patch(
            "bibtui.bib.doi.httpx.get",
            return_value=_csl_response({**_DATACITE_CSL, "type": csl_type}),
        ),
    ):
        assert fetch_by_doi("10.25966/x").entry_type == expected


def test_unknown_doi_raises_lookup_error() -> None:
    with (
        patch("bibtui.bib.doi.Crossref", return_value=_crossref_404()),
        patch("bibtui.bib.doi.httpx.get", return_value=_csl_response({}, status=404)),
        pytest.raises(LookupError, match="DOI not found"),
    ):
        fetch_by_doi("10.99999/nope")


def test_crossref_server_error_is_not_masked() -> None:
    cr = MagicMock()
    cr.works.side_effect = _http_error(503)
    with (
        patch("bibtui.bib.doi.Crossref", return_value=cr),
        patch("bibtui.bib.doi.httpx.get") as get,
        pytest.raises(httpx.HTTPStatusError),
    ):
        fetch_by_doi("10.1000/test")
    get.assert_not_called()


def test_crossref_resolver_url_is_not_stored() -> None:
    msg = _make_msg(URL="https://doi.org/10.1000/test")
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(msg)):
        assert fetch_by_doi("10.1000/test").url == ""


# The tests above stub Crossref itself. These run habanero's real request
# code against faked HTTP responses, so the exception it actually raises
# for an unknown DOI is what the fallback has to catch. Up to habanero 2.3
# it uses httpx, like bibtui.bib.doi; newer versions use their own httpx2,
# whose errors are different classes. Both modules' ``get`` are faked, each
# answering with its own Response class, so the tests are true to whichever
# habanero is installed.


def _fake_http(crossref_status: int, *, json_body: bool, calls: list[str], module):
    def fake_get(url, **kwargs):
        calls.append(url)
        request = module.Request("GET", url)
        if url.startswith("https://doi.org/"):
            return module.Response(200, json=_DATACITE_CSL, request=request)
        if json_body:
            return module.Response(
                crossref_status,
                json={"status": "error", "message": [{"message": "Not found"}]},
                request=request,
            )
        return module.Response(
            crossref_status,
            text="Resource not found.",
            headers={"Content-Type": "text/plain"},
            request=request,
        )

    return fake_get


@contextmanager
def _fake_network(crossref_status: int, *, json_body: bool, calls: list[str]):
    with ExitStack() as stack:
        for name in ("httpx", "httpx2"):
            try:
                module = importlib.import_module(name)
            except ImportError:
                continue
            fake = _fake_http(
                crossref_status, json_body=json_body, calls=calls, module=module
            )
            stack.enter_context(patch(f"{name}.get", side_effect=fake))
        yield


@pytest.mark.parametrize("json_body", [False, True])
def test_real_habanero_404_triggers_doi_org_fallback(json_body: bool) -> None:
    calls: list[str] = []
    with _fake_network(404, json_body=json_body, calls=calls):
        e = fetch_by_doi("10.25966/nr2c-s697")
    assert calls[0].startswith("https://api.crossref.org/works/10.25966/nr2c-s697")
    assert calls[1] == "https://doi.org/10.25966/nr2c-s697"
    assert e.key == "Flores2019"


def test_real_habanero_server_error_is_not_masked() -> None:
    calls: list[str] = []
    with (
        _fake_network(503, json_body=False, calls=calls),
        pytest.raises(Exception) as excinfo,
    ):
        fetch_by_doi("10.1000/test")
    assert excinfo.value.response.status_code == 503
    assert not any(c.startswith("https://doi.org/") for c in calls)


class _OtherHTTPStatusError(Exception):
    """An HTTP error from another library, such as habanero's httpx2."""

    def __init__(self, status: int):
        super().__init__(f"{status}")
        self.response = MagicMock(status_code=status)


@pytest.mark.parametrize(("status", "fallback"), [(404, True), (500, False)])
def test_404_from_any_http_library_triggers_fallback(
    status: int, fallback: bool
) -> None:
    cr = MagicMock()
    cr.works.side_effect = _OtherHTTPStatusError(status)
    with (
        patch("bibtui.bib.doi.Crossref", return_value=cr),
        patch(
            "bibtui.bib.doi.httpx.get", return_value=_csl_response(_DATACITE_CSL)
        ) as doi_org,
    ):
        if fallback:
            assert fetch_by_doi("10.25966/x").key == "Flores2019"
        else:
            with pytest.raises(_OtherHTTPStatusError):
                fetch_by_doi("10.25966/x")
    assert doi_org.called is fallback


@pytest.mark.parametrize(
    ("error", "fallback"),
    [
        (RequestError(404, "Resource not found."), True),
        (RequestError(400, "Bad request"), False),
    ],
)
def test_habanero_request_error_404_triggers_fallback(
    error: RequestError, fallback: bool
) -> None:
    cr = MagicMock()
    cr.works.side_effect = error
    with (
        patch("bibtui.bib.doi.Crossref", return_value=cr),
        patch(
            "bibtui.bib.doi.httpx.get", return_value=_csl_response(_DATACITE_CSL)
        ) as doi_org,
    ):
        if fallback:
            assert fetch_by_doi("10.25966/x").key == "Flores2019"
        else:
            with pytest.raises(RequestError):
                fetch_by_doi("10.25966/x")
    assert doi_org.called is fallback


def _fallback(response: httpx.Response):
    return (
        patch("bibtui.bib.doi.Crossref", return_value=_crossref_404()),
        patch("bibtui.bib.doi.httpx.get", return_value=response),
    )


def test_html_landing_page_raises_clear_lookup_error() -> None:
    """Agencies without CSL make doi.org redirect to an HTML page with a 200."""
    html = httpx.Response(
        200,
        text="<html>landing page</html>",
        headers={"Content-Type": "text/html; charset=utf-8"},
        request=httpx.Request("GET", "https://doi.org/x"),
    )
    cr, get = _fallback(html)
    with cr, get, pytest.raises(LookupError, match="No metadata available"):
        fetch_by_doi("10.11501/x")


@pytest.mark.parametrize("payload", [[1, 2], "text"])
def test_non_object_csl_raises_clear_lookup_error(payload) -> None:
    cr, get = _fallback(_csl_response(payload))
    with cr, get, pytest.raises(LookupError, match="No metadata available"):
        fetch_by_doi("10.11501/x")


def test_csl_with_null_author() -> None:
    cr, get = _fallback(_csl_response({**_DATACITE_CSL, "author": None}))
    with cr, get:
        assert fetch_by_doi("10.25966/x").author == ""


@pytest.mark.parametrize(
    ("doi", "url"),
    [
        ("10.1234/abc#1", "https://doi.org/10.1234/abc%231"),
        ("10.1234/a?b", "https://doi.org/10.1234/a%3Fb"),
        ("10.1234/50%off", "https://doi.org/10.1234/50%25off"),
    ],
)
def test_doi_org_url_is_percent_encoded(doi: str, url: str) -> None:
    cr, get = _fallback(_csl_response(_DATACITE_CSL))
    with cr, get as mock_get:
        fetch_by_doi(doi)
    assert mock_get.call_args.args[0] == url


@pytest.mark.parametrize(
    ("issued", "year"),
    [
        ({"date-parts": [[None]]}, ""),
        ({"date-parts": [[None]], "raw": "2018-05"}, "2018"),
        ({"literal": "Spring 2017"}, "2017"),
        ({"date-parts": [[]]}, ""),
    ],
)
def test_csl_year_edge_cases(issued: dict, year: str) -> None:
    cr, get = _fallback(_csl_response({**_DATACITE_CSL, "issued": issued}))
    with cr, get:
        e = fetch_by_doi("10.25966/x")
    assert e.year == year
    assert "None" not in e.key


def test_crossref_abstract_is_stored_clean() -> None:
    msg = _make_msg(
        abstract="<jats:title>Abstract</jats:title><jats:p>Ice &amp; snow.</jats:p>"
    )
    with patch("bibtui.bib.doi.Crossref", return_value=_mock_cr(msg)):
        assert fetch_by_doi("10.1000/test").abstract == r"Ice \& snow."


def test_csl_abstract_is_stored() -> None:
    with (
        patch("bibtui.bib.doi.Crossref", return_value=_crossref_404()),
        patch(
            "bibtui.bib.doi.httpx.get",
            return_value=_csl_response({**_DATACITE_CSL, "abstract": "A handbook."}),
        ),
    ):
        assert fetch_by_doi("10.25966/x").abstract == "A handbook."
