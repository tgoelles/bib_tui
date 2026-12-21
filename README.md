# bibtui

![bibtui logo](https://raw.githubusercontent.com/tgoelles/bib_tui/main/docs/logo/logo2.png)

> A quiet, powerful home for your references.

[![PyPI](https://img.shields.io/pypi/v/bibtui)](https://pypi.org/project/bibtui/)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Docs](https://img.shields.io/badge/docs-bibtui-deeppurple)](https://tgoelles.github.io/bib_tui/)
[![Publish](https://github.com/tgoelles/bib_tui/actions/workflows/publish.yml/badge.svg)](https://github.com/tgoelles/bib_tui/actions/workflows/publish.yml)
[![CI](https://github.com/tgoelles/bib_tui/actions/workflows/ci.yml/badge.svg)](https://github.com/tgoelles/bib_tui/actions/workflows/ci.yml)

**bibtui** is a fast, keyboard-driven terminal app for researchers who work with
BibTeX. Open your `.bib` file, search thousands of references instantly, fetch
open-access PDFs with a single keystroke, and track what you've read — without
leaving the terminal. No database, no sync daemon, no account.

📖 **[Read the full documentation →](https://tgoelles.github.io/bib_tui/)**

![bibtui library view](https://raw.githubusercontent.com/tgoelles/bib_tui/main/docs/assets/img/library.png)

## Quick start

```bash
# Run without installing — opens the built-in file browser
uvx bibtui

# Or open a specific library directly
uvx bibtui myrefs.bib

# Or install permanently
uv tool install bibtui

# Let your AI agent use your library: Claude Code here, others with --dir
bibtui skill install
```

## What you can do

- **Find anything, instantly** — search title, author, journal, keywords and
  cite key as you type, with field prefixes like `a:`, `t:`, `k:`, `y:`.
- **Download PDFs automatically** — one keystroke fetches the open-access PDF
  from arXiv, Copernicus, OpenAlex or Unpaywall and links it to the entry.
- **Import by DOI, PDF, or `.bib` file** — paste a DOI, point at a folder of
  PDFs, or pick a downloaded `.bib` file, and the metadata is fetched or parsed
  for you.
- **Organise** — keywords, read states, priorities and star ratings, all stored
  in your `.bib` file.
- **Collaborate with Git** — your library is plain text, so a research group can
  share and review it like code.
  [Learn how →](https://tgoelles.github.io/bib_tui/collaboration/)
- **Script it, or let an AI agent do it** — search, add by DOI, import PDFs
  and tag entries from the shell, with JSON output, so tools like Claude Code
  can answer "which papers about X are in my library?" or "add these PDFs".
  bibtui ships an [Agent Skill](https://agentskills.io) that teaches Claude
  Code, Codex, Copilot, Cursor and other agents the commands:
  `bibtui skill install`.
  [Learn how →](https://tgoelles.github.io/bib_tui/guide/cli/)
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
