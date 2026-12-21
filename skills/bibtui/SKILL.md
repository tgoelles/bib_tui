---
name: bibtui
description: Search, add to, complete and tag a BibTeX (.bib) library with the bibtui command line. Use when the user asks which papers about a topic are in a .bib file, wants to add references by DOI, arXiv id, ISBN or BibTeX, wants to add or import PDFs into their bibliography, wants missing abstracts or other fields filled in or an entry corrected, or wants to tag, rename, merge or clean up keywords in a .bib file. Prefer this over editing the .bib file by hand.
---

# bibtui

`bibtui` manages a BibTeX library. Its commands read and write the `.bib` file
safely: untouched entries stay byte-for-byte the same, cite keys are made
unique, and works already in the library are not added twice. Don't edit the
`.bib` file by hand when a command does the job.

| Task | Command |
| ---- | ------- |
| Find entries | `bibtui search FILE [QUERY]`, `bibtui show FILE KEY...` |
| Add entries (DOI, arXiv id, ISBN, PDF, .bib, BibTeX) | `bibtui import FILE SOURCE...` |
| Change fields, fill in missing ones from the DOI | `bibtui edit FILE KEY... FIELD=VALUE` / `--fill FIELDS` |
| Keywords | `bibtui keywords list / edit / rename / delete` |
| Set bibtui up (PDF folder, email, …) | `bibtui settings [NAME=VALUE...]` |

If `bibtui` isn't installed, run it with `uvx bibtui …` or install it with
`uv tool install bibtui`. `bibtui COMMAND --help` lists every option.
This skill ships with bibtui: if a command described here doesn't exist, the
installed bibtui is older than the skill, so suggest `uv tool upgrade bibtui`.
After an upgrade, `bibtui skill install` (with the same `--project` or
`--dir DIR` it was installed with) updates the skill to match.

## Rules

- Always pass `--json` and read the result from stdout. Errors come as
  `{"status": "error", "message": …, "exit_code": …}`; warnings go to stderr.
- Libraries can hold thousands of entries. Never print a whole library with
  long fields: search, check the size with `--count`, and use `--limit`.
- Before a change the user didn't spell out exactly, run it with `--dry-run`
  first and show the user what would happen.
- Before adding keywords, run `bibtui keywords list FILE --json` and reuse
  existing ones instead of inventing near-duplicates ("glacier" vs.
  "glaciers").
- `bibtui FILE` with no command opens the interactive TUI. Never run that.
- If the user has the TUI open, it reloads your changes by itself.

## Finding papers

```bash
bibtui search refs.bib '(t:firn OR ab:firn) y:2015-' --count
bibtui search refs.bib '(t:firn OR ab:firn) y:2015-' --json --limit 50
bibtui show refs.bib Smith2020 Jones2015 --json
bibtui search refs.bib --count            # size of the library
```

Search syntax: plain words match whole words in title, author, keywords and
cite key. `ice*` matches word starts, and `"sea ice"` matches a phrase.
Prefixes pick one field: `t:` title, `a:` author, `j:` journal, `ab:`
abstract, `k:` keywords, `y:` year (`y:2015-`, `y:2010-2020`), `c:` cite key,
`r:` read state (`r:to-read`, `r:skimmed`, `r:read`; unread is `NOT r:read`),
`ab:*` has an abstract (`NOT ab:*` has none; works for any text field),
`pr:` urgency (`pr:high`, `pr:medium`, `pr:low`), `rt:` rating (`rt:>=4`,
`rt:0` unrated). `AND` (implied), `OR`, `NOT` and parentheses combine terms:
`a:(smith OR jones) NOT r:read`. Any other `word:` prefix is an error (exit 2).

To answer "what is related to X":

1. Search the topic and its synonyms in titles, keywords and abstracts:
   `'(dust OR ab:dust OR "mineral aerosol" OR ab:"mineral aerosol") greenland'`.
2. Check `--count`. If there are too many, narrow it down (a second term, a
   year range) rather than reading everything.
3. Read the candidates: `search … --json --fields key,title_plain,year,abstract
   --limit 50`, or `show KEY… --json` for a few.
4. Judge relevance yourself, group the results by subtopic, and cite them by
   cite key. A keyword or word match alone doesn't make a paper relevant.

Candidates without an abstract are hard to judge. Offer to fill them in (see
below), then search again.

## Adding references and PDFs

```bash
bibtui import refs.bib 10.5194/tc-15-1-2021 --keywords firn,snow --json
bibtui import refs.bib 2101.00001 9780123694614 --json      # arXiv id, ISBN
bibtui import refs.bib ~/Downloads/a.pdf ~/Downloads/b.pdf --dry-run --json
bibtui import refs.bib 10.1000/xyz --pdf ~/Downloads/paper.pdf --json
bibtui import refs.bib colleague.bib --json                 # every entry in it
printf '%s' "$BIBTEX" | bibtui import refs.bib - --json
```

Each source is recognised by its form; `doi:`, `arxiv:` or `isbn:` in front
forces one. Prefer a DOI over pasted BibTeX: the metadata is fetched and
normalized. PDFs are **moved** into the user's PDF directory (`pdf_base_dir`
in `bibtui settings`); `--pdf-dir` overrides it. If none is configured, the
command exits 2: ask the user where PDFs should go (see Setting bibtui up).

Every source gets a result with a `status` and the final cite `key` (it may
have a letter, such as `Smith2020a`, with `renamed_from` giving the original):

- `added`, `linked` (a PDF attached to an entry that had none) or
  `already_present` (the work is in the library; tell the user its key):
  done.
- `ambiguous`: the PDF names several DOIs, listed in `candidates`.
- `no_identifier`: no DOI, arXiv id or ISBN was found in the PDF.
- `not_found`: nobody knows the DOI, arXiv id or ISBN.
- `lookup_failed`: the metadata couldn't be fetched.
- `invalid`: unreadable BibTeX, or no entry in it.
- `failed`: the PDF couldn't be moved or the cite key couldn't be resolved.

For `ambiguous` and `no_identifier`, read the PDF's first page, find the
work's DOI (or search the web for its title), then run
`bibtui import refs.bib DOI --pdf FILE --json`.

For `lookup_failed` on a PDF, try another identifier for the same work: an
arXiv PDF (a DOI starting `10.48550/arXiv.`, or a file name like
`2101.00001v1.pdf`) with `bibtui import refs.bib arxiv:ID --pdf FILE --json`,
otherwise the DOI printed on the PDF. If the message is a network error, retry
later.

Exit status 1 only means that some sources need this follow-up.

## Filling in and correcting entries

```bash
bibtui edit refs.bib Smith2020 Jones2015 --fill abstract --dry-run --json
bibtui edit refs.bib --query 'k:albedo NOT ab:*' --fill abstract --json
bibtui edit refs.bib Smith2020 year=2021 doi=10.5194/tc-15-1-2021 --json
bibtui edit refs.bib --query 'k:albedo' read_state=read --dry-run --json
printf '%s' "$ABSTRACT" | bibtui edit refs.bib Smith2020 --stdin abstract --json
```

Choose entries with cite keys, `--query` or `--all`. Then:

- `FIELD=VALUE` stores the value as written (BibTeX; `field=` removes a field,
  `type=` changes the entry type). `read_state` (to-read, skimmed, read),
  `urgency` (high, medium, low, unset) and `rating` (0-5) are checked. The
  cite key can't be changed; keywords are changed with `keywords edit`. Use
  `--stdin FIELD` (one entry) for long or quote-heavy text. Setting a value
  with `--query` or `--all` changes many entries: dry-run first.
- `--fill FIELDS` fetches fields an entry lacks from its DOI and never
  overwrites a value. Fields: abstract, title, author, year, journal, volume,
  number, pages, publisher, url, or `all`. Only entries that lack a field are
  looked up, one DOI after another (about a second each), so on a big library
  use a query rather than `--all`. Values you set in the same call come first,
  so a corrected DOI is used to fill.

The JSON has `changed` (entries whose fields you set, with old and new values)
and, with `--fill`, `fill` with a `summary` and per-entry `results`. Fill
statuses: `filled`, `nothing_found`, `complete`, `no_doi`, `not_found`
(unknown DOI), `failed` (network); exit 1 for the last two.

- `no_doi` or `not_found`: the doi field may be missing or wrong (an ISSN, a
  typo). Find the real DOI (search the web for the title), then
  `edit KEY doi=… --fill FIELDS` sets it and fills in one call.
- `nothing_found`: no source has the field. Don't write an abstract yourself;
  only set one the user gave you or that you copied from the publisher.

## Keywords

```bash
bibtui keywords list refs.bib --json                     # [{keyword, count}]
bibtui keywords edit refs.bib Smith2020 Jones2015 --add firn --remove todo --json
bibtui keywords rename refs.bib remote-sensing "remote sensing" --dry-run --json
bibtui keywords rename refs.bib greenland Greenland --json   # unify case
bibtui keywords delete refs.bib todo tmp --json
```

Matching ignores case. Renaming to a keyword an entry already has merges them.
To tag every paper about a topic, find the keys with `search` first, then pass
them all to one `keywords edit` call.

## Setting bibtui up

```bash
bibtui settings --json
bibtui settings pdf_base_dir=~/papers unpaywall_email=me@example.org --json
```

The settings are those of the TUI's Settings dialog: `pdf_base_dir` (where
PDFs are stored), `pdf_download_dir` (where Add PDF looks for them),
`unpaywall_email` (for open-access lookups), `openalex_api_key` (optional,
free), `auto_fetch_pdf` and `check_for_updates` (true/false), and
`default_citation_style` (a style name; a wrong one lists the installed ones).

They are the user's own, for every library: change one only when the user
asks for it or agrees, and never invent an email address or API key. If an
`import` of PDFs exits 2 for want of a PDF directory, ask the user where PDFs
should go and set `pdf_base_dir`.

## Exit codes

| Code | Meaning |
| ---- | ------- |
| 0 | Success. An empty search result is also a success. |
| 1 | `import`: some sources were not imported; `edit --fill`: an unknown DOI or failed lookup (see their status). |
| 2 | Bad usage: wrong option, invalid query or value, unrecognised source, missing file, no PDF directory. Nothing was changed. |
| 3 | Not found: an unknown cite key. Nothing was changed. |
