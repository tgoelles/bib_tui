import os
import platform
import re
import shutil
import subprocess
import webbrowser
from pathlib import Path
from typing import cast
from urllib.parse import quote_plus, urlparse

from textual import events, on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.command import DiscoveryHit, Hit, Hits, Provider
from textual.containers import Horizontal
from textual.markup import escape
from textual.widgets import DataTable, Footer, Header, Input, TextArea

from bibtui import DOCS_URL, __version__
from bibtui import agent_skill
from bibtui.bib import parser
from bibtui.bib.citekeys import (
    author_year_base,
    is_canonical_author_year_key,
    make_unique_key,
)
from bibtui.bib.keywords import delete_keywords, keyword_counts
from bibtui.bib.library import prepare_import, resolve_import_key
from bibtui.bib.models import BibEntry
from bibtui.pdf.fetcher import pdf_filename
from bibtui.pdf.paths import find_pdf_for_entry, format_jabref_path, parse_jabref_path
from bibtui.utils import update_check
from bibtui.utils.clipboard import copy_to_os_clipboard
from bibtui.utils.doi import normalize_doi
from bibtui.utils.config import (
    SETTINGS_FIELDS,
    Config,
    clamp_detail_panel_percent,
    config_mtime,
    is_first_run,
    load_config,
    save_config,
)
from bibtui.utils.filestate import DiskState
from bibtui.utils.filters import FilterStore, load_filters, save_filters
from bibtui.utils.keymap import COMMAND_PALETTE, COPY_ENTRY, COPY_KEY
from bibtui.utils.opener import open_with_default_app
from bibtui.utils.theme import get_omarchy_theme
from bibtui.widgets.columns import DEFAULT_TABLE_COLUMNS, available_columns
from bibtui.widgets.entry_detail import EntryDetail
from bibtui.widgets.entry_list import EntryList
from bibtui.widgets.modals import (
    AddPDFModal,
    BatchFetchPDFModal,
    BibFileImportReviewModal,
    ColumnConfigModal,
    ConfirmModal,
    DOIModal,
    EditModal,
    FetchPDFModal,
    FileChangedModal,
    FilePickerModal,
    FilterPresetModal,
    FirstRunModal,
    HelpModal,
    ImportBibPickerModal,
    KeywordsModal,
    LibraryFetchConfirmModal,
    NewEntryChooserModal,
    NewEntryModal,
    PasteModal,
    PdfActionsModal,
    PdfImportPickerModal,
    PdfImportReviewModal,
    RawEditModal,
    SettingsModal,
)


class BibTuiCommands(Provider):
    """Exposes bibtui's app-level commands in the command palette.

    Both discovery (empty query) and search yield commands in alphabetical
    order by label, so the palette listing stays stable and easy to scan.
    """

    def _commands(self) -> tuple[tuple[str, object, str], ...]:
        app = cast("BibTuiApp", self.app)
        commands = (
            (
                "AI agents: Install the bibtui skill for Claude Code",
                app.action_install_agent_skill,
                "Teach Claude Code to search and edit your .bib files with "
                "bibtui's commands",
            ),
            (
                "Check for updates",
                app.action_check_for_updates,
                "Check PyPI for a newer bibtui release now",
            ),
            (
                "Filter: Choose preset",
                app.action_filter_presets,
                "Pick a saved filter, or save/edit/delete one",
            ),
            (
                "Library: Fetch missing PDFs",
                app.action_fetch_missing_pdfs,
                "Fetch PDFs for entries missing local files",
            ),
            (
                "Library: Unify citekeys (AuthorYear)",
                app.action_unify_citekeys,
                "Unify citekeys to AuthorYear format",
            ),
            ("Settings", app.action_settings, "Open the settings dialog"),
            (
                "Table: Configure columns",
                app.action_configure_columns,
                "Choose which table columns are shown and their order",
            ),
            (
                "Theme: Reset to auto (Omarchy/OS)",
                app.action_reset_theme,
                "Clear saved theme and follow the OS/Omarchy theme",
            ),
        )
        return tuple(sorted(commands, key=lambda c: c[0].lower()))

    async def discover(self) -> Hits:
        for label, action, help_text in self._commands():
            yield DiscoveryHit(label, action, help=help_text)

    async def search(self, query: str) -> Hits:
        matcher = self.matcher(query)
        for label, action, help_text in self._commands():
            score = matcher.match(label)
            if score > 0:
                yield Hit(score, matcher.highlight(label), action, help=help_text)


class BibTuiApp(App):
    """BibTeX TUI Application."""

    COMMANDS = App.COMMANDS | {BibTuiCommands}

    CSS_PATH = "bibtui.tcss"

    # Footer order follows BINDINGS declaration order, so the block below is
    # laid out left-to-right exactly as it should appear: new/edit, entry
    # state (read state, priority, rating), search, PDF preview, quit/write,
    # help — everything else stays bound but hidden from the footer to keep
    # it scannable (still reachable by key, the in-app `?` help, or the
    # command palette, which the Footer always shows on the right regardless
    # of this list).
    _RATING_GROUP = Binding.Group("Rating")

    BINDINGS = [
        # Footer (visible)
        Binding("n", "new_entry", "New"),
        Binding("e", "edit_entry", "Edit"),
        Binding("k", "edit_keywords", "Keywords"),
        Binding("r", "cycle_read_state", "State"),
        Binding("u", "cycle_priority", "Urgency"),
        Binding("0", "set_rating('0')", "Unrated", group=_RATING_GROUP),
        Binding("1", "set_rating('1')", "★", group=_RATING_GROUP),
        Binding("2", "set_rating('2')", "★★", group=_RATING_GROUP),
        Binding("3", "set_rating('3')", "★★★", group=_RATING_GROUP),
        Binding("4", "set_rating('4')", "★★★★", group=_RATING_GROUP),
        Binding("5", "set_rating('5')", "★★★★★", group=_RATING_GROUP),
        Binding("s", "focus_search", "Search"),
        Binding("f", "filter_presets", "Filter"),
        Binding("p", "pdf_actions_menu", "PDF"),
        Binding("space", "open_pdf", "␣ Show PDF"),
        Binding("q", "quit", "Quit"),
        Binding("w", "save", "Write"),
        Binding("ctrl+d", "open_docs", "Docs"),
        Binding("?", "show_help", "Help"),
        # Hidden from the footer (still active — see the `?` help screen)
        Binding("m", "toggle_table_maximize", "Max table", show=False),
        Binding("v", "toggle_view", "View", show=False),
        Binding("greater_than_sign", "adjust_split(-5)", "Shrink detail", show=False),
        Binding("less_than_sign", "adjust_split(5)", "Grow detail", show=False),
        Binding("b", "open_url", "Browser", show=False),
        Binding("B", "open_openalex", "OpenAlex", show=False),
        # Copy
        Binding(COPY_KEY, "copy_key", "Copy key", show=False, priority=True),
        Binding("C", "copy_citation", "Copy citation", show=False),
        Binding(
            COPY_ENTRY,
            "copy_entry",
            "Copy BibTeX",
            show=False,
            priority=True,
        ),
        Binding("ctrl+y", "copy_entry", "Copy BibTeX", show=False, priority=True),
        # Delete
        Binding("delete", "delete_entry", "Delete", show=False),
        Binding("backspace", "delete_entry", "Delete", show=False),
        Binding("escape", "clear_search", "Clear search", show=False),
        # Command palette — Textual binds ctrl+p by default (App.COMMAND_PALETTE_BINDING);
        # this explicit binding replaces that default so the Cmd alias also works. Textual
        # only auto-adds its own default when no binding with this action exists yet, and
        # overriding COMMAND_PALETTE_BINDING itself doesn't work here — it's registered
        # through a code path that doesn't split comma-separated keys. The Footer shows
        # its own "palette" hint on the right regardless of this binding's show flag.
        Binding(
            COMMAND_PALETTE,
            "command_palette",
            "palette",
            show=False,
            priority=True,
            tooltip="Open the command palette",
        ),
    ]

    def __init__(self, bib_path: str | None, **kwargs):
        super().__init__(**kwargs)
        self._bib_path = bib_path
        self._entries: list[BibEntry] = []
        self._dirty = False
        # The .bib file as last loaded or written; see _check_disk.
        self._disk: DiskState | None = None
        self._disk_warned = False
        self._last_duplicates: dict[str, int] = {}
        self._first_run = is_first_run()
        self._config: Config = load_config()
        self._config_mtime = config_mtime()
        self._filter_store: FilterStore = load_filters()

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal(id="main-content"):
            yield EntryList(
                [],
                columns=self._config.table_columns,
                sort_column=self._config.sort_column,
                sort_reverse=self._config.sort_reverse,
                id="entry-list",
            )
            yield EntryDetail(
                default_csl_style=self._config.default_citation_style,
                id="entry-detail",
            )
        yield Footer()

    def on_mount(self) -> None:
        self._theme_initialized = False
        self._theme_auto_updating = True
        self._omarchy_timer = None
        self.theme = self._config.theme or self._apply_omarchy_theme()
        self.call_after_refresh(self._mark_theme_initialized)
        if not self._config.theme:
            self._start_omarchy_sync()
        self.set_interval(2, self._check_disk)
        if self._bib_path:
            self._update_title()
            self._record_recent_file(self._bib_path)
            self._load_entries()
            self._start_update_check()
            if self._first_run:
                self.call_after_refresh(self._show_first_run)
            else:
                self._maybe_show_agent_skill_hint()
        else:
            self._update_title()
            self.call_after_refresh(self._show_file_picker)

    def _update_title(self) -> None:
        """Set the header's title/subtitle: filename, and the active filter if any."""
        self.title = (
            f"bibtui — {os.path.basename(self._bib_path)}"
            if self._bib_path
            else "bibtui"
        )
        self.sub_title = (
            f"Filter: {self._filter_store.active}" if self._filter_store.active else ""
        )

    def _show_file_picker(self) -> None:
        self.push_screen(
            FilePickerModal(self._config.recent_files), self._on_file_picked
        )

    def _on_file_picked(self, path: str | None) -> None:
        if path is None:
            self.exit()
            return
        self._bib_path = path
        self._update_title()
        self._record_recent_file(path)
        self._load_entries()
        self._start_update_check()
        if self._first_run:
            self.call_after_refresh(self._show_first_run)
        else:
            self._maybe_show_agent_skill_hint()

    def _maybe_show_agent_skill_hint(self) -> None:
        """Tell Claude Code users, once, that bibtui can teach their agent.

        Shown only if Claude Code's directory exists and the skill isn't
        installed there; never again after that, whatever the user does.
        """
        if self._config.agent_skill_hint_shown:
            return
        if not agent_skill.claude_config_dir().is_dir():
            return
        if agent_skill.skill_status(agent_skill.global_skill_path()) != "missing":
            return
        self._config.agent_skill_hint_shown = True
        self._save_config()
        self.notify(
            "bibtui has commands for scripts and AI agents. To let Claude Code "
            "search and edit your library, press Ctrl+P → "
            "[bold]AI agents: Install the bibtui skill[/bold].",
            title="Tip: Claude Code",
            timeout=15,
        )

    def action_install_agent_skill(self) -> None:
        """Install the skill for Claude Code, after asking (command palette)."""
        path = agent_skill.global_skill_path()
        where = escape(agent_skill.display_path(path))
        status = agent_skill.skill_status(path)
        if status == "current":
            self.notify(
                f"The bibtui skill for Claude Code is installed and up to date:\n{where}",
                timeout=6,
            )
            return
        verb = "Install" if status == "missing" else "Update"
        message = (
            f"{verb} the bibtui skill for Claude Code in\n[bold]{where}[/bold]?\n\n"
            "Claude Code then uses bibtui's commands in all your projects when "
            "you ask about a .bib file. From the shell: bibtui skill install."
        )
        if status == "outdated":
            message += "\n\nThe file there differs from this version's skill."
        self.push_screen(
            ConfirmModal(message),
            lambda confirmed: self._install_agent_skill(path) if confirmed else None,
        )

    def _install_agent_skill(self, path: Path) -> None:
        where = escape(agent_skill.display_path(path))
        try:
            result = agent_skill.install_skill(path)
        except OSError as e:
            self.notify(
                f"Could not write the skill: {escape(str(e))}",
                severity="error",
                timeout=8,
            )
            return
        self.notify(f"Skill {result} in {where}", timeout=6)

    def _record_recent_file(self, path: str) -> None:
        recent = [r for r in self._config.recent_files if r != path]
        recent.insert(0, path)
        self._config.recent_files = recent[:8]
        self._save_config()

    def _start_update_check(self) -> None:
        if not self._config.check_for_updates:
            return
        self._check_for_updates()

    def action_check_for_updates(self) -> None:
        """Manually check PyPI for a newer release, regardless of throttle."""
        self.notify("Checking for updates…", timeout=2)
        self._check_for_updates(force=True)

    @work(thread=True)
    def _check_for_updates(self, force: bool = False) -> None:
        now = update_check.utc_now()
        now_iso = update_check.to_utc_iso(now)

        if not force and not update_check.is_due(
            self._config.update_last_check_utc, now
        ):
            cached = self._config.update_latest_version
            if (
                cached
                and update_check.is_newer_version(__version__, cached)
                and not update_check.notified_today(
                    self._config.update_last_notified_utc, now
                )
            ):
                self.app.call_from_thread(
                    self._on_cached_update_available, cached, now_iso
                )
            return

        latest = update_check.fetch_latest_stable_version(timeout=3)
        self.app.call_from_thread(self._on_update_check_done, latest, now_iso, force)

    def _on_update_check_done(
        self, latest: str | None, checked_at_utc: str, force: bool = False
    ) -> None:
        if latest:
            self._config.update_last_check_utc = checked_at_utc
            self._config.update_latest_version = latest

        update_available = bool(
            latest and update_check.is_newer_version(__version__, latest)
        )
        should_notify = update_available and (
            force
            or not update_check.notified_today(
                self._config.update_last_notified_utc,
                update_check.parse_utc_iso(checked_at_utc) or update_check.utc_now(),
            )
        )
        if should_notify:
            self._config.update_last_notified_utc = checked_at_utc

        self._save_config()

        if should_notify and latest:
            self._show_update_notification(latest)
        elif force:
            # A manually triggered check always reports its result.
            if latest is None:
                self.notify(
                    "Could not check for updates (network error).",
                    severity="warning",
                    timeout=5,
                )
            else:
                self.notify(
                    f"You're on the latest version ({__version__}).",
                    timeout=5,
                )

    def _on_cached_update_available(self, latest: str, notified_at_utc: str) -> None:
        self._config.update_last_notified_utc = notified_at_utc
        self._save_config()
        self._show_update_notification(latest)

    def _show_update_notification(self, latest: str) -> None:
        self.notify(
            f"Update available: {latest} (installed {__version__}). "
            "Upgrade with: uv tool upgrade bibtui",
            timeout=8,
        )

    def on_resize(self, event) -> None:
        self.query_one("#main-content").set_class(
            event.size.width < event.size.height * 2, "vertical"
        )
        self._apply_split()

    def _apply_split(self) -> None:
        """Apply the configured list/detail split (horizontal layout only).

        Only the detail pane gets an inline width; the list keeps its
        stylesheet `1fr` so it fills the rest and can still be maximized.
        """
        detail = self.query_one("#entry-detail")
        if self.query_one("#main-content").has_class("vertical"):
            # Vertical layout: let the stylesheet's full-width rules apply.
            detail.styles.width = None
        else:
            detail.styles.width = f"{self._config.detail_panel_percent}%"

    def action_adjust_split(self, delta: int) -> None:
        new_percent = clamp_detail_panel_percent(
            self._config.detail_panel_percent + delta
        )
        if new_percent == self._config.detail_panel_percent:
            return
        self._config.detail_panel_percent = new_percent
        self._save_config()
        self._apply_split()

    def on_paste(self, event: events.Paste) -> None:
        """Forward paste to a focused Input/TextArea, or open PasteModal for BibTeX text."""
        focused = self.focused
        if isinstance(focused, Input):
            focused.insert_text_at_cursor(event.text)
            return
        if isinstance(focused, TextArea):
            focused.insert(event.text)
            return
        # No text widget focused — intercept BibTeX-shaped pastes
        if event.text.strip().startswith("@"):
            event.stop()
            self.push_screen(PasteModal(event.text.strip()), self._on_paste_done)

    def _load_entries(self) -> None:
        self.notify("Loading bibliography...", timeout=2)
        try:
            import shutil as _shutil

            bak = self._bib_path + ".bak"
            if not os.path.exists(bak):
                _shutil.copy2(self._bib_path, bak)
        except Exception:
            pass  # Missing file or permission error — silently skip backup
        try:
            self._read_library()
            duplicates = self._last_duplicates
            entry_list = self.query_one(EntryList)
            entry_list.set_pdf_base_dir(self._config.pdf_base_dir)
            detail = self.query_one(EntryDetail)
            detail.set_pdf_base_dir(self._config.pdf_base_dir)
            detail.set_default_csl_style(self._config.default_citation_style)
            entry_list.refresh_entries(self._entries)
            self._restore_active_filter(entry_list)
            self.notify(f"Loaded {len(self._entries)} entries.", timeout=3)
            if duplicates:
                self.notify(
                    parser.duplicate_keys_message(duplicates),
                    title="Duplicate cite keys",
                    severity="warning",
                    timeout=15,
                )
        except Exception as e:
            self.notify(f"Error loading file: {e}", severity="error")
        self.query_one(DataTable).focus()

    def _read_library(self) -> None:
        """Parse the .bib file into ``_entries`` and remember its state on disk."""
        # Snapshot taken before parsing: a change made while parsing is then
        # noticed by the next check instead of slipping through.
        disk = DiskState.of(self._bib_path)
        self._entries, self._last_duplicates = parser.load_library(self._bib_path)
        self._disk = disk
        self._disk_warned = False
        self._dirty = False

    def _save_config(self) -> None:
        """Save the config, keeping settings another program changed.

        ``bibtui settings`` (an AI agent, a script) may have changed the
        settings since this app read them; saving the app's copy as it is
        would undo that.
        """
        self._refresh_settings_from_disk()
        save_config(self._config)
        self._config_mtime = config_mtime()

    def _refresh_settings_from_disk(self) -> None:
        """Take over the settings if config.toml was written by someone else."""
        mtime = config_mtime()
        if mtime is None or mtime == self._config_mtime:
            return
        self._config_mtime = mtime
        disk = load_config()
        changed = [
            name
            for name in SETTINGS_FIELDS
            if getattr(disk, name) != getattr(self._config, name)
        ]
        if not changed:
            return
        for name in changed:
            setattr(self._config, name, getattr(disk, name))
        if "pdf_base_dir" in changed or "default_citation_style" in changed:
            try:
                entry_list = self.query_one(EntryList)
                detail = self.query_one(EntryDetail)
            except Exception:  # noqa: BLE001 — not mounted yet
                return
            entry_list.set_pdf_base_dir(self._config.pdf_base_dir)
            detail.set_pdf_base_dir(self._config.pdf_base_dir)
            detail.set_default_csl_style(self._config.default_citation_style)
            entry_list.refresh_entries(self._entries)

    def _check_disk(self) -> None:
        """Notice changes made to the .bib file by another program.

        Runs every two seconds. Without unwritten changes the file is reloaded,
        so edits from the CLI, an AI agent or ``git pull`` show up by
        themselves. With unwritten changes it warns once; writing then asks
        what to do (see :meth:`action_save`). Waits while a dialog is open,
        since dialogs may hold entries that a reload would replace.
        """
        if len(self.screen_stack) > 1:
            return
        self._refresh_settings_from_disk()
        if self._disk is None:
            return
        if not self._disk.changed():
            return
        name = os.path.basename(self._bib_path)
        if not self._dirty:
            self._reload_from_disk()
            self.notify(f"{name} changed on disk; reloaded.", timeout=4)
        elif not self._disk_warned:
            self._disk_warned = True
            self.notify(
                f"{name} was changed by another program. Writing will ask "
                "whether to reload it or overwrite it.",
                title="File changed on disk",
                severity="warning",
                timeout=10,
            )

    def _reload_from_disk(self) -> None:
        """Load the .bib file again, keeping the cursor, filter and focus."""
        try:
            self._read_library()
        except Exception as e:
            self.notify(f"Error reloading file: {e}", severity="error")
            return
        entry_list = self.query_one(EntryList)
        entry_list.refresh_entries(self._entries)
        self.query_one(EntryDetail).show_entry(entry_list.selected_entry)
        if self._last_duplicates:
            self.notify(
                parser.duplicate_keys_message(self._last_duplicates),
                title="Duplicate cite keys",
                severity="warning",
                timeout=15,
            )

    def _restore_active_filter(self, entry_list: EntryList) -> None:
        """Reactivate the last-active saved filter preset, if any still exists."""
        if not self._filter_store.active:
            return
        preset = self._filter_store.find(self._filter_store.active)
        if preset is None:
            self._filter_store.active = ""
            self._update_title()
            return
        entry_list.set_preset(preset.name, preset.query)
        self._update_title()

    # ── Entry selection ────────────────────────────────────────────────────

    @on(DataTable.RowHighlighted)
    def on_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        entry = self.query_one(EntryList).selected_entry
        self.query_one(EntryDetail).show_entry(entry)

    @on(DataTable.RowSelected)
    def on_row_selected(self, event: DataTable.RowSelected) -> None:
        entry = self.query_one(EntryList).selected_entry
        self.query_one(EntryDetail).show_entry(entry)

    # ── Actions ───────────────────────────────────────────────────────────

    async def action_quit(self) -> None:
        if not self._dirty:
            self.exit()
            return
        self.push_screen(
            ConfirmModal("You have unwritten changes. Quit without writing?"),
            lambda confirmed: self.exit() if confirmed else None,
        )

    def action_focus_search(self) -> None:
        self.query_one("#search-input", Input).focus()

    def action_clear_search(self) -> None:
        search = self.query_one("#search-input", Input)
        if search.value:
            search.value = ""
            search.blur()
        else:
            search.blur()

    def action_filter_presets(self) -> None:
        entry_list = self.query_one(EntryList)
        self.push_screen(
            FilterPresetModal(
                self._filter_store,
                entry_list.search_query,
                save_filters,
                self._reset_to_all_entries,
            ),
            self._on_filter_chosen,
        )

    def _on_filter_chosen(self, name: str | None) -> None:
        if name is None:
            return
        entry_list = self.query_one(EntryList)
        preset = self._filter_store.find(name) if name else None
        query = preset.query if preset else ""
        entry_list.set_preset(name if preset else "", query)
        self._filter_store.active = name if preset else ""
        save_filters(self._filter_store)
        self._update_title()
        self.query_one(DataTable).focus()

    def _reset_to_all_entries(self) -> None:
        """Clear the active filter on the live entry list + title, without
        touching focus — the Filters modal calls this itself (rather than
        dismissing) when it needs to drop back to "All entries" without
        closing, e.g. right after deleting a filter."""
        self.query_one(EntryList).set_preset("", "")
        self._filter_store.active = ""
        save_filters(self._filter_store)
        self._update_title()

    def action_save(self) -> None:
        if self._disk is not None and self._disk.changed():
            self.push_screen(
                FileChangedModal(os.path.basename(self._bib_path)),
                self._on_file_changed_choice,
            )
            return
        self._write()

    def _on_file_changed_choice(self, choice: str | None) -> None:
        if choice == "reload":
            self._reload_from_disk()
            self.notify("Reloaded from disk; your unwritten changes were discarded.")
        elif choice == "overwrite":
            self._write()

    def _write(self) -> None:
        try:
            parser.save(self._entries, self._bib_path)
            self._disk = DiskState.of(self._bib_path)
            self._disk_warned = False
            self._dirty = False
            self.notify("Written.", timeout=3)
        except Exception as e:
            self.notify(f"Write failed: {e}", severity="error")

    def action_edit_entry(self) -> None:
        entry = self.query_one(EntryList).selected_entry
        if entry is None:
            self.notify("No entry selected.", severity="warning")
            return
        modal = (
            RawEditModal(entry, taken_keys=[e.key for e in self._entries])
            if self.query_one(EntryDetail).raw_mode
            else EditModal(entry)
        )
        self.push_screen(modal, lambda result: self._on_edit_done(result, entry))

    def _on_edit_done(self, result: BibEntry | None, original: BibEntry) -> None:
        if result is None:
            return
        # The raw editor lets the user change the cite key, so locate the entry
        # that was opened by identity — matching on result.key would miss a
        # renamed entry, or hit a different entry that already owns the new key.
        idx = next((i for i, e in enumerate(self._entries) if e is original), None)
        if idx is None:
            self.notify("Entry no longer exists; edit discarded.", severity="error")
            return
        if result.key != original.key and any(
            e.key == result.key for e in self._entries
        ):
            self.notify(
                f"Cite key '{result.key}' is already used by another entry; "
                "edit discarded.",
                severity="error",
            )
            return
        self._entries[idx] = result
        self._dirty = True
        self.query_one(EntryList).refresh_entries(self._entries)
        if result.key != original.key:
            # refresh_entries restores the cursor by the old key, which is gone.
            self.call_after_refresh(self._jump_to_entry, result, "Renamed to")
            self._warn_if_pdf_unlinked(original, result)
        else:
            self.query_one(EntryDetail).show_entry(result)
        self.notify("Entry updated. Press [bold]w[/bold] to write.", timeout=3)

    def _warn_if_pdf_unlinked(self, original: BibEntry, renamed: BibEntry) -> None:
        """Warn when a rename loses a PDF that was found only by the old cite key.

        Without a working ``file`` path, the PDF is found by its name starting
        with the cite key, which a rename breaks.
        """
        base_dir = self._config.pdf_base_dir
        old_pdf = find_pdf_for_entry(original.file, original.key, base_dir)
        if old_pdf and not find_pdf_for_entry(renamed.file, renamed.key, base_dir):
            self.notify(
                f"PDF '{escape(os.path.basename(old_pdf))}' was found by the old "
                "cite key and is no longer linked. Rename it or link it again.",
                severity="warning",
                timeout=8,
            )

    def action_new_entry(self) -> None:
        self.push_screen(NewEntryChooserModal(), self._on_new_entry_choice)

    def _on_new_entry_choice(self, choice: str | None) -> None:
        if choice == "blank":
            self.push_screen(NewEntryModal(), self._on_new_entry_done)
        elif choice == "doi":
            self.action_doi_import()
        elif choice == "pdf":
            self.action_import_pdf()
        elif choice == "bibfile":
            self.action_import_bib_file()
        elif choice == "paste":
            self.action_paste_import()

    def _on_new_entry_done(self, result: BibEntry | None) -> None:
        if result is None:
            return
        self._finalize_imported_entry(result)

    def action_paste_import(self) -> None:
        self.push_screen(PasteModal(), self._on_paste_done)

    def _on_paste_done(self, result: BibEntry | None) -> None:
        if result is None:
            return
        self._finalize_imported_entry(result)

    def action_doi_import(self) -> None:
        self.push_screen(DOIModal(), self._on_doi_done)

    def action_import_pdf(self) -> None:
        if not self._config.pdf_base_dir:
            self.notify(
                "PDF base directory not set. Open Settings (Ctrl+P → Settings).",
                severity="warning",
            )
            return
        self.push_screen(
            PdfImportPickerModal(self._config.pdf_download_dir),
            self._on_pdf_import_picked,
        )

    def _on_pdf_import_picked(self, paths: list[str] | None) -> None:
        if not paths:
            return
        self.push_screen(
            PdfImportReviewModal(
                paths, self._existing_entries_by_doi(), self._config.pdf_base_dir
            ),
            self._on_pdf_import_review_done,
        )

    def _existing_entries_by_doi(self) -> dict[str, BibEntry]:
        """Map identity keys to the matching entry already in the library.

        Keys are normalized DOIs, plus arXiv DOIs for ``eprint``-only
        preprints and ``isbn:<ISBN-13>`` for books — see
        :func:`bibtui.pdf.import_scan.entry_identity_keys`.

        Values are the live entry objects (not copies) so PDF-import can
        link a PDF to an already-existing entry in place — see
        ``_on_pdf_import_review_done`` and ``PdfImportReviewModal``.
        """
        from bibtui.pdf.import_scan import entry_identity_keys

        by_key: dict[str, BibEntry] = {}
        for e in self._entries:
            for key in entry_identity_keys(e):
                by_key.setdefault(key, e)
        return by_key

    def _on_pdf_import_review_done(self, result: dict | None) -> None:
        if not result:
            return
        new_entries = result.get("new") or []
        relinked_entries = result.get("relinked") or []

        if new_entries:
            self._finalize_imported_entries(new_entries)

        if relinked_entries:
            self._dirty = True
            el = self.query_one(EntryList)
            el.refresh_entries(self._entries)
            self.query_one(EntryDetail).show_entry(el.selected_entry)
            noun = "entry" if len(relinked_entries) == 1 else "entries"
            self.notify(
                f"Linked PDF to {len(relinked_entries)} existing {noun}.", timeout=4
            )

    def action_import_bib_file(self) -> None:
        self.push_screen(ImportBibPickerModal(), self._on_bib_file_picked)

    def _on_bib_file_picked(self, path: str | None) -> None:
        if path is None:
            return
        self._load_bib_file(path)

    @work(thread=True)
    def _load_bib_file(self, path: str) -> None:
        """Parse *path* off the UI thread — matches every other import flow
        (``PdfImportReviewModal._scan``, ``FetchPDFModal``,
        ``BatchFetchPDFModal``), so a large merge file doesn't visibly freeze
        the UI while parsing.
        """
        try:
            entries = parser.load(path)
        except Exception as exc:  # noqa: BLE001 — bibtexparser errors vary widely
            self.call_from_thread(self._on_bib_file_parsed, path, None, str(exc))
            return
        self.call_from_thread(self._on_bib_file_parsed, path, entries, None)

    def _on_bib_file_parsed(
        self, path: str, entries: list[BibEntry] | None, error: str | None
    ) -> None:
        filename = os.path.basename(path)
        if error is not None:
            self.notify(f"Could not parse {filename}: {error}", severity="error", timeout=6)
            return

        if not entries:
            self.notify(f"No entries found in {filename}.", severity="warning", timeout=4)
            return

        if len(entries) == 1:
            self._import_single_bib_entry(entries[0])
            return

        self.push_screen(
            BibFileImportReviewModal(entries, self._existing_entries_by_doi(), path),
            self._on_bib_file_review_done,
        )

    def _import_single_bib_entry(self, entry: BibEntry) -> None:
        """Fast path for a file with exactly one entry — the common case of
        a citation downloaded from a journal page. No review screen: the
        file the user picked already *is* the one thing to review, same
        reasoning "Import by DOI" relies on.
        """
        doi = entry.doi.strip()
        if doi:
            existing = self._existing_entries_by_doi().get(normalize_doi(doi))
            if existing is not None:
                self.notify(
                    f"Already in library as '{existing.key}'.",
                    severity="warning",
                    timeout=4,
                )
                return

        self._finalize_imported_entry(entry)

    def _on_bib_file_review_done(self, new_entries: list[BibEntry] | None) -> None:
        if not new_entries:
            return
        self._finalize_imported_entries(new_entries)

    def action_delete_entry(self) -> None:
        entry = self.query_one(EntryList).selected_entry
        if entry is None:
            self.notify("No entry selected.", severity="warning")
            return
        self.push_screen(
            ConfirmModal(
                f"Delete entry [bold]{entry.key}[/bold]?\nThis cannot be undone."
            ),
            lambda confirmed: self._do_delete_entry(entry.key) if confirmed else None,
        )

    def _do_delete_entry(self, key: str) -> None:
        self._entries = [e for e in self._entries if e.key != key]
        self._dirty = True
        el = self.query_one(EntryList)
        el.refresh_entries(self._entries)
        self.query_one(EntryDetail).show_entry(el.selected_entry)
        self.notify(f"Deleted: {key}", timeout=3)

    def _on_doi_done(self, result: BibEntry | None) -> None:
        if result is None:
            return
        self._finalize_imported_entry(result)

    def _resolve_import_key(self, incoming: BibEntry) -> tuple[str | None, str | None]:
        return resolve_import_key(incoming, self._entries)

    def _append_imported_entry(self, entry: BibEntry) -> str | None:
        """Resolve a unique key, stamp date-added, and append *entry*.

        Returns an error message (and leaves ``self._entries`` untouched) if
        the entry couldn't be resolved; otherwise returns ``None``. Does not
        refresh the table, notify, or trigger auto-fetch — callers handle
        that once, either for a single entry or for a whole batch.
        """
        error = prepare_import(entry, self._entries)
        if error:
            return error
        self._entries.append(entry)
        self._dirty = True
        return None

    def _finalize_imported_entry(self, entry: BibEntry) -> None:
        old_key = entry.key
        error = self._append_imported_entry(entry)
        if error:
            self.notify(error, severity="error", timeout=5)
            return

        el = self.query_one(EntryList)
        el.refresh_entries(self._entries)
        self.call_after_refresh(self._jump_to_entry, entry)

        if entry.key != old_key:
            self.notify(
                f"Added: {entry.key} (renamed from {old_key} due to key conflict)",
                timeout=4,
            )
        else:
            self.notify(f"Added: {entry.key}", timeout=3)

        self._maybe_auto_fetch(entry)

    def _finalize_imported_entries(self, entries: list[BibEntry]) -> None:
        """Batch sibling of ``_finalize_imported_entry`` for PDF import.

        Unlike the single-entry path, this never triggers
        ``_maybe_auto_fetch`` — every entry here already has its PDF linked
        from the source file, and auto-fetch has no "already has a file"
        guard, so calling it would immediately refetch and overwrite the
        PDF just attached.
        """
        added = 0
        renamed = 0
        errors: list[str] = []
        last_entry: BibEntry | None = None

        for entry in entries:
            old_key = entry.key
            error = self._append_imported_entry(entry)
            if error:
                errors.append(f"{old_key}: {error}")
                continue
            added += 1
            if entry.key != old_key:
                renamed += 1
            last_entry = entry

        if added:
            el = self.query_one(EntryList)
            el.refresh_entries(self._entries)
            if last_entry is not None:
                self.call_after_refresh(self._jump_to_entry, last_entry)

        noun = "entry" if added == 1 else "entries"
        summary = f"Imported {added} {noun}"
        if renamed:
            summary += f" ({renamed} renamed due to key conflicts)"
        if errors:
            summary += f", {len(errors)} skipped"
        self.notify(summary, timeout=5)
        if errors:
            self.notify("\n".join(errors), severity="warning", timeout=8)

    def _jump_to_entry(self, result: BibEntry, verb: str = "Added") -> None:
        """Move cursor to the given entry after the table has been rendered."""
        el = self.query_one(EntryList)
        try:
            idx = next(i for i, e in enumerate(el._filtered) if e.key == result.key)
            self.query_one(DataTable).move_cursor(row=idx)
            self.query_one(EntryDetail).show_entry(result)
        except StopIteration:
            preset_name, _ = el.active_preset
            if preset_name:
                self.notify(
                    f"{verb} '{result.key}' — hidden by filter '{preset_name}'",
                    severity="warning",
                    timeout=6,
                )

    def _maybe_auto_fetch(self, entry: BibEntry) -> None:
        """Trigger PDF fetch after import if the setting is enabled and prerequisites are met."""
        if not self._config.auto_fetch_pdf:
            return
        if not (entry.doi or entry.url):
            return
        if not self._config.pdf_base_dir:
            return
        self._do_fetch_pdf(entry, True, just_created=True)

    def action_open_url(self) -> None:
        entry = self.query_one(EntryList).selected_entry
        if entry is None:
            self.notify("No entry selected.", severity="warning")
            return
        url = entry.url
        if not url:
            self.notify("No URL for this entry.", severity="warning")
            return
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            self.notify(f"Invalid URL: {url}", severity="error", timeout=5)
            return
        webbrowser.open(url)
        self.notify(f"Opening: {url[:60]}", timeout=3)

    def action_open_openalex(self) -> None:
        entry = self.query_one(EntryList).selected_entry
        if entry is None:
            self.notify("No entry selected.", severity="warning")
            return

        title = entry.title_plain.strip()
        doi = entry.doi.strip()
        query = title if title else doi
        if not query:
            self.notify("Entry has neither DOI nor title.", severity="warning")
            return

        openalex_url = f"https://openalex.org/works?search={quote_plus(query)}"
        webbrowser.open(openalex_url)

        if title:
            self.notify("Opening OpenAlex (title search)", timeout=3)
        else:
            self.notify("Opening OpenAlex (DOI search)", timeout=3)

    def action_pdf_actions_menu(self) -> None:
        """`p`: open the PDF actions chooser for the selected entry — the
        single entry point for Open/Fetch/Add/Copy PDF/Copy path/Delete,
        mirroring how `n` is the single entry point for adding an entry."""
        entry = self.query_one(EntryList).selected_entry
        if entry is None:
            self.notify("No entry selected.", severity="warning")
            return
        self.push_screen(
            PdfActionsModal(entry, self._config.pdf_base_dir),
            self._on_pdf_actions_choice,
        )

    def _on_pdf_actions_choice(self, choice: str | None) -> None:
        actions = {
            "open": self.action_open_pdf,
            "fetch": self.action_fetch_pdf,
            "add": self.action_add_pdf,
            "copy_file": self.action_pdf_copy_file,
            "copy_path": self.action_pdf_copy_path,
            "delete": self.action_pdf_delete,
        }
        action = actions.get(choice) if choice else None
        if action is not None:
            action()

    def action_fetch_pdf(self) -> None:
        entry = self.query_one(EntryList).selected_entry
        if entry is None:
            self.notify("No entry selected.", severity="warning")
            return
        if not entry.doi and not entry.url and not entry.title:
            self.notify(
                "Entry has no DOI, URL, or title — cannot fetch PDF.",
                severity="warning",
            )
            return
        dest_dir = self._config.pdf_base_dir
        if not dest_dir:
            self.notify(
                "PDF base directory not set. Open Settings (Ctrl+P → Settings).",
                severity="warning",
            )
            return
        dest_path = os.path.join(dest_dir, pdf_filename(entry))
        has_valid_link = bool(
            entry.file and os.path.exists(parse_jabref_path(entry.file, dest_dir))
        )
        if os.path.exists(dest_path):
            if not has_valid_link:
                self._link_pdf_to_entry(
                    entry,
                    dest_path,
                    f"Found existing PDF and linked: {entry.key}",
                )
                return
            self.push_screen(
                ConfirmModal(f"PDF already exists:\n{dest_path}\n\nOverwrite?"),
                lambda confirmed: self._do_fetch_pdf(entry, confirmed),
            )
        else:
            self._do_fetch_pdf(entry, True)

    def _do_fetch_pdf(
        self, entry: BibEntry, confirmed: bool | None, just_created: bool = False
    ) -> None:
        if not confirmed:
            return
        self.push_screen(
            FetchPDFModal(
                entry,
                self._config.pdf_base_dir,
                self._config.unpaywall_email,
                self._config.openalex_api_key,
                overwrite=True,
                just_created=just_created,
            ),
            self._on_fetch_pdf_done,
        )

    def _on_fetch_pdf_done(self, result: tuple[str, str] | None) -> None:
        if result is None:
            return
        entry = self.query_one(EntryList).selected_entry
        if entry is None:
            return
        path, provider = result
        self._link_pdf_to_entry(
            entry,
            path,
            f"PDF saved and linked via {provider}: {entry.key}",
        )

    def action_add_pdf(self) -> None:
        entry = self.query_one(EntryList).selected_entry
        if entry is None:
            self.notify("No entry selected.", severity="warning")
            return
        dest_dir = self._config.pdf_base_dir
        if not dest_dir:
            self.notify(
                "PDF base directory not set. Open Settings (Ctrl+P → Settings).",
                severity="warning",
            )
            return
        self.push_screen(
            AddPDFModal(entry, dest_dir, self._config.pdf_download_dir),
            self._on_add_pdf_done,
        )

    def _on_add_pdf_done(self, result: str | None) -> None:
        if result is None:
            return
        entry = self.query_one(EntryList).selected_entry
        if entry is None:
            return
        self._link_pdf_to_entry(entry, result, f"PDF added and linked: {entry.key}")

    def _link_pdf_to_entry(self, entry: BibEntry, path: str, message: str) -> None:
        entry.file = format_jabref_path(path, self._config.pdf_base_dir)
        self._dirty = True
        self.query_one(EntryList).refresh_row(entry)
        self.query_one(EntryDetail).show_entry(entry)
        self.notify(message, timeout=4)

    def action_open_pdf(self) -> None:
        entry = self.query_one(EntryList).selected_entry
        if entry is None:
            self.notify("No entry selected.", severity="warning")
            return
        if not entry.file:
            self.notify("No PDF linked for this entry.", severity="warning")
            return
        path = find_pdf_for_entry(entry.file, entry.key, self._config.pdf_base_dir)
        if not path:
            stored = parse_jabref_path(entry.file, self._config.pdf_base_dir)
            self.notify(f"PDF not found: {stored}", severity="error", timeout=5)
            return
        try:
            open_with_default_app(path)
        except Exception as e:
            self.notify(f"Could not open PDF: {e}", severity="error", timeout=5)

    def action_pdf_copy_file(self) -> None:
        _entry, path = self._selected_entry_pdf_path()
        if path is None:
            return
        try:
            self._copy_pdf_file_to_clipboard(path)
            self.notify("Copied PDF file to clipboard.", timeout=3)
        except Exception as e:
            self.notify(f"Could not copy PDF file: {e}", severity="error", timeout=5)

    def action_pdf_copy_path(self) -> None:
        _entry, path = self._selected_entry_pdf_path()
        if path is None:
            return
        self._copy_text(path, "Copied PDF path.")

    def action_pdf_delete(self) -> None:
        entry, path = self._selected_entry_pdf_path()
        if entry is None or path is None:
            return
        self.push_screen(
            ConfirmModal(
                f"Delete PDF for [bold]{entry.key}[/bold]?\n"
                "This deletes the file from disk and removes the link."
            ),
            lambda confirmed: (
                self._do_delete_pdf(entry.key, path) if confirmed else None
            ),
        )

    def _selected_entry_pdf_path(self) -> tuple[BibEntry | None, str | None]:
        entry = self.query_one(EntryList).selected_entry
        if entry is None:
            self.notify("No entry selected.", severity="warning")
            return None, None
        path = find_pdf_for_entry(entry.file, entry.key, self._config.pdf_base_dir)
        if not path:
            self.notify("No local PDF found for this entry.", severity="warning")
            return entry, None
        return entry, path

    def _copy_pdf_file_to_clipboard(self, path: str) -> None:
        pdf_path = Path(path).expanduser().resolve()
        if not pdf_path.exists():
            raise FileNotFoundError(f"PDF not found: {pdf_path}")

        system = platform.system()
        if system == "Linux":
            uri = pdf_path.as_uri()
            wl_copy = shutil.which("wl-copy")
            if wl_copy:
                # Use the generic file clipboard format most Linux file managers support.
                subprocess.run(
                    [wl_copy, "--type", "text/uri-list"],
                    input=f"{uri}\n".encode("utf-8"),
                    check=True,
                )
                return

            xclip = shutil.which("xclip")
            if xclip:
                subprocess.run(
                    [xclip, "-selection", "clipboard", "-t", "text/uri-list"],
                    input=f"{uri}\n".encode("utf-8"),
                    check=True,
                )
                return

            raise RuntimeError("Install 'wl-copy' or 'xclip' for PDF clipboard copy")

        if system == "Darwin":
            script = (
                'set the clipboard to (POSIX file "'
                + str(pdf_path).replace('"', '\\"')
                + '")'
            )
            subprocess.run(["osascript", "-e", script], check=True)
            return

        if system == "Windows":
            ps_path = str(pdf_path).replace("'", "''")
            subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    f"Set-Clipboard -Path '{ps_path}'",
                ],
                check=True,
            )
            return

        raise RuntimeError("PDF clipboard copy is not supported on this platform")

    def _do_delete_pdf(self, entry_key: str, path: str) -> None:
        removed = False
        if os.path.exists(path):
            try:
                os.remove(path)
                removed = True
            except Exception as e:
                self.notify(f"Could not delete PDF: {e}", severity="error", timeout=5)
                return

        entry = next((e for e in self._entries if e.key == entry_key), None)
        if entry is not None:
            entry.file = ""
            self._dirty = True
            self.query_one(EntryList).refresh_row(entry)
            self.query_one(EntryDetail).show_entry(
                self.query_one(EntryList).selected_entry
            )

        if removed:
            self.notify(f"Deleted PDF and unlinked: {entry_key}", timeout=4)
        else:
            self.notify(f"PDF already missing; link removed: {entry_key}", timeout=4)

    def action_set_rating(self, value: str) -> None:
        entry = self.query_one(EntryList).selected_entry
        if entry is None:
            return
        try:
            rating = max(0, min(5, int(value)))
        except ValueError:
            return
        entry.rating = rating
        self._dirty = True
        self.query_one(EntryList).refresh_row(entry)
        self.query_one(EntryDetail).show_entry(entry)

    def action_cycle_read_state(self) -> None:
        entry = self.query_one(EntryList).selected_entry
        if entry is None:
            return
        entry.cycle_read_state()
        self._dirty = True
        self.query_one(EntryList).refresh_row(entry)
        self.query_one(EntryDetail).show_entry(entry)

    def action_cycle_priority(self) -> None:
        entry = self.query_one(EntryList).selected_entry
        if entry is None:
            return
        entry.cycle_priority()
        self._dirty = True
        self.query_one(EntryList).refresh_row(entry)
        self.query_one(EntryDetail).show_entry(entry)

    def action_settings(self) -> None:
        self.push_screen(SettingsModal(self._config), self._on_settings_done)

    def action_configure_columns(self) -> None:
        active = self._config.table_columns or DEFAULT_TABLE_COLUMNS
        self.push_screen(
            ColumnConfigModal(available_columns(self._entries), list(active)),
            self._on_columns_done,
        )

    def _on_columns_done(self, keys: list[str] | None) -> None:
        if keys is None:
            return
        self._config.table_columns = keys
        self._save_config()
        self.query_one(EntryList).set_columns(keys)
        self.notify("Table columns updated.", timeout=3)

    def on_entry_list_sort_changed(self, event: EntryList.SortChanged) -> None:
        self._config.sort_column = event.column
        self._config.sort_reverse = event.reverse
        self._save_config()

    def action_reset_theme(self) -> None:
        self._config.theme = ""
        self._save_config()
        self._theme_auto_updating = True
        self.theme = self._apply_omarchy_theme()
        self._theme_auto_updating = False
        self._start_omarchy_sync()
        self.notify("Theme reset to auto (Omarchy/OS).", timeout=2)

    def action_fetch_missing_pdfs(self) -> None:
        self._start_library_fetch_missing_pdfs()

    def action_unify_citekeys(self) -> None:
        self._start_library_unify_citekeys()

    def _start_library_fetch_missing_pdfs(self) -> None:
        dest_dir = self._config.pdf_base_dir
        if not dest_dir:
            self.notify(
                "PDF base directory not set. Open Settings (Ctrl+P → Settings).",
                severity="warning",
            )
            return

        linked_count = self._autolink_existing_local_pdfs()
        if linked_count:
            self.notify(
                f"Auto-linked {linked_count} existing PDF"
                f"{'s' if linked_count != 1 else ''}.",
                timeout=4,
            )

        self.push_screen(LibraryFetchConfirmModal(), self._on_library_fetch_confirmed)

    def _on_library_fetch_confirmed(self, result: tuple[bool, bool] | None) -> None:
        if not result:
            return
        confirmed, overwrite_broken_links = result
        if not confirmed:
            return

        candidates = self._missing_pdf_candidates(overwrite_broken_links)
        if not candidates:
            self.notify("No missing PDFs found in this library.", timeout=4)
            return

        self._run_batch_fetch_missing_pdfs(candidates, overwrite_broken_links)

    def _missing_pdf_candidates(self, overwrite_broken_links: bool) -> list[BibEntry]:
        candidates: list[BibEntry] = []
        base_dir = self._config.pdf_base_dir
        for entry in self._entries:
            has_local_pdf = bool(find_pdf_for_entry(entry.file, entry.key, base_dir))
            if has_local_pdf:
                continue
            if entry.file and not overwrite_broken_links:
                continue
            candidates.append(entry)
        return candidates

    def _autolink_existing_local_pdfs(self) -> int:
        base_dir = self._config.pdf_base_dir
        linked = 0
        for entry in self._entries:
            stored_valid = bool(
                entry.file and os.path.exists(parse_jabref_path(entry.file, base_dir))
            )
            if stored_valid:
                continue

            found = find_pdf_for_entry(entry.file, entry.key, base_dir)
            if not found:
                continue

            entry.file = format_jabref_path(found, base_dir)
            linked += 1

        if linked:
            self._dirty = True
            self.query_one(EntryList).refresh_entries(self._entries)
            selected = self.query_one(EntryList).selected_entry
            self.query_one(EntryDetail).show_entry(selected)

        return linked

    def _run_batch_fetch_missing_pdfs(
        self, candidates: list[BibEntry], overwrite_broken_links: bool
    ) -> None:
        self.push_screen(
            BatchFetchPDFModal(
                candidates,
                self._config.pdf_base_dir,
                self._config.unpaywall_email,
                self._config.openalex_api_key,
                overwrite_broken_links=overwrite_broken_links,
            ),
            self._on_batch_fetch_missing_pdfs_done,
        )

    def _on_batch_fetch_missing_pdfs_done(self, result: dict | None) -> None:
        if not result:
            return

        paths_by_key: dict[str, str] = result.get("paths_by_key", {})
        if paths_by_key:
            for entry in self._entries:
                path = paths_by_key.get(entry.key)
                if path:
                    entry.file = format_jabref_path(path, self._config.pdf_base_dir)
            self._dirty = True
            self.query_one(EntryList).refresh_entries(self._entries)
            selected = self.query_one(EntryList).selected_entry
            self.query_one(EntryDetail).show_entry(selected)

        self.notify(
            f"Library fetch finished: {result.get('success', 0)} fetched, "
            f"{result.get('failed', 0)} failed, {result.get('skipped', 0)} skipped.",
            timeout=5,
        )

    def _start_library_unify_citekeys(self) -> None:
        scan = self._scan_citekey_unification()
        rename_count = len(scan["plan"])
        already_ok = scan["already_ok"]
        skipped_missing_metadata = scan["skipped_missing_metadata"]
        if rename_count == 0:
            self.notify(
                "No citekeys to change "
                f"({already_ok} already match AuthorYear"
                + (
                    f", {skipped_missing_metadata} skipped: missing author/year"
                    if skipped_missing_metadata
                    else ""
                )
                + ").",
                timeout=5,
            )
            return

        preview_count = min(3, rename_count)
        preview_lines = "\n".join(
            f"  {entry.key} → {new_key}"
            for entry, new_key in scan["plan"][:preview_count]
        )
        preview_more = (
            f"\n  … and {rename_count - preview_count} more"
            if rename_count > preview_count
            else ""
        )

        msg = (
            "This will change citation keys across the whole library.\n\n"
            "[bold]Warning:[/bold] Existing LaTeX documents using old citekeys may break.\n\n"
            f"Entries scanned: {scan['total']}\n"
            f"Already matching AuthorYear: {already_ok}\n"
            f"Will be renamed: {rename_count}\n\n"
            + (
                f"Skipped (missing author/year): {skipped_missing_metadata}\n\n"
                if skipped_missing_metadata
                else ""
            )
            + "Preview:\n"
            + preview_lines
            + preview_more
            + "\n\n"
            + "Continue?"
        )
        self.push_screen(
            ConfirmModal(msg),
            lambda confirmed: (
                self._apply_citekey_unification(scan["plan"]) if confirmed else None
            ),
        )

    def _scan_citekey_unification(self) -> dict:
        skipped_missing_metadata = 0
        used_keys: set[str] = set()
        plan: list[tuple[BibEntry, str]] = []
        already_ok = 0
        pending: list[BibEntry] = []

        for entry in self._entries:
            current_key = (entry.key or "").strip()
            if is_canonical_author_year_key(current_key):
                already_ok += 1
                used_keys.add(current_key)
                continue

            if not self._has_author_and_year(entry):
                skipped_missing_metadata += 1
                used_keys.add(current_key)
                continue

            pending.append(entry)

        for entry in pending:
            base = author_year_base(entry.author, entry.year)
            new_key = make_unique_key(base, used_keys)
            used_keys.add(new_key)
            if new_key == (entry.key or "").strip():
                already_ok += 1
            else:
                plan.append((entry, new_key))

        return {
            "total": len(self._entries),
            "already_ok": already_ok,
            "skipped_missing_metadata": skipped_missing_metadata,
            "plan": plan,
        }

    def _has_author_and_year(self, entry: BibEntry) -> bool:
        if not (entry.author or "").strip():
            return False
        return bool(re.search(r"\d{4}", entry.year or ""))

    def _apply_citekey_unification(self, plan: list[tuple[BibEntry, str]]) -> None:
        if not plan:
            return

        file_renamed = 0
        file_conflicts = 0
        base_dir = self._config.pdf_base_dir

        for entry, new_key in plan:
            old_key = entry.key

            if base_dir and entry.file:
                current_path = find_pdf_for_entry(entry.file, old_key, base_dir)
                if current_path and os.path.exists(current_path):
                    target_name = pdf_filename(
                        BibEntry(
                            key=new_key,
                            entry_type=entry.entry_type,
                            title=entry.title,
                        )
                    )
                    target_path = os.path.join(base_dir, target_name)
                    if os.path.abspath(current_path) != os.path.abspath(target_path):
                        if os.path.exists(target_path):
                            file_conflicts += 1
                        else:
                            os.replace(current_path, target_path)
                            entry.file = format_jabref_path(target_path, base_dir)
                            file_renamed += 1

            entry.key = new_key

        self._dirty = True
        self.query_one(EntryList).refresh_entries(self._entries)
        selected = self.query_one(EntryList).selected_entry
        self.query_one(EntryDetail).show_entry(selected)

        self.notify(
            f"Citekeys unified: {len(plan)} renamed, {file_renamed} PDF files renamed"
            + (
                f", {file_conflicts} file renames skipped (target exists)."
                if file_conflicts
                else "."
            ),
            timeout=6,
        )

    def _show_first_run(self) -> None:
        def _after_welcome(open_settings: bool | None) -> None:
            # Always persist an empty config so this modal never appears again.
            if is_first_run():
                self._save_config()
            if open_settings:
                self.push_screen(SettingsModal(self._config), self._on_settings_done)

        self.push_screen(FirstRunModal(), _after_welcome)

    def _start_omarchy_sync(self) -> None:
        """Start (or restart) the periodic Omarchy theme sync timer."""
        if self._omarchy_timer is not None:
            self._omarchy_timer.stop()
        self._omarchy_timer = self.set_interval(2, self._sync_omarchy_theme)

    def _apply_omarchy_theme(self) -> str:
        """Detect the Omarchy theme, register it, and return its name.

        Falls back to ``textual-dark`` when Omarchy 4 is not present.
        """
        theme = get_omarchy_theme()
        if theme is None:
            return "textual-dark"
        self.register_theme(theme)
        return theme.name

    def _mark_theme_initialized(self) -> None:
        self._theme_initialized = True
        self._theme_auto_updating = False

    def watch_theme(self, theme_name: str) -> None:
        if not self._theme_initialized or self._theme_auto_updating:
            return
        self._config.theme = theme_name
        self._save_config()

    def _sync_omarchy_theme(self) -> None:
        if self._config.theme:
            return
        new_theme = self._apply_omarchy_theme()
        if new_theme != self.theme:
            self._theme_auto_updating = True
            self.theme = new_theme
            self._theme_auto_updating = False

    def _on_settings_done(self, result: Config | None) -> None:
        if result is None:
            return
        self._config = result
        save_config(result)
        self._config_mtime = config_mtime()
        self.query_one(EntryList).set_pdf_base_dir(result.pdf_base_dir)
        detail = self.query_one(EntryDetail)
        detail.set_pdf_base_dir(result.pdf_base_dir)
        detail.set_default_csl_style(result.default_citation_style)
        self.query_one(EntryList).refresh_entries(self._entries)
        self.notify("Settings written.", timeout=2)

    def action_toggle_view(self) -> None:
        self.query_one(EntryDetail).toggle_view()

    def action_toggle_table_maximize(self) -> None:
        entry_list = self.query_one(EntryList)
        screen = self.screen
        if screen.maximized is entry_list:
            screen.minimize()
            return
        if screen.maximized is not None:
            screen.minimize()
        self.query_one(DataTable).focus()
        if not screen.maximize(entry_list, container=False):
            self.notify(
                "Cannot maximize table pane in current state.", severity="warning"
            )

    def action_show_help(self) -> None:
        self.push_screen(HelpModal())

    def action_open_docs(self) -> None:
        webbrowser.open(DOCS_URL)
        self.notify("Opening online documentation", timeout=3)

    def _copy_text(self, text: str, label: str) -> None:
        """Copy *text* to the clipboard and notify with *label*.

        Emits OSC 52 (works over SSH and in modern terminals) *and* shells out
        to the OS clipboard tool (works in macOS Terminal.app, iTerm2 and tmux,
        where OSC 52 is unavailable or off by default), so between them a copy
        lands in every common setup.
        """
        self.copy_to_clipboard(text)
        copy_to_os_clipboard(text)
        self.notify(label, timeout=2)

    def action_copy_key(self) -> None:
        focused = self.focused
        if isinstance(focused, (Input, TextArea)):
            selected = getattr(focused, "selected_text", "")
            if selected:
                self._copy_text(selected, "Copied selection")
            return

        entry = self.query_one(EntryList).selected_entry
        if entry is None:
            return
        self._copy_text(entry.key, f"Copied: {entry.key}")

    def action_copy_entry(self) -> None:
        entry = self.query_one(EntryList).selected_entry
        if entry is None:
            self.notify("No entry selected.", severity="warning")
            return
        self._copy_text(
            parser.entry_to_bibtex_str(entry), f"Copied BibTeX: {entry.key}"
        )

    def action_copy_citation(self) -> None:
        entry = self.query_one(EntryList).selected_entry
        if entry is None:
            self.notify("No entry selected.", severity="warning")
            return

        citation = self.query_one(EntryDetail).citation_preview_text()
        if not citation:
            self.notify(
                "Citation preview unavailable for this entry.", severity="warning"
            )
            return

        self._copy_text(citation, f"Copied citation: {entry.key}")

    def action_edit_keywords(self) -> None:
        entry = self.query_one(EntryList).selected_entry
        if entry is None:
            self.notify("No entry selected.", severity="warning")
            return
        all_kws, kw_counts = self._all_keywords()
        self.push_screen(
            KeywordsModal(entry, all_kws, kw_counts), self._on_keywords_done
        )

    def _all_keywords(self) -> tuple[list[str], dict[str, int]]:
        """All unique keywords across the bib file, sorted by frequency descending."""
        counts = keyword_counts(self._entries)
        return [kw for kw, _ in counts], dict(counts)

    def _on_keywords_done(self, result: tuple[str, set[str]] | None) -> None:
        if result is None:
            return
        keywords_str, delete_everywhere = result
        entry = self.query_one(EntryList).selected_entry
        if entry is None:
            return
        entry.keywords = keywords_str
        if delete_everywhere:
            others = (e for e in self._entries if e is not entry)
            delete_keywords(others, delete_everywhere, ignore_case=False)
        self._dirty = True
        self.query_one(EntryList).refresh_entries(self._entries)
        self.query_one(EntryDetail).show_entry(entry)
        self.notify("Keywords updated. Press [bold]w[/bold] to write.", timeout=3)
