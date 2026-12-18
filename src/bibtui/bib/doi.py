import re
from urllib.parse import quote

import httpx
from habanero import Crossref
from habanero.exceptions import RequestError

from bibtui.utils.dates import now_date_added_value
from bibtui.utils.doi import normalize_doi

from .abstracts import clean_abstract
from .citekeys import author_year_base
from .models import BibEntry


def _journal_for_preprint(msg: dict, doi: str, cr: Crossref) -> str:
    """Derive the journal name for a posted-content preprint with no container-title.

    Strategy:
    1. Some servers (bioRxiv, medRxiv, …) populate `institution[0].name`.
    2. Otherwise, find a published journal-article from the same DOI prefix and
       abbreviation, retrieve its container-title, then check whether a Discussions
       variant of that journal exists (Copernicus preprint model).
    """
    institution = msg.get("institution") or []
    if institution:
        name = institution[0].get("name", "")
        if name:
            return name

    parts = doi.split("/", 1)
    if len(parts) != 2:
        return ""
    prefix, local = parts
    m = re.match(r"^([a-z]+)-", local)
    if not m:
        return ""
    abbrev = m.group(1)

    # EGUsphere is a general preprint server with no matching published-article DOIs;
    # it is not registered as a journal in Crossref, so the lookup below would fail.
    if abbrev == "egusphere":
        return "EGUsphere"

    try:
        pub = cr.works(
            filter={"prefix": prefix, "type": "journal-article"},
            query=abbrev,
            limit=5,
            select=["container-title", "DOI"],
        )
        parent_journal = ""
        for item in pub["message"]["items"]:
            if item.get("DOI", "").startswith(f"{prefix}/{abbrev}-") and item.get(
                "container-title"
            ):
                parent_journal = item["container-title"][0]
                break
        if not parent_journal:
            return ""

        # Check if a Discussions variant exists (Copernicus preprint model)
        journals = cr.journals(query=f"{parent_journal} Discussions", limit=5)
        for journal in journals["message"]["items"]:
            title = journal.get("title", "")
            if title.startswith(parent_journal) and "Discussion" in title:
                return title

        return parent_journal
    except Exception:
        return ""


# CSL-JSON item types (from doi.org content negotiation) mapped to the
# Crossref types fetch_by_doi already understands.
_CSL_TO_CROSSREF_TYPE = {
    "article-journal": "journal-article",
    "paper-conference": "proceedings-article",
    "book": "book",
    "chapter": "book-chapter",
    "thesis": "dissertation",
    "report": "report",
    "dataset": "dataset",
}


def _fetch_csl(doi: str) -> dict:
    """Metadata for *doi* from doi.org content negotiation, shaped like a
    Crossref message.

    Crossref only knows DOIs that Crossref registered. Others (DataCite for
    datasets, theses, reports and much grey literature; mEDRA; …) 404 there,
    but doi.org answers for every registration agency with CSL-JSON (#90).
    """
    resp = httpx.get(
        # Percent-encode so a "#", "?" or "%" in the DOI stays in the path.
        f"https://doi.org/{quote(doi, safe='/')}",
        headers={
            "Accept": "application/vnd.citationstyles.csl+json",
            "User-Agent": "bibtui (https://github.com/tgoelles/bib_tui)",
        },
        follow_redirects=True,
        timeout=20,
    )
    resp.raise_for_status()
    # Agencies without content negotiation make doi.org redirect to the HTML
    # landing page with a 200, so the body may not be CSL-JSON at all.
    no_metadata = LookupError(f"No metadata available for DOI: {doi}")
    if "json" not in resp.headers.get("Content-Type", "").lower():
        raise no_metadata
    try:
        csl = resp.json()
    except ValueError:
        raise no_metadata from None
    if not isinstance(csl, dict):
        raise no_metadata

    def as_list(key: str) -> list:
        value = csl.get(key)
        if not value:
            return []
        return value if isinstance(value, list) else [value]

    msg = dict(csl)
    msg["title"] = as_list("title")
    msg["container-title"] = as_list("container-title")
    msg["type"] = _CSL_TO_CROSSREF_TYPE.get(csl.get("type", ""), "other")
    msg["author"] = [
        {
            "family": (a.get("family") or a.get("literal") or "").strip(),
            "given": (a.get("given") or "").strip(),
        }
        for a in as_list("author")
        if isinstance(a, dict)
    ]
    return msg


_RESOLVER_URL_RE = re.compile(r"^https?://(?:dx\.)?doi\.org/", re.IGNORECASE)


def _landing_url(msg: dict) -> str:
    """The record's URL, unless it only points back at the DOI resolver.

    Crossref's ``URL`` is always ``https://doi.org/<doi>``, which adds nothing
    to the DOI. Other agencies give the registered landing page or file (for
    #90 the PDF itself), which the PDF fetcher can download.
    """
    url = str(msg.get("URL") or "").strip()
    return "" if _RESOLVER_URL_RE.match(url) else url


_YEAR_RE = re.compile(r"\b(\d{4})\b")


def _year(msg: dict) -> str:
    """The publication year from the first date field that has one.

    Crossref dates always carry ``date-parts``; CSL from other agencies may
    have ``[[null]]`` there, or only a ``raw``/``literal`` string.
    """
    for key in ("published-print", "published-online", "issued", "posted"):
        date = msg.get(key)
        if not isinstance(date, dict):
            continue
        parts = date.get("date-parts")
        if isinstance(parts, list) and parts and isinstance(parts[0], list):
            if parts[0] and parts[0][0] is not None:
                return str(parts[0][0])
        for text_key in ("raw", "literal"):
            m = _YEAR_RE.search(str(date.get(text_key) or ""))
            if m:
                return m.group(1)
    return ""


def _is_not_found(error: Exception) -> bool:
    """Whether *error* from ``Crossref.works`` means CrossRef has no such DOI.

    habanero raises an ``HTTPStatusError`` on a 404: from ``httpx`` up to
    habanero 2.3, from its own ``httpx2`` package since. Its other paths turn
    a JSON error body into ``RequestError``. Any error carrying a 404
    response is accepted, so a habanero update can't silently disable the
    fallback (#90).
    """
    if isinstance(error, RequestError):
        return error.status_code == 404
    response = getattr(error, "response", None)
    return getattr(response, "status_code", None) == 404


def fetch_by_doi(doi: str) -> BibEntry:
    # Accept pasted resolver URLs (https://doi.org/...) but store the bare DOI —
    # downstream code (PDF fetching, duplicate checks) expects ``10.xxxx/...``.
    doi = normalize_doi(doi, lower=False)
    cr = Crossref()
    try:
        msg = cr.works(ids=doi)["message"]
    except Exception as e:  # noqa: BLE001 — the error class depends on habanero's version
        if not _is_not_found(e):
            raise
        # Not a Crossref DOI: ask doi.org, which knows every agency's DOIs.
        try:
            msg = _fetch_csl(doi)
        except httpx.HTTPStatusError as csl_error:
            if csl_error.response.status_code == 404:
                raise LookupError(f"DOI not found: {doi}") from None
            raise

    def get_str(key: str) -> str:
        val = msg.get(key, "")
        if isinstance(val, list):
            return val[0] if val else ""
        return str(val) if val else ""

    # Authors
    authors = msg.get("author", [])
    author_parts = []
    for a in authors:
        family = a.get("family", "")
        given = a.get("given", "")
        if family and given:
            author_parts.append(f"{family}, {given}")
        elif family:
            author_parts.append(family)
    author_str = " and ".join(author_parts)

    year = _year(msg)

    # Title
    titles = msg.get("title", [])
    title = titles[0] if titles else ""

    # Journal
    container = msg.get("container-title", [])
    journal = container[0] if container else ""
    if not journal and msg.get("type") == "posted-content":
        journal = _journal_for_preprint(msg, doi, cr)

    # Entry type
    crossref_type = msg.get("type", "journal-article")
    type_map = {
        "journal-article": "article",
        "proceedings-article": "inproceedings",
        "book": "book",
        "book-chapter": "incollection",
        "dissertation": "phdthesis",
        "report": "techreport",
        "dataset": "misc",
        "posted-content": "misc",
    }
    entry_type = type_map.get(crossref_type, "misc")

    # Build citation key: AuthorYear (normalized)
    key = author_year_base(author_str, year)

    raw: dict[str, str] = {
        "date-added": now_date_added_value(),
    }
    if msg.get("volume"):
        raw["volume"] = str(msg["volume"])
    if msg.get("issue"):
        raw["number"] = str(msg["issue"])
    page = msg.get("page", "")
    if page:
        raw["pages"] = str(page)
    publisher = msg.get("publisher", "")
    if publisher:
        raw["publisher"] = publisher

    return BibEntry(
        key=key,
        entry_type=entry_type,
        title=title,
        author=author_str,
        year=year,
        journal=journal,
        doi=doi,
        url=_landing_url(msg),
        abstract=clean_abstract(str(msg.get("abstract") or "")),
        raw_fields=raw,
    )
