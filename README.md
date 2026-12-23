# bibtui

![bibtui logo](https://raw.githubusercontent.com/tgoelles/bib_tui/main/docs/logo/logo2.png)

> A quiet, powerful home for your references.

[![PyPI](https://img.shields.io/pypi/v/bibtui)](https://pypi.org/project/bibtui/)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Docs](https://img.shields.io/badge/docs-bibtui-deeppurple)](https://tgoelles.github.io/bib_tui/)
[![Publish](https://github.com/tgoelles/bib_tui/actions/workflows/publish.yml/badge.svg)](https://github.com/tgoelles/bib_tui/actions/workflows/publish.yml)
[![CI](https://github.com/tgoelles/bib_tui/actions/workflows/ci.yml/badge.svg)](https://github.com/tgoelles/bib_tui/actions/workflows/ci.yml)

**bibtui** manages a BibTeX library in three ways, all on the same plain
`.bib` file:

- **A terminal app for you** — keyboard-driven and mouse-friendly. Search
  thousands of references as you type, fetch open-access PDFs with a single
  keystroke, and track what you've read.
- **A command line for scripts** — search, import, edit and tag entries from
  the shell, with JSON output and dry runs.
- **A skill for AI agents** — Claude Code, Codex, Copilot, Cursor and other
  agents learn the commands, so you can ask "which papers about firn are in my
  library?" or "add these PDFs and fill in the missing abstracts".

No database, no sync daemon, no account. Untouched entries stay byte-for-byte
the same, so your library diffs cleanly in Git.

📖 **[Read the full documentation →](https://tgoelles.github.io/bib_tui/)**

![bibtui library view](https://raw.githubusercontent.com/tgoelles/bib_tui/main/docs/assets/img/library.png)

## Quick start

```bash
# Install
uv tool install bibtui

# Open the terminal app (without a file, it shows a file browser)
bibtui myrefs.bib

# Or use the command line
bibtui search myrefs.bib 'a:smith y:2015- NOT r:read'
bibtui import myrefs.bib 10.5194/tc-15-1-2021 ~/Downloads/paper.pdf

# Let your AI agent use your library: Claude Code here, others with --dir
bibtui skill install
```

To try it without installing, run `uvx bibtui`.

## What you can do

- **Find anything, instantly** — search title, author, journal, keywords,
  abstract and cite key as you type, with field prefixes (`a:`, `t:`, `k:`,
  `y:`, `ab:`) and `OR`, `NOT` and parentheses.
- **Download PDFs automatically** — one keystroke fetches the open-access PDF
  from arXiv, Copernicus, OpenAlex or Unpaywall and links it to the entry.
- **Import by DOI, arXiv id, ISBN, PDF or `.bib` file** — the metadata,
  including the abstract, is fetched for you, and works already in your
  library are never added twice.
- **Organise** — keywords, read states, priorities and star ratings, all stored
  in your `.bib` file.
- **Script it** — every command has `--json`, `--dry-run` and distinct exit
  codes, and never prompts. `bibtui edit --fill abstract` fills in missing
  fields from each entry's DOI.
  [Learn how →](https://tgoelles.github.io/bib_tui/guide/cli/)
- **Hand it to an AI agent** — bibtui ships an
  [Agent Skill](https://agentskills.io) that matches the installed version and
  teaches agents to search, import, fill in and tag safely: dry runs first,
  reuse your existing keywords, never edit the `.bib` file by hand. If the app
  is open, it reloads the agent's changes by itself.
- **Collaborate with Git** — your library is plain text, so a research group can
  share and review it like code.
  [Learn how →](https://tgoelles.github.io/bib_tui/collaboration/)
- **Run anywhere** — laptop, SSH, or an HPC cluster. Full Textual theming,
  keyboard and mouse.

## Documentation

| Guide | |
| ----- | - |
| [Installation](https://tgoelles.github.io/bib_tui/installation/) | Get bibtui running |
| [Getting started](https://tgoelles.github.io/bib_tui/getting-started/) | The everyday workflow |
| [Searching your library](https://tgoelles.github.io/bib_tui/guide/search/) | Field prefixes and sorting |
| [Fetching PDFs](https://tgoelles.github.io/bib_tui/guide/pdfs/) | Automatic open-access downloads |
| [Command line & AI agents](https://tgoelles.github.io/bib_tui/guide/cli/) | Search, add, import and tag from scripts and agents |
| [Working as a team](https://tgoelles.github.io/bib_tui/collaboration/) | Share a library with Git |
| [Configuration](https://tgoelles.github.io/bib_tui/configuration/) | Settings, themes, CSL styles |

## Contributing

Bug reports, ideas and pull requests are welcome — see the
[development guide](https://tgoelles.github.io/bib_tui/development/) and
[open an issue](https://github.com/tgoelles/bib_tui/issues).

## License

MIT — see [LICENSE](LICENSE).
