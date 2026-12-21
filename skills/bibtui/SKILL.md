---
name: bibtui
description: Search, add to, complete and tag a BibTeX (.bib) library with the bibtui command line. Use when the user asks which papers about a topic are in a .bib file, wants to add references by DOI, arXiv id, ISBN or BibTeX, wants to add or import PDFs into their bibliography, wants missing abstracts or other fields filled in or an entry corrected, or wants to tag, rename, merge or clean up keywords in a .bib file. Prefer this over editing the .bib file by hand.
---

# bibtui

`bibtui` manages a BibTeX library. Its commands read and write the `.bib` file
safely: untouched entries stay byte-for-byte the same, cite keys are made
unique, and works already in the library are not added twice. Don't edit the
`.bib` file by hand when a command does the job.

If `bibtui` isn't installed, run it with `uvx bibtui …` or install it with
`uv tool install bibtui`. `bibtui COMMAND --help` lists every option.
This skill ships with bibtui: if a command described here doesn't exist, the
installed bibtui is older than the skill, so suggest `uv tool upgrade bibtui`.
After an upgrade, `bibtui skill install` updates the skill to match.

## Rules

- Always pass `--json` and read the result from stdout. Errors come as
  `{"status": "error", "message": …, "exit_code": …}`; warnings go to stderr.
- Libraries can hold thousands of entries. Never `list` a whole library with
  long fields: search, check the size with `--count`, and use `--limit`.
- Before a change the user didn't spell out exactly, run it with `--dry-run`
  first and show the user what would happen.
- Before tagging, run `bibtui keywords FILE --json` and reuse existing keywords
  instead of inventing near-duplicates ("glacier" vs. "glaciers").
- `bibtui FILE` with no command opens the interactive TUI. Never run that.
- If the user has the TUI open, it reloads your changes by itself.

## Finding papers

```bash
bibtui search refs.bib '(t:firn OR ab:firn) y:2015-' --count
bibtui search refs.bib '(t:firn OR ab:firn) y:2015-' --json --limit 50
bibtui show refs.bib Smith2020 Jones2015 --json
```

Search syntax: plain words match whole words in title, author, keywords and
cite key. `ice*` matches word starts, and `"sea ice"` matches a phrase.
Prefixes pick one field: `t:` title, `a:` author, `j:` journal, `ab:`
abstract, `k:` keywords, `y:` year (`y:2015-`, `y:2010-2020`), `c:` cite key,
`r:` read state (`r:to-read`, `r:skimmed`, `r:read`; unread is `NOT r:read`),
`ab:*` has an abstract (`NOT ab:*` has none; works for any text field),
`pr:` priority (`pr:high`, `pr:medium`, `pr:low`), `rt:` rating (`rt:>=4`,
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

## Filling in and correcting entries

```bash
bibtui fill refs.bib Smith2020 Jones2015 --fields abstract --dry-run --json
bibtui fill refs.bib --query 'k:albedo NOT ab:*' --fields abstract --json
bibtui set refs.bib Smith2020 year=2021 doi=10.5194/tc-15-1-2021 --json
printf '%s' "$ABSTRACT" | bibtui set refs.bib Smith2020 --stdin abstract --json
```

`fill` fetches fields an entry lacks from its DOI and never overwrites a
value. Fields: abstract, title, author, year, journal, volume, number, pages,
publisher, url, or `all`. Give keys, `--query` or `--all`; it looks up only
entries that lack a field, one DOI after another (about a second each), so
on a big library use a query rather than `--all`. `field:*` alone means the
field isn't empty: `NOT ab:*` finds entries without an abstract. Statuses: `filled`, `nothing_found`, `complete`, `no_doi`,
`not_found` (unknown DOI), `failed` (network); exit 1 for the last two.

- `no_doi` or `not_found`: the doi field may be missing or wrong (an ISSN, a
  typo). Find the real DOI (search the web for the title), fix it with
  `set KEY doi=…`, then `fill` again.
- `nothing_found`: no source has the field. Don't write an abstract yourself;
  only `set` one the user gave you or that you copied from the publisher.

`set` stores values as written (BibTeX; `field=` removes a field, `type=`
changes the entry type). `read_state` (to-read, skimmed, read), `priority`
(high, medium, low, unset) and `rating` (0-5) are checked. It can't change the
cite key; use `tag` for keywords. Use `--stdin FIELD` for long or quote-heavy
text.

## Adding references

```bash
bibtui add refs.bib --doi 10.5194/tc-15-1-2021 --keywords firn,snow --json
bibtui add refs.bib --arxiv 2101.00001 --json
bibtui add refs.bib --isbn 9780123694614 --json
printf '%s' "$BIBTEX" | bibtui add refs.bib --bibtex - --json
bibtui add refs.bib --doi 10.1000/xyz --pdf ~/Downloads/paper.pdf --json
```

- Exit 4 means the work is already in the library: the JSON names the existing
  `key`. That's not a failure; tell the user.
- The printed `entry.key` is the final cite key. It may have a suffix such as
  `Smith2020a`, with `renamed_from` giving the original.
- Prefer a DOI over pasted BibTeX: the metadata is fetched and normalized.

## Adding PDFs

```bash
bibtui import-pdf refs.bib ~/Downloads/a.pdf ~/Downloads/b.pdf --dry-run --json
bibtui import-pdf refs.bib ~/Downloads/a.pdf ~/Downloads/b.pdf --json
```

PDFs are **moved** into the user's PDF directory, which is set in the TUI;
`--pdf-dir` overrides it. Each PDF gets a status:

- `added`, `linked` (attached to an existing entry) or `already_present`:
  done.
- `ambiguous`: the PDF names several DOIs, listed in `candidates`.
- `no_identifier`: no DOI, arXiv id or ISBN was found.
- `lookup_failed`: the metadata couldn't be fetched.
- `failed`: the PDF couldn't be moved or its cite key couldn't be resolved.

For `ambiguous` and `no_identifier`, read the PDF's first page, find the
work's DOI (or search the web for its title), then run
`bibtui add refs.bib --doi DOI --pdf FILE --json`.

For `lookup_failed`, try another identifier for the same work: an arXiv PDF
(a DOI starting `10.48550/arXiv.`, or a file name like `2101.00001v1.pdf`)
with `bibtui add refs.bib --arxiv ID --pdf FILE --json`, otherwise the DOI
printed on the PDF. If the message is a network error, retry later.

Exit status 1 only means that some PDFs need this follow-up.

If no PDF directory is configured, the command exits 2. Ask the user where
PDFs should go and pass `--pdf-dir`.

## Keywords

```bash
bibtui keywords refs.bib --json                       # [{keyword, count}]
bibtui tag refs.bib Smith2020 Jones2015 --add firn --remove todo --json
bibtui keywords refs.bib --rename remote-sensing="remote sensing" --dry-run --json
bibtui keywords refs.bib --rename greenland=Greenland --json   # unify case
bibtui keywords refs.bib --delete todo,tmp --json
```

Matching ignores case. Renaming to a keyword an entry already has merges them.
To tag every paper about a topic, find the keys with `search` first, then pass
them all to one `tag` call.

## Exit codes

| Code | Meaning |
| ---- | ------- |
| 0 | Success. An empty search result is also a success. |
| 1 | `import-pdf`: some PDFs were not imported; `fill`: an unknown DOI or failed lookup (see their status). |
| 2 | Bad usage: wrong option, invalid query, missing file, no PDF directory. |
| 3 | Not found: an unknown cite key (`tag` then changes nothing), or an unknown DOI, arXiv id or ISBN. |
| 4 | Already in the library. |
| 5 | Network error: retry later. |
