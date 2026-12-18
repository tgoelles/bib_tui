"""The scriptable subcommands (#92)."""

import json
import subprocess
import sys
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from bibtui.main import main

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


def test_commands_do_not_import_textual(bib) -> None:
    """Agents call these often; loading Textual would slow every call."""
    code = (
        "import sys\n"
        "from click.testing import CliRunner\n"
        "from bibtui.main import main\n"
        f"r = CliRunner().invoke(main, ['search', {bib!r}, 'firn', '--json'])\n"
        "assert r.exit_code == 0, r.output\n"
        "print(any(m == 'textual' or m.startswith('textual.') for m in sys.modules))\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "False"
