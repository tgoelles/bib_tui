# Command line & AI agents

Besides the TUI, `bibtui` has commands that work on a `.bib` file straight from
the shell. They never prompt, so scripts and AI coding agents (Claude Code,
Codex, Cursor, …) can use them too: ask an agent *"which papers about firn are
in refs.bib?"* and it can run `bibtui search` to find out.

```bash
bibtui refs.bib                     # open the TUI, as always
bibtui list refs.bib                # every entry
bibtui search refs.bib 'k:firn y:2015-'
bibtui show refs.bib Smith2020
bibtui keywords refs.bib            # keywords in use, most used first
```

Run `bibtui COMMAND --help` for every option.

## Commands

| Command | What it prints |
| ------- | -------------- |
| `bibtui list FILE` | Every entry: cite key, year, first author, title. |
| `bibtui search FILE QUERY` | Entries matching `QUERY`, in the [search syntax](search.md) of the TUI. `--limit N` stops after N. |
| `bibtui show FILE KEY...` | All fields of the given entries. `--bibtex` prints the BibTeX source. |
| `bibtui keywords FILE` | Each keyword with the number of entries using it. |
| `bibtui open [FILE]` | Opens the TUI; the same as `bibtui [FILE]`. |

## JSON output

Add `--json` to any command for output a program can read. `list` and `search`
print a summary of each entry by default; choose the fields with `--fields`:

```bash
bibtui search refs.bib 'a:smith' --json --fields key,year,abstract
```

The fields are `key`, `type`, `title` (as stored, with LaTeX), `title_plain`
(LaTeX decoded), `author`, `year`, `journal`, `doi`, `url`, `keywords` (a
list), `abstract`, `rating`, `read_state`, `priority` and `file`. `show --json`
prints all of them, plus `other` with the remaining BibTeX fields (`pages`,
`volume`, …).

## Errors and exit codes

Output goes to stdout; warnings (such as entries sharing a cite key) and
errors go to stderr.

| Exit code | Meaning |
| --------- | ------- |
| 0 | Success. A search that finds nothing is a success too. |
| 2 | Bad usage: a missing file, an unknown option or field, an invalid query. |
| 3 | `show` was given a cite key that isn't in the file. The entries that were found are still printed. |
