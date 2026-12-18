"""The scriptable subcommands (#92)."""

import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from bibtui.bib import parser
from bibtui.bib.models import BibEntry
from bibtui.main import main
from bibtui.pdf.import_scan import ImportRow, ImportStatus

LIBRARY = """\
@string{jgr = "J. Geophys. Res."}

@article{Smith2020,
  title = {Firn densification on {Greenland}},
  author = {Smith, Anna and Jones, Bob},
  year = {2020},
  journal = jgr,
  doi = {10.1000/firn},
  keywords = {firn, Greenland},
  pages = {1--10},
}

@book{Jones2015,
  title = {Glaciers},
  author = {Jones, Bob},
  year = {2015},
  keywords = {glaciers, Greenland},
  abstract = {A long abstract.},
}

@misc{Lee2010,
  title = {Sea ice notes},
  author = {Lee, Chen},
  year = {2010},
}
"""


@pytest.fixture
def bib(tmp_path):
    path = tmp_path / "refs.bib"
    path.write_text(LIBRARY, encoding="utf-8")
    return str(path)


def run(*args: str):
    return CliRunner().invoke(main, list(args))


def test_list_table(bib) -> None:
    result = run("list", bib)
    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert [line.split("\t")[0] for line in lines] == [
        "Smith2020",
        "Jones2015",
        "Lee2010",
    ]
    assert lines[0].split("\t")[1:3] == ["2020", "Smith"]


def test_list_json_summary_fields(bib) -> None:
    data = json.loads(run("list", bib, "--json").output)
    assert data[0] == {
        "key": "Smith2020",
        "type": "article",
        "title_plain": "Firn densification on Greenland",
        "author": "Smith, Anna and Jones, Bob",
        "year": "2020",
        "journal": "J. Geophys. Res.",
        "doi": "10.1000/firn",
        "keywords": ["firn", "Greenland"],
    }


def test_list_json_selected_fields(bib) -> None:
    data = json.loads(run("list", bib, "--json", "--fields", "key,abstract").output)
    assert data[1] == {"key": "Jones2015", "abstract": "A long abstract."}


def test_unknown_field_is_usage_error(bib) -> None:
    result = run("list", bib, "--json", "--fields", "key,nope")
    assert result.exit_code == 2
    assert "nope" in result.output


@pytest.mark.parametrize(
    ("query", "keys"),
    [
        ("greenland", ["Smith2020", "Jones2015"]),
        ("k:firn", ["Smith2020"]),
        ("a:jones y:-2016", ["Jones2015"]),
        ("NOT k:greenland", ["Lee2010"]),
        ("zebra", []),
    ],
)
def test_search(bib, query: str, keys: list[str]) -> None:
    result = run("search", bib, query, "--json")
    assert result.exit_code == 0, result.output
    assert [e["key"] for e in json.loads(result.output)] == keys


def test_search_limit(bib) -> None:
    data = json.loads(run("search", bib, "greenland", "--json", "--limit", "1").output)
    assert [e["key"] for e in data] == ["Smith2020"]


def test_invalid_query_exits_2(bib) -> None:
    result = run("search", bib, "OR OR")
    assert result.exit_code == 2
    assert "invalid query" in result.stderr


def test_show_json_has_all_fields(bib) -> None:
    [entry] = json.loads(run("show", bib, "Smith2020", "--json").output)
    assert entry["title"] == "Firn densification on {Greenland}"
    assert entry["title_plain"] == "Firn densification on Greenland"
    assert entry["other"]["pages"] == "1--10"


def test_show_text(bib) -> None:
    result = run("show", bib, "Jones2015")
    assert result.exit_code == 0
    assert "abstract: A long abstract." in result.output
    assert "keywords: glaciers, Greenland" in result.output


def test_show_bibtex_round_trips(bib) -> None:
    from bibtui.bib.parser import bibtex_str_to_entry

    result = run("show", bib, "Jones2015", "--bibtex")
    assert result.exit_code == 0
    assert bibtex_str_to_entry(result.output).title == "Glaciers"


def test_show_missing_key_exits_3_but_prints_found(bib) -> None:
    result = run("show", bib, "Lee2010", "Nope2000", "--json")
    assert result.exit_code == 3
    assert [e["key"] for e in json.loads(result.stdout)] == ["Lee2010"]
    assert "Nope2000" in result.stderr


def test_keywords_counts(bib) -> None:
    data = json.loads(run("keywords", bib, "--json").output)
    assert data == [
        {"keyword": "Greenland", "count": 2},
        {"keyword": "firn", "count": 1},
        {"keyword": "glaciers", "count": 1},
    ]
    assert run("keywords", bib).output.splitlines()[0] == "2\tGreenland"


def test_duplicate_keys_warn_on_stderr(tmp_path) -> None:
    path = tmp_path / "dup.bib"
    path.write_text("@misc{a, title={1}}\n@misc{a, title={2}}\n", encoding="utf-8")
    result = run("list", str(path), "--json")
    assert result.exit_code == 0
    assert len(json.loads(result.stdout)) == 1
    assert "share the cite key" in result.stderr


def test_missing_file_is_usage_error(tmp_path) -> None:
    assert run("list", str(tmp_path / "missing.bib")).exit_code == 2


@pytest.mark.parametrize(
    ("args", "expected"), [([], None), (["refs"], "refs"), (["open", "refs"], "refs")]
)
def test_tui_is_the_default(bib, args: list[str], expected) -> None:
    args = [bib if a == "refs" else a for a in args]
    with patch("bibtui.app.BibTuiApp") as app:
        result = CliRunner().invoke(main, args)
    assert result.exit_code == 0, result.output
    app.assert_called_once_with(bib if expected else None)
    app.return_value.run.assert_called_once()


@pytest.mark.parametrize(
    "args",
    [
        ["search", "BIB", "firn", "--json"],
        ["tag", "BIB", "Lee2010", "--add", "x"],
        ["keywords", "BIB", "--rename", "firn=Firn"],
    ],
)
def test_commands_do_not_import_textual(bib, args: list[str]) -> None:
    """Agents call these often; loading Textual would slow every call."""
    args = [bib if a == "BIB" else a for a in args]
    code = (
        "import sys\n"
        "from click.testing import CliRunner\n"
        "from bibtui.main import main\n"
        f"r = CliRunner().invoke(main, {args!r})\n"
        "assert r.exit_code == 0, r.output\n"
        "print(any(m == 'textual' or m.startswith('textual.') for m in sys.modules))\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "False"


# ---------------------------------------------------------------------------
# Commands that write
# ---------------------------------------------------------------------------


def _keys(bib: str) -> list[str]:
    return [e.key for e in parser.load(bib)]


def _entry(bib: str, key: str) -> BibEntry:
    return next(e for e in parser.load(bib) if e.key == key)


def _fetched(key="New2024", doi="10.1000/new", title="A new paper") -> BibEntry:
    return BibEntry(
        key=key,
        entry_type="article",
        title=title,
        author="New, Nina",
        year="2024",
        doi=doi,
        raw_fields={"date-added": "2026-12-17 10:00:00 +0100"},
    )


def test_tag_add_and_remove(bib) -> None:
    result = run(
        "tag",
        bib,
        "Smith2020",
        "Jones2015",
        "--add",
        "ice,greenland",
        "--remove",
        "glaciers",
    )
    assert result.exit_code == 0, result.output
    assert _entry(bib, "Smith2020").keywords_list == ["firn", "Greenland", "ice"]
    assert _entry(bib, "Jones2015").keywords_list == ["Greenland", "ice"]
    # Lee2010 was not named, so it is untouched.
    assert _entry(bib, "Lee2010").keywords == ""


def test_tag_json(bib) -> None:
    data = json.loads(
        run("tag", bib, "Lee2010", "Smith2020", "--add", "firn", "--json").output
    )
    assert data == {
        "dry_run": False,
        "entries": [
            {"key": "Lee2010", "keywords": ["firn"], "changed": True},
            {"key": "Smith2020", "keywords": ["firn", "Greenland"], "changed": False},
        ],
    }


def test_tag_missing_key_changes_nothing(bib) -> None:
    before = Path(bib).read_text(encoding="utf-8")
    result = run("tag", bib, "Lee2010", "Nope", "--add", "x")
    assert result.exit_code == 3
    assert Path(bib).read_text(encoding="utf-8") == before


def test_tag_dry_run_writes_nothing(bib) -> None:
    before = Path(bib).read_text(encoding="utf-8")
    result = run("tag", bib, "Lee2010", "--add", "x", "--dry-run")
    assert result.exit_code == 0
    assert "Lee2010\tchanged\tx" in result.stdout
    assert Path(bib).read_text(encoding="utf-8") == before


def test_tag_needs_add_or_remove(bib) -> None:
    assert run("tag", bib, "Lee2010").exit_code == 2


def test_tag_keeps_the_rest_of_the_file(bib) -> None:
    run("tag", bib, "Lee2010", "--add", "sea ice")
    text = Path(bib).read_text(encoding="utf-8")
    assert '@string{jgr = "J. Geophys. Res."}' in text
    assert "journal = jgr" in text
    assert "pages = {1--10}" in text


def test_keywords_rename(bib) -> None:
    result = run("keywords", bib, "--rename", "Greenland=greenland ice sheet", "--json")
    assert result.exit_code == 0, result.output
    assert sorted(e["key"] for e in json.loads(result.output)["changed"]) == [
        "Jones2015",
        "Smith2020",
    ]
    assert _entry(bib, "Smith2020").keywords_list == ["firn", "greenland ice sheet"]


def test_keywords_delete_and_dry_run(bib) -> None:
    before = Path(bib).read_text(encoding="utf-8")
    result = run("keywords", bib, "--delete", "GREENLAND", "--dry-run", "--json")
    assert len(json.loads(result.output)["changed"]) == 2
    assert Path(bib).read_text(encoding="utf-8") == before
    run("keywords", bib, "--delete", "greenland")
    assert _entry(bib, "Jones2015").keywords_list == ["glaciers"]


@pytest.mark.parametrize("spec", ["nope", "=x", "a=", "a=b,c"])
def test_keywords_bad_rename(bib, spec: str) -> None:
    assert run("keywords", bib, "--rename", spec).exit_code == 2


def test_add_by_doi(bib) -> None:
    with patch("bibtui.bib.doi.fetch_by_doi", return_value=_fetched()) as fetch:
        result = run(
            "add", bib, "--doi", " 10.1000/new ", "--keywords", "firn", "--json"
        )
    assert result.exit_code == 0, result.output
    fetch.assert_called_once_with("10.1000/new")
    data = json.loads(result.output)
    assert data["status"] == "added"
    assert data["entry"]["key"] == "New2024"
    assert _keys(bib) == ["Smith2020", "Jones2015", "Lee2010", "New2024"]
    assert _entry(bib, "New2024").keywords_list == ["firn"]


def test_add_duplicate_doi_exits_4(bib) -> None:
    before = Path(bib).read_text(encoding="utf-8")
    with patch(
        "bibtui.bib.doi.fetch_by_doi", return_value=_fetched(doi="10.1000/FIRN")
    ):
        result = run("add", bib, "--doi", "10.1000/firn", "--json")
    assert result.exit_code == 4
    assert json.loads(result.stdout)["key"] == "Smith2020"
    assert Path(bib).read_text(encoding="utf-8") == before


def test_add_taken_key_gets_suffix(bib) -> None:
    with patch("bibtui.bib.doi.fetch_by_doi", return_value=_fetched(key="Smith2020")):
        data = json.loads(run("add", bib, "--doi", "10.1000/new", "--json").output)
    assert data["entry"]["key"] == "Smith2020a"
    assert data["renamed_from"] == "Smith2020"


def test_add_custom_key(bib) -> None:
    with patch("bibtui.bib.doi.fetch_by_doi", return_value=_fetched()):
        run("add", bib, "--doi", "10.1000/new", "--key", "Mine")
    assert "Mine" in _keys(bib)


def test_add_dry_run(bib) -> None:
    before = Path(bib).read_text(encoding="utf-8")
    with patch("bibtui.bib.doi.fetch_by_doi", return_value=_fetched()):
        result = run("add", bib, "--doi", "10.1000/new", "--dry-run")
    assert result.exit_code == 0
    assert "Added New2024" in result.stdout
    assert Path(bib).read_text(encoding="utf-8") == before


def test_add_unknown_doi_exits_3(bib) -> None:
    with patch(
        "bibtui.bib.doi.fetch_by_doi", side_effect=LookupError("DOI not found: x")
    ):
        result = run("add", bib, "--doi", "x")
    assert result.exit_code == 3
    assert "DOI not found" in result.stderr


class _Httpx2ConnectError(Exception):
    """Newer habanero raises errors from its own httpx2, not httpx."""


@pytest.mark.parametrize(
    "error_factory",
    [
        lambda: __import__("httpx").ConnectError("offline"),
        lambda: _Httpx2ConnectError("offline"),
    ],
)
def test_add_network_error_exits_5(bib, error_factory) -> None:
    with patch("bibtui.bib.doi.fetch_by_doi", side_effect=error_factory()):
        result = run("add", bib, "--doi", "10.1000/new")
    assert result.exit_code == 5
    assert "could not fetch metadata" in result.stderr


def test_add_needs_exactly_one_source(bib) -> None:
    assert run("add", bib).exit_code == 2
    assert run("add", bib, "--doi", "a", "--isbn", "b").exit_code == 2


def test_add_bibtex_from_stdin(bib) -> None:
    text = "@book{Brown1999, title={Ice}, author={Brown, B}, year={1999}}"
    result = CliRunner().invoke(main, ["add", bib, "--bibtex", "-"], input=text)
    assert result.exit_code == 0, result.output
    entry = _entry(bib, "Brown1999")
    assert entry.title == "Ice"
    assert entry.raw_fields.get("date-added")


def test_add_with_pdf_moves_and_links_it(bib, tmp_path) -> None:
    pdf = tmp_path / "download.pdf"
    pdf.write_bytes(b"%PDF-1.4 new")
    pdf_dir = tmp_path / "pdfs"
    with patch("bibtui.bib.doi.fetch_by_doi", return_value=_fetched()):
        result = run(
            "add",
            bib,
            "--doi",
            "10.1000/new",
            "--pdf",
            str(pdf),
            "--pdf-dir",
            str(pdf_dir),
        )
    assert result.exit_code == 0, result.output
    assert not pdf.exists()
    [moved] = pdf_dir.iterdir()
    assert moved.name.startswith("New2024")
    assert moved.name in _entry(bib, "New2024").file


def test_add_pdf_without_pdf_dir_is_usage_error(bib, tmp_path) -> None:
    pdf = tmp_path / "download.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    with patch("bibtui.bib.doi.fetch_by_doi", return_value=_fetched()) as fetch:
        result = run("add", bib, "--doi", "10.1000/new", "--pdf", str(pdf))
    assert result.exit_code == 2
    fetch.assert_not_called()
    assert pdf.exists()


def _pdf(tmp_path, name: str) -> str:
    path = tmp_path / name
    path.write_bytes(b"%PDF-1.4 " + name.encode())
    return str(path)


def test_import_pdf(bib, tmp_path) -> None:
    new = _pdf(tmp_path, "new.pdf")
    dup = _pdf(tmp_path, "dup.pdf")
    vague = _pdf(tmp_path, "vague.pdf")
    smith = parser.load(bib)[0]

    def fake_process(path, existing, seen):
        name = Path(path).name
        if name == "new.pdf":
            return ImportRow(path, name, ImportStatus.MATCHED, entry=_fetched())
        if name == "dup.pdf":
            assert existing["10.1000/firn"].key == "Smith2020"
            return ImportRow(
                path, name, ImportStatus.LINK_EXISTING, entry=existing["10.1000/firn"]
            )
        return ImportRow(
            path,
            name,
            ImportStatus.AMBIGUOUS,
            message="Several DOIs.",
            candidates=["10.1/a", "10.1/b"],
        )

    pdf_dir = tmp_path / "pdfs"
    with (
        patch("bibtui.pdf.import_scan.process_pdf", side_effect=fake_process),
        patch("bibtui.cli._LOOKUP_PAUSE_SECONDS", 0),
    ):
        result = run(
            "import-pdf", bib, new, dup, vague, "--pdf-dir", str(pdf_dir), "--json"
        )
    assert smith.key == "Smith2020"
    assert result.exit_code == 1  # the ambiguous PDF wasn't imported
    results = json.loads(result.stdout)["results"]
    assert [(r["status"], r["key"]) for r in results] == [
        ("added", "New2024"),
        ("linked", "Smith2020"),
        ("ambiguous", ""),
    ]
    assert results[2]["candidates"] == ["10.1/a", "10.1/b"]
    assert _keys(bib) == ["Smith2020", "Jones2015", "Lee2010", "New2024"]
    assert _entry(bib, "Smith2020").file
    assert _entry(bib, "New2024").file
    assert not Path(new).exists() and not Path(dup).exists()
    assert Path(vague).exists()


def test_import_pdf_dry_run_moves_nothing(bib, tmp_path) -> None:
    new = _pdf(tmp_path, "new.pdf")
    before = Path(bib).read_text(encoding="utf-8")
    row = ImportRow(new, "new.pdf", ImportStatus.MATCHED, entry=_fetched())
    with patch("bibtui.pdf.import_scan.process_pdf", return_value=row):
        result = run(
            "import-pdf", bib, new, "--dry-run", "--pdf-dir", str(tmp_path / "p")
        )
    assert result.exit_code == 0, result.output
    assert result.stdout.startswith("added\tnew.pdf\tNew2024")
    assert Path(new).exists()
    assert not (tmp_path / "p").exists()
    assert Path(bib).read_text(encoding="utf-8") == before


def test_import_pdf_already_present_is_success(bib, tmp_path) -> None:
    pdf = _pdf(tmp_path, "again.pdf")
    smith = parser.load(bib)[0]
    row = ImportRow(
        pdf,
        "again.pdf",
        ImportStatus.ALREADY_PRESENT,
        entry=smith,
        message="Already in library.",
    )
    with patch("bibtui.pdf.import_scan.process_pdf", return_value=row):
        result = run("import-pdf", bib, pdf, "--pdf-dir", str(tmp_path / "p"))
    assert result.exit_code == 0
    assert "already_present\tagain.pdf\tSmith2020" in result.stdout


def test_import_pdf_without_pdf_dir_is_usage_error(bib, tmp_path) -> None:
    pdf = _pdf(tmp_path, "x.pdf")
    with patch("bibtui.pdf.import_scan.process_pdf") as process:
        result = run("import-pdf", bib, pdf)
    assert result.exit_code == 2
    process.assert_not_called()


# ---------------------------------------------------------------------------
# For agents: counting, unknown prefixes, JSON errors, key hints
# ---------------------------------------------------------------------------


def test_search_abstract_prefix(bib) -> None:
    data = json.loads(run("search", bib, "ab:abstract", "--json").output)
    assert [e["key"] for e in data] == ["Jones2015"]


def test_unknown_prefix_is_an_error(bib) -> None:
    result = run("search", bib, "abstrct:long")
    assert result.exit_code == 2
    assert "unknown field prefix abstrct:" in result.stderr
    assert "ab:" in result.stderr  # lists what exists


def test_quoted_colon_is_not_a_prefix(bib) -> None:
    assert run("search", bib, '"abstrct:long"').exit_code == 0


@pytest.mark.parametrize("command", ["list", "search"])
def test_count(bib, command: str) -> None:
    args = [command, bib] + (["greenland"] if command == "search" else [])
    expected = 2 if command == "search" else 3
    assert run(*args, "--count").output.strip() == str(expected)
    assert json.loads(run(*args, "--count", "--json").output) == {"count": expected}


def test_count_ignores_limit(bib) -> None:
    out = run("search", bib, "greenland", "--count", "--limit", "1").output
    assert out.strip() == "2"


@pytest.mark.parametrize(
    ("args", "code", "message"),
    [
        (["search", "BIB", "OR OR"], 2, "invalid query"),
        (["search", "BIB", "nope:x"], 2, "unknown field prefix"),
        (["list", "BIB", "--fields", "titel"], 2, "titel"),
        (["list", "missing.bib"], 2, "does not exist"),
        (["tag", "BIB", "Nope", "--add", "x"], 3, "no entry with key Nope"),
        (["keywords", "BIB", "--dry-run"], 2, "--dry-run needs"),
    ],
)
def test_errors_are_json_on_stdout_with_json(bib, args, code, message) -> None:
    args = [bib if a == "BIB" else a for a in args]
    result = run(*args, "--json")
    assert result.exit_code == code
    data = json.loads(result.stdout)
    assert data["status"] == "error"
    assert data["exit_code"] == code
    assert message in data["message"]
    assert message in result.stderr


def test_errors_without_json_leave_stdout_empty(bib) -> None:
    result = run("tag", bib, "Nope", "--add", "x")
    assert result.exit_code == 3
    assert result.stdout == ""


def test_add_errors_are_json(bib) -> None:
    with patch(
        "bibtui.bib.doi.fetch_by_doi", side_effect=LookupError("DOI not found: x")
    ):
        result = run("add", bib, "--doi", "x", "--json")
    assert result.exit_code == 3
    assert json.loads(result.stdout) == {
        "status": "error",
        "message": "DOI not found: x",
        "exit_code": 3,
    }


def test_duplicate_json_keeps_status_and_key(bib) -> None:
    with patch(
        "bibtui.bib.doi.fetch_by_doi", return_value=_fetched(doi="10.1000/firn")
    ):
        result = run("add", bib, "--doi", "10.1000/firn", "--json")
    assert result.exit_code == 4
    data = json.loads(result.stdout)
    assert data["status"] == "duplicate"
    assert data["key"] == "Smith2020"
    assert data["exit_code"] == 4


@pytest.mark.parametrize("command", ["tag", "show"])
def test_wrong_case_key_gets_a_hint(bib, command: str) -> None:
    args = [command, bib, "smith2020"] + (["--add", "x"] if command == "tag" else [])
    result = run(*args)
    assert result.exit_code == 3
    assert "did you mean Smith2020?" in result.stderr


def test_import_pdf_silences_pypdf_warnings(bib, tmp_path) -> None:
    """pypdf logs warnings about damaged files that look like bibtui errors.

    Run in a subprocess: under pytest, its logging plugin would swallow them.
    """
    broken = tmp_path / "broken.pdf"
    broken.write_text("this is not a pdf")
    code = (
        "import sys\n"
        "from bibtui.main import main\n"
        f"sys.argv = ['bibtui', 'import-pdf', {bib!r}, {str(broken)!r}, "
        "'--dry-run', '--json']\n"
        "main()\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert out.returncode == 1
    [row] = json.loads(out.stdout)["results"]
    assert row["status"] == "no_identifier"
    assert out.stderr == ""


# ---------------------------------------------------------------------------
# fill: missing fields from the DOI
# ---------------------------------------------------------------------------


@pytest.fixture
def no_pause():
    with patch("bibtui.cli._LOOKUP_PAUSE_SECONDS", 0):
        yield


def _meta(**fields) -> BibEntry:
    entry = BibEntry(key="X", entry_type="article", title="Fetched title", year="2020")
    for name, value in fields.items():
        entry.set_field(name, value)
    return entry


def _fill(*args):
    return run("fill", *args)


def test_fill_abstract(bib, no_pause) -> None:
    with patch(
        "bibtui.bib.doi.fetch_by_doi", return_value=_meta(abstract="Firn densifies.")
    ) as fetch:
        result = _fill(bib, "Smith2020", "--fields", "abstract,title", "--json")
    assert result.exit_code == 0, result.output
    fetch.assert_called_once_with("10.1000/firn")
    data = json.loads(result.stdout)
    assert data["summary"]["filled"] == 1
    assert data["results"][0]["fields"] == {"abstract": "Firn densifies."}  # title kept
    entry = _entry(bib, "Smith2020")
    assert entry.abstract == "Firn densifies."
    assert entry.title == "Firn densification on {Greenland}"


def test_fill_falls_back_to_openalex_for_abstracts(bib, no_pause) -> None:
    with (
        patch("bibtui.bib.doi.fetch_by_doi", return_value=_meta()),
        patch(
            "bibtui.bib.abstracts.fetch_openalex_abstract",
            return_value="From OpenAlex.",
        ) as oa,
    ):
        _fill(bib, "Smith2020", "--fields", "abstract")
    oa.assert_called_once_with("10.1000/firn")
    assert _entry(bib, "Smith2020").abstract == "From OpenAlex."


def test_fill_nothing_found(bib, no_pause) -> None:
    with (
        patch("bibtui.bib.doi.fetch_by_doi", return_value=_meta()),
        patch("bibtui.bib.abstracts.fetch_openalex_abstract", return_value=""),
    ):
        result = _fill(bib, "Smith2020", "--fields", "abstract", "--json")
    assert result.exit_code == 0
    assert json.loads(result.stdout)["results"][0]["status"] == "nothing_found"


def test_fill_lists_no_doi_and_complete_only_for_named_keys(bib, no_pause) -> None:
    with patch("bibtui.bib.doi.fetch_by_doi", return_value=_meta(abstract="A.")):
        named = json.loads(
            _fill(bib, "Jones2015", "Lee2010", "--fields", "pages", "--json").stdout
        )
        everything = json.loads(
            _fill(bib, "--all", "--fields", "abstract", "--json").stdout
        )
    assert [(r["key"], r["status"]) for r in named["results"]] == [
        ("Jones2015", "no_doi"),
        ("Lee2010", "no_doi"),
    ]
    # Without keys only the entries looked up are listed, plus the summary.
    assert [r["key"] for r in everything["results"]] == ["Smith2020"]
    assert everything["summary"]["no_doi"] == 1  # Lee2010; Jones2015 has an abstract
    assert everything["summary"]["complete"] == 1


def test_fill_skips_a_doi_field_that_is_not_a_doi(tmp_path, no_pause) -> None:
    path = tmp_path / "issn.bib"
    path.write_text("@article{A, title={T}, doi={0022-1430}}\n", encoding="utf-8")
    with patch("bibtui.bib.doi.fetch_by_doi") as fetch:
        data = json.loads(
            _fill(str(path), "A", "--fields", "abstract", "--json").stdout
        )
    fetch.assert_not_called()
    assert data["results"][0]["status"] == "no_doi"


def test_fill_query_restricts(bib, no_pause) -> None:
    with patch(
        "bibtui.bib.doi.fetch_by_doi", return_value=_meta(pages="1--2")
    ) as fetch:
        data = json.loads(
            _fill(bib, "--query", "k:glaciers", "--fields", "pages", "--json").stdout
        )
    fetch.assert_not_called()  # Jones2015 matches but has no DOI
    assert data["summary"]["no_doi"] == 1


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (LookupError("DOI not found: x"), "not_found"),
        (ConnectionError("offline"), "failed"),
    ],
)
def test_fill_errors_exit_1_and_change_nothing(bib, no_pause, error, status) -> None:
    before = Path(bib).read_text(encoding="utf-8")
    with patch("bibtui.bib.doi.fetch_by_doi", side_effect=error):
        result = _fill(bib, "Smith2020", "--fields", "abstract", "--json")
    assert result.exit_code == 1
    assert json.loads(result.stdout)["results"][0]["status"] == status
    assert Path(bib).read_text(encoding="utf-8") == before


def test_fill_dry_run(bib, no_pause) -> None:
    before = Path(bib).read_text(encoding="utf-8")
    with patch("bibtui.bib.doi.fetch_by_doi", return_value=_meta(abstract="A.")):
        result = _fill(bib, "Smith2020", "--fields", "abstract", "--dry-run")
    assert result.exit_code == 0
    assert "filled\tSmith2020\tabstract" in result.stdout
    assert Path(bib).read_text(encoding="utf-8") == before


def test_fill_all_and_escaping(tmp_path, no_pause) -> None:
    path = tmp_path / "bare.bib"
    path.write_text("@article{A, doi={10.1000/a}}\n", encoding="utf-8")
    fetched = _meta(journal="Ice & Snow", volume="3", pages="1--9", abstract="X.")
    with patch("bibtui.bib.doi.fetch_by_doi", return_value=fetched):
        result = _fill(str(path), "--all", "--fields", "all", "--json")
    filled = json.loads(result.stdout)["results"][0]["fields"]
    assert set(filled) == {"abstract", "title", "year", "journal", "volume", "pages"}
    entry = _entry(str(path), "A")
    assert entry.journal == r"Ice \& Snow"
    assert entry.raw_fields["volume"] == "3"


@pytest.mark.parametrize("fields", ["doi", "keywords,abstract", ""])
def test_fill_rejects_other_fields(bib, fields: str) -> None:
    assert _fill(bib, "--all", "--fields", fields).exit_code == 2


def test_fill_unknown_key(bib) -> None:
    result = _fill(bib, "smith2020", "--fields", "abstract")
    assert result.exit_code == 3
    assert "did you mean Smith2020?" in result.stderr


# ---------------------------------------------------------------------------
# set: change fields of one entry
# ---------------------------------------------------------------------------


def test_set_fields(bib) -> None:
    result = run("set", bib, "Lee2010", "year=2011", "journal=Polar Notes", "--json")
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["changed"] == {
        "year": {"old": "2010", "new": "2011"},
        "journal": {"old": "", "new": "Polar Notes"},
    }
    entry = _entry(bib, "Lee2010")
    assert (entry.year, entry.journal) == ("2011", "Polar Notes")


def test_set_normalizes_doi_and_clears_fields(bib) -> None:
    run("set", bib, "Smith2020", "doi=https://doi.org/10.1000/NEW", "pages=")
    entry = _entry(bib, "Smith2020")
    assert entry.doi == "10.1000/NEW"
    assert "pages" not in entry.raw_fields
    assert "pages" not in Path(bib).read_text(encoding="utf-8")


def test_set_state_priority_rating_and_type(bib) -> None:
    result = run(
        "set",
        bib,
        "Lee2010",
        "read_state=read",
        "priority=high",
        "rating=4",
        "type=report",
    )
    assert result.exit_code == 0, result.output
    entry = _entry(bib, "Lee2010")
    assert (entry.read_state, entry.priority, entry.rating) == ("read", 1, 4)
    assert entry.entry_type == "report"


@pytest.mark.parametrize(
    "assignment",
    [
        "key=Other",
        "rating=9",
        "read_state=done",
        "priority=urgent",
        "type=",
        "bad name=x",
        "novalue",
    ],
)
def test_set_rejects(bib, assignment: str) -> None:
    before = Path(bib).read_text(encoding="utf-8")
    assert run("set", bib, "Lee2010", assignment).exit_code == 2
    assert Path(bib).read_text(encoding="utf-8") == before


def test_set_refuses_values_that_break_the_file(bib) -> None:
    before = Path(bib).read_text(encoding="utf-8")
    result = run("set", bib, "Lee2010", "note={oops")
    assert result.exit_code == 2
    assert "would break" in result.stderr
    assert "Parsing of" not in result.stderr  # bibtexparser kept quiet
    assert Path(bib).read_text(encoding="utf-8") == before


def test_set_from_stdin(bib) -> None:
    text = 'A "quoted" abstract — with 50 \\% and ünïcode.\n'
    result = CliRunner().invoke(
        main, ["set", bib, "Lee2010", "--stdin", "abstract"], input=text
    )
    assert result.exit_code == 0, result.output
    assert _entry(bib, "Lee2010").abstract == text.strip()


def test_set_dry_run_and_nothing_changed(bib) -> None:
    before = Path(bib).read_text(encoding="utf-8")
    result = run("set", bib, "Lee2010", "year=1999", "--dry-run")
    assert "year: 2010 → 1999" in result.stdout
    assert Path(bib).read_text(encoding="utf-8") == before
    same = run("set", bib, "Lee2010", "year=2010")
    assert same.exit_code == 0
    assert "nothing changed" in same.stderr


def test_set_unknown_key(bib) -> None:
    result = run("set", bib, "lee2010", "year=1", "--json")
    assert result.exit_code == 3
    assert "did you mean Lee2010?" in json.loads(result.stdout)["message"]


def test_set_keeps_the_rest_of_the_file(bib) -> None:
    run("set", bib, "Lee2010", "year=2011")
    text = Path(bib).read_text(encoding="utf-8")
    assert '@string{jgr = "J. Geophys. Res."}' in text
    assert "journal = jgr" in text
    assert "pages = {1--10}" in text


def test_fill_needs_keys_query_or_all(bib) -> None:
    """An empty key list (a search that found nothing) must not mean the
    whole library."""
    with patch("bibtui.bib.doi.fetch_by_doi") as fetch:
        result = _fill(bib, "--fields", "abstract", "--json")
        both = _fill(bib, "Smith2020", "--all", "--fields", "abstract")
    fetch.assert_not_called()
    assert result.exit_code == 2
    assert "--all" in json.loads(result.stdout)["message"]
    assert both.exit_code == 2


def test_fill_query_finds_entries_without_the_field(bib, no_pause) -> None:
    with patch(
        "bibtui.bib.doi.fetch_by_doi", return_value=_meta(abstract="A.")
    ) as fetch:
        data = json.loads(
            _fill(bib, "--query", "NOT ab:*", "--fields", "abstract", "--json").stdout
        )
    fetch.assert_called_once_with("10.1000/firn")
    assert data["summary"]["filled"] == 1


def test_fill_shows_progress_on_stderr(tmp_path, no_pause) -> None:
    path = tmp_path / "two.bib"
    path.write_text(
        "@article{A, doi={10.1000/a}}\n\n@article{B, doi={10.1000/b}}\n",
        encoding="utf-8",
    )
    with patch("bibtui.bib.doi.fetch_by_doi", return_value=_meta(abstract="A.")):
        result = _fill(str(path), "--all", "--fields", "abstract", "--json")
    assert "[1/2] A" in result.stderr
    assert "[2/2] B" in result.stderr
    json.loads(result.stdout)  # stdout stays pure JSON
