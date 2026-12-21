# Command line & AI agents

Besides the TUI, `bibtui` has commands that work on a `.bib` file straight from
the shell. They never prompt, so scripts and AI coding agents (Claude Code,
Codex, Cursor, …) can use them too. Ask an agent *"which papers about firn are
in refs.bib?"*, *"add these PDFs to refs.bib"* or *"tag the papers about
albedo with 'albedo'"*, and it can do it with these commands.

The commands follow the TUI: you **find** entries, **add** them and **change**
them.

| Command | In the TUI |
| ------- | ---------- |
| `bibtui search FILE [QUERY]` | The search box (<kbd>s</kbd>) |
| `bibtui show FILE KEY...` | The detail pane; `--raw` is the raw view (<kbd>v</kbd>) |
| `bibtui import FILE SOURCE...` | Add entry (<kbd>n</kbd>) → Import by DOI, Import from PDF, Import .bib file, Paste BibTeX |
| `bibtui edit FILE KEY... FIELD=VALUE` | Edit entry (<kbd>e</kbd>), read state (<kbd>r</kbd>), urgency (<kbd>u</kbd>), rating (<kbd>1</kbd>–<kbd>5</kbd>) |
| `bibtui edit FILE ... --fill FIELDS` | — (fills in missing fields from the DOI) |
| `bibtui keywords list / edit / rename / delete` | Edit keywords (<kbd>k</kbd>) |
| `bibtui settings [NAME=VALUE...]` | Ctrl+P → Settings |
| `bibtui [open] [FILE]` | Opens the TUI |
| `bibtui skill` | Ctrl+P → AI agents: Install the bibtui skill (Claude Code) |

```bash
bibtui refs.bib                     # open the TUI, as always
bibtui search refs.bib 'k:firn y:2015-'
bibtui show refs.bib Smith2020
bibtui import refs.bib 10.5194/tc-15-1-2021 ~/Downloads/*.pdf
bibtui edit refs.bib Smith2020 year=2021 urgency=high
bibtui edit refs.bib --query 'NOT ab:*' --fill abstract
bibtui keywords edit refs.bib Smith2020 --add firn
bibtui settings pdf_base_dir=~/papers
bibtui skill install                # teach your AI agent to use these commands
```

Run `bibtui COMMAND --help` for every option. Inside the TUI, the
<kbd>?</kbd> help screen lists the most useful commands too.

## Teaching your agent bibtui

Agents work best when told how a tool is meant to be used. bibtui ships a
[skill](https://github.com/tgoelles/bib_tui/blob/main/skills/bibtui/SKILL.md)
that tells an agent the commands, the search syntax and the rules (use
`--json`, `--dry-run` first, reuse existing keywords). It is an
[Agent Skill](https://agentskills.io): an open format that Claude Code, Codex,
GitHub Copilot, Cursor and other agents read from their skills folder, loading
it only when you ask about a bibliography. It is part of the bibtui package,
so it always describes the commands of the version you have.

For **Claude Code**, install it for all your projects:

```bash
bibtui skill install
```

This writes `~/.claude/skills/bibtui/SKILL.md` (or into `$CLAUDE_CONFIG_DIR`
if you set it). `bibtui skill install --project` puts it into
`.claude/skills/` of the current directory instead, so everyone working on
that project gets it. You can also install it from the TUI: press
<kbd>Ctrl</kbd>+<kbd>P</kbd> and choose
**AI agents: Install the bibtui skill for Claude Code**.

For **other agents**, give `--dir` the folder your agent reads skills from;
the skill goes into a `bibtui` folder inside it. For GitHub Copilot in a
project, for example:

```bash
bibtui skill install --dir .github/skills
```

Where an agent looks for skills is in its documentation; the
[Agent Skills site](https://agentskills.io) lists the agents that support
them. The community [`skills`](https://skills.sh) tool can also install it
into several agents at once from this repository, but then you get the skill
from GitHub, which may describe a newer bibtui than the one you have.

After upgrading bibtui, install the skill again to update it.
`bibtui skill status` shows whether Claude Code's copies match the installed
bibtui; add `--dir DIR` to check another folder.

For an agent **without skill support**, add the skill's text to its
instructions file, such as `AGENTS.md`:

```bash
bibtui skill --body >> AGENTS.md
```

`bibtui skill` prints the whole skill, including its header.

## Finding entries

| Command | What it prints |
| ------- | -------------- |
| `bibtui search FILE QUERY` | Entries matching `QUERY`, in the [search syntax](search.md) of the TUI: cite key, year, first author, title. `ab:` searches abstracts. `--limit N` stops after N. An unknown prefix such as `abstrct:` is an error rather than a search for that text. |
| `bibtui search FILE` | Every entry. |
| `bibtui show FILE KEY...` | All fields of the given entries. `--raw` prints the BibTeX source. |

`search` takes `--count` to print only the number of entries. Check it before
printing a large result: a library of 1500 entries with abstracts is far more
than an AI agent should read at once.

## Adding entries

```bash
bibtui import refs.bib 10.5194/tc-15-1-2021 --keywords firn,snow
bibtui import refs.bib 2101.00001                     # arXiv id
bibtui import refs.bib 978-0-12-369461-4              # ISBN
bibtui import refs.bib ~/Downloads/*.pdf              # PDFs
bibtui import refs.bib colleague.bib                  # every entry of a .bib file
printf '%s' "$BIBTEX" | bibtui import refs.bib -    # BibTeX from a script or agent
bibtui import refs.bib 10.1000/xyz --pdf ~/Downloads/paper.pdf
```

`import` does what the TUI's **Add entry** (<kbd>n</kbd>) menu does, for any
number of sources at once. It recognises each source by its form: a DOI
(`10.…` or a `doi.org` link), an arXiv id (`2101.00001`, `hep-th/9711200`), an
ISBN, a PDF, a `.bib` file, or `-` for BibTeX on standard input. Put `doi:`,
`arxiv:` or `isbn:` in front to say which it is. A source it doesn't recognise
stops the command before anything is looked up.

- **DOIs, arXiv ids and ISBNs** are looked up like
  [Import by DOI](importing.md), including the abstract when the publisher
  deposited one.
- **PDFs** are imported like [Import from PDF](importing.md): bibtui finds
  each one's DOI, arXiv id or ISBN, fetches the metadata, and **moves** the PDF
  into your PDF directory, named after its entry. A PDF of a work already in
  the library is linked to that entry if it has no PDF yet.
- **`.bib` files and pasted BibTeX** add every entry in them.

A work that is already in the library (same DOI, arXiv id or ISBN, or the same
cite key and title) is not added twice. A cite key that is taken gets a letter
(`Smith2020a`). With one source, `--key` chooses your own cite key, and
`--pdf FILE` links a PDF to the new entry (or to the entry already there, if it
has none). `--keywords` adds keywords to every new entry.

Each source gets one status:

| Status | Meaning |
| ------ | ------- |
| `added` | A new entry was created (and its PDF linked). |
| `linked` | A PDF was linked to an existing entry that had none. |
| `already_present` | The work is in the library; nothing changed. |
| `ambiguous` | The PDF names several DOIs (listed as `candidates`). |
| `no_identifier` | No DOI, arXiv id or ISBN was found in the PDF. |
| `not_found` | Nobody knows the DOI, arXiv id or ISBN. |
| `lookup_failed` | The metadata could not be fetched. |
| `invalid` | The BibTeX could not be read, or has no entry. |
| `failed` | The PDF could not be moved, or the cite key could not be resolved. |

PDFs that weren't imported stay where they are, and the exit status is 1. For
those, find the DOI (an agent can read the PDF) and run
`bibtui import refs.bib DOI --pdf FILE`.

PDFs go to the PDF base directory from the TUI's settings. `--pdf-dir`
overrides it, but entries then point into that directory, so keep it the same
as the setting if you also use the TUI.

## Changing entries

```bash
bibtui edit refs.bib Smith2020 year=2021 journal="The Cryosphere"
bibtui edit refs.bib Smith2020 doi=10.5194/tc-15-1-2021 note=
bibtui edit refs.bib Smith2020 read_state=read urgency=high rating=4
bibtui edit refs.bib --query 'k:albedo' read_state=read --dry-run
cat abstract.txt | bibtui edit refs.bib Smith2020 --stdin abstract
```

`edit` changes fields of the entries you name. Choose them with cite keys,
`--query` (entries matching a search), or `--all`; without any of them `edit`
refuses to run, so an empty list of keys never means the whole library.

`FIELD=VALUE` stores the value as written, as BibTeX; `field=` with nothing
after it removes the field, and `type=` changes the entry type. `read_state`
(`to-read`, `skimmed`, `read`), `urgency` (`high`, `medium`, `low`, `unset`;
`priority` works too) and `rating` (0–5) are checked and stored the way the TUI
does. A value that would break the file, such as an unbalanced brace, is
refused, and nothing is written. The cite key can't be changed with `edit`;
keywords are changed with `keywords edit`. `--stdin FIELD` reads a long value
for one entry from standard input.

### Filling in missing fields

```bash
bibtui edit refs.bib Smith2020 Jones2015 --fill abstract
bibtui edit refs.bib --query 'k:albedo' --fill abstract,pages --dry-run
bibtui edit refs.bib --query 'NOT ab:*' --fill abstract   # every entry without one
bibtui edit refs.bib --all --fill all
bibtui edit refs.bib Smith2020 doi=10.5194/tc-15-1-2021 --fill all
```

`--fill` looks up each entry's DOI and copies the fields it is missing: the
abstract, title, author, year, journal, volume, number, pages, publisher or
URL (`all` means every one of them). A field that already has a value is never
changed. Abstracts come from CrossRef or, when the publisher didn't deposit
one there, from [OpenAlex](https://openalex.org); they are stored as plain
text. Values you set in the same call come first, so the last example corrects
the DOI and then fills in the entry from it.

With `--query` or `--all`, only the entries that lack one of the fields are
looked up and listed, and the progress is shown on stderr. Each gets a status:

| Status | Meaning |
| ------ | ------- |
| `filled` | Fields were filled in (listed in `fields`). |
| `nothing_found` | The DOI is known, but no source has the missing fields. |
| `complete` | Nothing was missing. |
| `no_doi` | The entry has no DOI, or its doi field doesn't hold one. |
| `not_found` | Nobody knows the DOI. |
| `failed` | The metadata could not be fetched. |

The exit status is 1 if a DOI was unknown or a lookup failed.

## Keywords

```bash
bibtui keywords list refs.bib                                 # what's in use
bibtui keywords edit refs.bib Smith2020 Jones2015 --add firn --remove todo
bibtui keywords rename refs.bib remote-sensing "remote sensing"
bibtui keywords rename refs.bib greenland Greenland           # unify the case
bibtui keywords delete refs.bib todo tmp
```

These work like the TUI's **Edit keywords** (<kbd>k</kbd>) and ignore case:
`keywords edit --add greenland` doesn't add a second "Greenland", and renaming
`greenland` to `Greenland` changes every spelling of it. Renaming to a keyword
an entry already has merges the two. Entries whose keywords don't change are
left exactly as they were. `bibtui keywords refs.bib` is short for
`keywords list`.

## Settings

```bash
bibtui settings --json
bibtui settings pdf_base_dir=~/papers unpaywall_email=me@example.org
bibtui settings openalex_api_key=KEY auto_fetch_pdf=false --dry-run
```

`settings` shows and changes the settings of the TUI's **Settings** dialog, so
an agent can set bibtui up for you: where PDFs go (`pdf_base_dir`), where
**Add PDF** looks for them (`pdf_download_dir`), the email for open-access
lookups at Unpaywall (`unpaywall_email`), a free OpenAlex API key
(`openalex_api_key`), whether to fetch the PDF after Import by DOI
(`auto_fetch_pdf`), whether to check for updates (`check_for_updates`), and
the citation style of the preview (`default_citation_style`, a style in
`~/.config/bibtui/csl`; an unknown one is refused with the list of installed
styles).

Directories are stored as absolute paths; one that doesn't exist yet gives a
warning. `NAME=` with nothing after it clears a text setting. The API key is
only ever printed by its last four characters. If the TUI is open, it picks up
the changes within a few seconds and keeps them. The TUI's own state (layout,
sort order, columns, theme, recent files) can't be changed here.

## Trying a change first

Every command that changes the file takes `--dry-run`: it prints what would
happen and writes nothing (and moves no PDFs). If the TUI has the file open, it
reloads the changes by itself; see [Saving and backups](../getting-started.md#saving-and-backups).

## JSON output

Add `--json` to any command for output a program can read. `search` prints a
summary of each entry by default; choose the fields with `--fields`:

```bash
bibtui search refs.bib 'a:smith' --json --fields key,year,abstract
```

The fields are `key`, `type`, `title` (as stored, with LaTeX), `title_plain`
(LaTeX decoded), `author`, `year`, `journal`, `doi`, `url`, `keywords` (a
list), `abstract`, `rating`, `read_state`, `urgency` and `file`. `show --json`
prints all of them, plus `other` with the remaining BibTeX fields (`pages`,
`volume`, …).

The commands that write print `dry_run` and what changed: `import` a list of
`results`, one per source (or per entry of a `.bib` file); `edit` the entries
it `changed`, with each field's old and new value, and with `--fill` a `fill`
object with a `summary` and per-entry `results`.

With `--json`, an error is also printed on stdout, so a program always gets
JSON: `{"status": "error", "message": "…", "exit_code": 3}`.

## Errors and exit codes

Output goes to stdout; progress, warnings (such as entries sharing a cite key)
and errors go to stderr.

| Exit code | Meaning |
| --------- | ------- |
| 0 | Success. A search that finds nothing is a success too. |
| 1 | `import` could not import some of the sources; `edit --fill` met an unknown DOI or a failed lookup. |
| 2 | Bad usage: a missing file, an unknown option, field or setting, an invalid query or value, a source `import` doesn't recognise, no PDF directory. Nothing was changed. |
| 3 | Not found: a cite key that isn't in the file (`show` still prints the others; the other commands change nothing). |
