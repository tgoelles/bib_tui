# Command line & AI agents

Besides the TUI, `bibtui` has commands that work on a `.bib` file straight from
the shell. They never prompt, so scripts and AI coding agents (Claude Code,
Codex, Cursor, …) can use them too. Ask an agent *"which papers about firn are
in refs.bib?"*, *"add these PDFs to refs.bib"* or *"tag the papers about
albedo with 'albedo'"*, and it can do it with these commands.

```bash
bibtui refs.bib                     # open the TUI, as always
bibtui search refs.bib 'k:firn y:2015-'
bibtui show refs.bib Smith2020
bibtui add refs.bib --doi 10.5194/tc-15-1-2021
bibtui import-pdf refs.bib ~/Downloads/*.pdf
bibtui tag refs.bib Smith2020 --add firn
bibtui fill refs.bib --fields abstract
bibtui set refs.bib Smith2020 year=2021
bibtui skill install                # teach Claude Code to use these commands
```

Run `bibtui COMMAND --help` for every option. Inside the TUI, the
<kbd>?</kbd> help screen lists the most useful commands too.

## Teaching your agent bibtui

Agents work best when told how a tool is meant to be used. bibtui ships a
[skill](https://github.com/tgoelles/bib_tui/blob/main/skills/bibtui/SKILL.md)
that tells an agent the commands, the search syntax and the rules (use
`--json`, `--dry-run` first, reuse existing keywords). It is part of the
bibtui package, so it always describes the commands of the version you have.

For **Claude Code**, install it for all your projects:

```bash
bibtui skill install
```

This writes `~/.claude/skills/bibtui/SKILL.md` (or into `$CLAUDE_CONFIG_DIR`
if you set it). `bibtui skill install --project` puts it into
`.claude/skills/` of the current directory instead, so everyone working on
that project gets it. Claude then uses bibtui by itself whenever you ask about
your bibliography. You can also install it from the TUI: press
<kbd>Ctrl</kbd>+<kbd>P</kbd> and choose
**AI agents: Install the bibtui skill for Claude Code**.

After upgrading bibtui, run `bibtui skill install` again to update the skill.
`bibtui skill status` shows where it is installed and whether it matches the
installed bibtui.

**Other agents** (Codex, Cursor, Gemini CLI, …): add the skill's text to the
agent's instructions file, such as `AGENTS.md`:

```bash
bibtui skill --body >> AGENTS.md
```

`bibtui skill` prints the whole skill, including its header.

## Reading

| Command | What it prints |
| ------- | -------------- |
| `bibtui list FILE` | Every entry: cite key, year, first author, title. |
| `bibtui search FILE QUERY` | Entries matching `QUERY`, in the [search syntax](search.md) of the TUI. `ab:` searches abstracts. `--limit N` stops after N. An unknown prefix such as `abstrct:` is an error rather than a search for that text. |
| `bibtui show FILE KEY...` | All fields of the given entries. `--bibtex` prints the BibTeX source. |
| `bibtui keywords FILE` | Each keyword with the number of entries using it. |
| `bibtui open [FILE]` | Opens the TUI; the same as `bibtui [FILE]`. |
| `bibtui skill` | The [agent skill](#teaching-your-agent-bibtui); `skill install` and `skill status` install and check it. |

`list` and `search` take `--count` to print only the number of entries. Check
it before printing a large result: a library of 1500 entries with abstracts is
far more than an AI agent should read at once.

## Adding entries

```bash
bibtui add refs.bib --doi 10.5194/tc-15-1-2021 --keywords firn,snow
bibtui add refs.bib --arxiv 2101.00001
bibtui add refs.bib --isbn 978-0-12-369461-4
bibtui add refs.bib --bibtex citation.bib       # or '-' for standard input
```

`add` fetches the metadata like [Import by DOI](importing.md) does, including
the abstract when the publisher deposited one. A work that
is already in the library (same DOI, arXiv id or ISBN) is not added twice: the
command prints the existing cite key and exits with status 4. A cite key that
is taken gets a letter (`Smith2020a`); `--key` chooses your own.

`--pdf FILE` links a PDF to the new entry. Like the TUI, bibtui **moves** the PDF
into your PDF directory and names it after the entry.

### PDFs

```bash
bibtui import-pdf refs.bib ~/Downloads/*.pdf
```

`import-pdf` works like [importing PDFs](importing.md) in the TUI: it finds
each PDF's DOI, arXiv id or ISBN, fetches the metadata, and moves the PDF into
your PDF directory, linked to its new entry. A PDF of a work already in the
library is linked to that entry if it has no PDF yet. Each PDF gets one status:

| Status | Meaning |
| ------ | ------- |
| `added` | A new entry was created and the PDF linked to it. |
| `linked` | The PDF was linked to an existing entry that had none. |
| `already_present` | The work is in the library with a PDF already; nothing changed. |
| `ambiguous` | The PDF names several DOIs (listed as `candidates`). |
| `no_identifier` | No DOI, arXiv id or ISBN was found. |
| `lookup_failed` | The identifier was found, but its metadata could not be fetched. |
| `failed` | The PDF could not be moved, or the cite key could not be resolved. |

PDFs that weren't imported stay where they are, and the exit status is 1. For
those, find the DOI (an agent can read the PDF) and run
`bibtui add refs.bib --doi DOI --pdf FILE`.

Both commands use the PDF base directory from the TUI's settings. `--pdf-dir`
overrides it, but entries then point into that directory, so keep it the same
as the setting if you also use the TUI.

## Filling in and correcting entries

```bash
bibtui fill refs.bib Smith2020 Jones2015 --fields abstract
bibtui fill refs.bib --query 'k:albedo' --fields abstract,pages --dry-run
bibtui fill refs.bib --query 'NOT ab:*' --fields abstract   # every entry without one
bibtui fill refs.bib --all --fields all
```

`fill` looks up each entry's DOI and copies the fields it is missing: the
abstract, title, author, year, journal, volume, number, pages, publisher or
URL (`all` means every one of them). A field that already has a value is never
changed. Abstracts come from CrossRef or, when the publisher didn't deposit
one there, from [OpenAlex](https://openalex.org); they are stored as plain
text. Give cite keys, `--query`, or `--all` for every entry; without any of
them `fill` refuses to run, so an empty list of keys never means the whole
library. With `--query` or `--all` it looks up only the entries that lack one
of the fields, shows its progress on stderr, and lists only the entries it
looked up. Each gets a status:

| Status | Meaning |
| ------ | ------- |
| `filled` | Fields were filled in (listed in `fields`). |
| `nothing_found` | The DOI is known, but no source has the missing fields. |
| `complete` | Nothing was missing. |
| `no_doi` | The entry has no DOI, or its doi field doesn't hold one. |
| `not_found` | Nobody knows the DOI. |
| `failed` | The metadata could not be fetched. |

The exit status is 1 if a DOI was unknown or a lookup failed.

```bash
bibtui set refs.bib Smith2020 year=2021 journal="The Cryosphere"
bibtui set refs.bib Smith2020 doi=10.5194/tc-15-1-2021 note=
bibtui set refs.bib Smith2020 read_state=read priority=high rating=4
cat abstract.txt | bibtui set refs.bib Smith2020 --stdin abstract
```

`set` changes fields of one entry. Values are stored as written, as BibTeX;
`field=` with nothing after it removes the field, and `type=` changes the entry
type. `read_state` (`to-read`, `skimmed`, `read`), `priority` (`high`, `medium`,
`low`, `unset`) and `rating` (0–5) are checked and stored the way the TUI does.
A value that would break the file, such as an unbalanced brace, is refused.
The cite key can't be changed with `set`; keywords are changed with `tag`.

## Keywords

```bash
bibtui keywords refs.bib                                 # what's in use
bibtui tag refs.bib Smith2020 Jones2015 --add firn --remove todo
bibtui keywords refs.bib --rename remote-sensing="remote sensing"
bibtui keywords refs.bib --rename greenland=Greenland    # unify the case
bibtui keywords refs.bib --delete todo,tmp
```

These ignore case: `tag --add greenland` doesn't add a second "Greenland", and
`--rename greenland=Greenland` changes every spelling of it. Renaming to a
keyword an entry already has merges the two. Entries whose keywords don't change
are left exactly as they were.

## Trying a change first

Every command that changes the file takes `--dry-run`: it prints what would
happen and writes nothing (and moves no PDFs). If the TUI has the file open, it
reloads the changes by itself; see [Saving and backups](../getting-started.md#saving-and-backups).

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
`volume`, …). The commands that write print `dry_run` and what changed.

With `--json`, an error is also printed on stdout, so a program always gets
JSON: `{"status": "error", "message": "…", "exit_code": 3}`. A work already in
the library has `"status": "duplicate"` and its `key`.

## Errors and exit codes

Output goes to stdout; warnings (such as entries sharing a cite key) and
errors go to stderr.

| Exit code | Meaning |
| --------- | ------- |
| 0 | Success. A search that finds nothing is a success too. |
| 1 | `import-pdf` could not import some of the PDFs; `fill` met an unknown DOI or a failed lookup. |
| 2 | Bad usage: a missing file, an unknown option or field, an invalid query, no PDF directory. |
| 3 | Not found: a cite key that isn't in the file (`show` still prints the others; `tag` changes nothing), or a DOI, arXiv id or ISBN nobody knows. |
| 4 | Already in the library: same DOI, arXiv id or ISBN, or the same cite key and title. |
| 5 | Network error while fetching metadata. |
