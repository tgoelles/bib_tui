# Configuration

bibtui keeps its settings in a single file at:

```text
~/.config/bibtui/config.toml
```

You normally never edit it by hand — change everything from the **Settings**
screen inside the app.

## The settings screen

Open the command palette with <kbd>Ctrl</kbd>+<kbd>P</kbd> and choose
**Settings**.

![The settings screen](assets/img/settings.svg){ loading=lazy }

| Setting                       | What it does                                                            |
| ----------------------------- | ---------------------------------------------------------------------- |
| **PDF base directory**        | Where fetched and attached PDFs are stored, and where links resolve.   |
| **Unpaywall email**           | Used only for rate-limiting Unpaywall requests — no account needed.    |
| **OpenAlex API key**          | Optional. OpenAlex is always free; a free API key raises your daily request limit. |
| **PDF download directory**    | The folder bibtui browses when you attach an existing PDF (<kbd>p</kbd> then <kbd>a</kbd>). |
| **Auto-fetch PDF on import**  | When on, bibtui automatically fetches the PDF after you import an entry by DOI or paste (if it has a DOI/URL and a PDF directory is set). |
| **Check for updates on startup** | When on, bibtui checks PyPI once a day for a newer release.         |
| **Default citation style**    | The default CSL style for the citation preview and <kbd>Shift</kbd>+<kbd>C</kbd>. |

Save with <kbd>Ctrl</kbd>+<kbd>S</kbd>.

### From the command line

The same settings can be shown and changed from the shell, so a script or an
AI agent can do the setup for you:

```bash
bibtui settings                                   # show them
bibtui settings pdf_base_dir=~/papers unpaywall_email=me@example.org
bibtui settings auto_fetch_pdf=false default_citation_style=apa
```

The names are `pdf_base_dir`, `pdf_download_dir`, `unpaywall_email`,
`openalex_api_key`, `auto_fetch_pdf`, `check_for_updates` (both `true` or
`false`) and `default_citation_style` (the name of a style in
`~/.config/bibtui/csl`). An open bibtui picks up the changes within a few
seconds. See [Command line & AI agents](guide/cli.md#settings).

## Table columns

You can choose which columns the entry table shows, and in what order. Open the
command palette with <kbd>Ctrl</kbd>+<kbd>P</kbd> and choose
**Table: Configure columns**.

The panel lists every available column. Alongside the built-in columns (read
state, urgency, PDF, URL, type, year, author, journal, title, added, rating)
and an optional **cite key** column, it offers a column for **any BibTeX field
found in your library** — bibtui discovers these by scanning the whole `.bib`
file, so fields like `doi`, `keywords`, `volume`, or `publisher` can all become
columns.

| Key                                          | Action                                |
| -------------------------------------------- | ------------------------------------- |
| <kbd>Enter</kbd> / <kbd>x</kbd>              | Show / hide the highlighted column    |
| <kbd>Shift</kbd>+<kbd>↑</kbd> / <kbd>↓</kbd> | Move the highlighted column up / down |
| **▲ / ▼** buttons                            | Move the highlighted column up / down |
| **Reset**                                    | Restore the default layout            |
| <kbd>Ctrl</kbd>+<kbd>S</kbd>                 | Save                                  |

Shown columns are ticked with an `X`, like in the keyword picker. Your layout
is saved to `config.toml` (under `[ui] table_columns`) and applied immediately,
so it persists across restarts.
The **Title** column always stretches to fill the remaining width — it's widest
in the maximized *Max table* view (<kbd>m</kbd>).

## Saved filters

Named, saved searches — see [Saved filters](guide/search.md#saved-filters)
for how to use them day to day. They're kept separately from the rest of
your settings, at:

```text
~/.config/bibtui/filters.toml
```

You don't normally edit it by hand — create and manage filters from the
<kbd>f</kbd> menu inside the app — but it's a small, readable file:

```toml
active = "Project X"

[[filter]]
name = "Project X"
query = 'k:sepp y:2010-'

[[filter]]
name = "To read"
query = "r:to-read"
```

`active` is the filter restored on the next start (empty means none).
`query` is a query in the same syntax as the search box — see
[Field prefixes](guide/search.md#field-prefixes). Filters apply to every
`.bib` file you open, not just the one they were created from.

## List/detail split

Press <kbd>&lt;</kbd> / <kbd>&gt;</kbd> to grow or shrink the detail pane in 5%
steps (between 20% and 80% of the window). The split is saved to `config.toml`
(under `[ui] detail_panel_percent`) and restored on the next start. It only
applies to the side-by-side layout — in narrow terminals, where the panes stack
vertically, both always span the full width.

## Themes

bibtui supports the full range of [Textual](https://textual.textualize.io/)
themes — Catppuccin, Nord, Dracula, Gruvbox, Tokyo Night and more — selectable
from the command palette.

=== "Nord"

    ![The Nord theme](assets/img/theme-nord.svg){ loading=lazy }

=== "Gruvbox"

    ![The Gruvbox theme](assets/img/theme-gruvbox.svg){ loading=lazy }

=== "Light"

    ![A light theme](assets/img/theme-light.svg){ loading=lazy }

### Automatic desktop theming (Omarchy 4)

If you run [Omarchy](https://omarchy.org) **4**, bibtui reads your active
desktop theme's palette (`~/.local/state/omarchy/current/theme/colors.toml`)
and builds a matching theme from it — background, accent, surfaces and the
light/dark mode all follow your desktop, updating live within a couple of
seconds when you switch themes with `omarchy-theme-set` or the theme menu.

Omarchy 3 (which kept its theme under `~/.config/omarchy`) is not supported;
on it bibtui falls back to its default theme.

Pick a theme manually at any time and bibtui remembers your choice; reset it
from the command palette (**Theme: Reset to auto**) to follow Omarchy again.

## Citation styles (CSL)

bibtui loads citation styles from:

```text
~/.config/bibtui/csl/
```

On first run it seeds this folder with common defaults:

- `copernicus-publications` — Copernicus / EGU journals
- `apa` — psychology, social sciences, education
- `ieee` — engineering, computer science
- `vancouver` — medicine / biomedical
- `chicago-author-date` — humanities
- `harvard-cite-them-right` — common across Europe and Australia

To add more, download `.csl` files from the
[Citation Style Language repository](https://github.com/citation-style-language/styles)
and drop them into that folder. They'll appear in the style picker.
