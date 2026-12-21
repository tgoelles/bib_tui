import re
from pathlib import Path

import bibtexparser
from bibtexparser import model as bpmodel

from .models import READ_STATES, BibEntry


class _SourceBlock:
    def __init__(
        self,
        kind: str,
        text: str,
        key: str | None = None,
        parsed_entry: BibEntry | None = None,
    ) -> None:
        self.kind = kind
        self.text = text
        self.key = key
        self.parsed_entry = parsed_entry
        self.bp_entry: bpmodel.Entry | None = None


def _find_block_end(text: str, open_idx: int, open_char: str, close_char: str) -> int:
    """Find the closing delimiter of a BibTeX block, tracking brace/paren depth.

    In BibTeX syntax every ``{`` and ``}`` is structural regardless of a
    preceding backslash, so no escape-skipping is performed here.
    """
    depth = 0
    for i in range(open_idx, len(text)):
        ch = text[i]
        if ch == open_char:
            depth += 1
        elif ch == close_char:
            depth -= 1
            if depth == 0:
                return i + 1
    return -1


def _build_line_offsets(text: str) -> list[int]:
    """Return a list where index *i* is the byte offset of line *i* (0-indexed)."""
    offsets: list[int] = []
    pos = 0
    for line in text.split("\n"):
        offsets.append(pos)
        pos += len(line) + 1  # +1 for the '\n'
    return offsets


def _parse_source_blocks(
    text: str, src_lib: object | None = None
) -> list[_SourceBlock]:
    """Decompose *text* into _SourceBlock objects.

    Entry positions are anchored via bibtexparser's ``start_line`` attribute
    so that every ``@TYPE{...}`` block is located accurately even when field
    values contain ``@`` characters, unbalanced LaTeX constructs, or unusual
    whitespace.  Non-entry content (comments, whitespace, preambles, strings)
    between entries is preserved verbatim as ``kind='text'`` blocks.
    """
    if src_lib is None:
        try:
            src_lib = bibtexparser.parse_string(text)
        except Exception:
            return []

    if not src_lib.entries:
        return []

    line_offsets = _build_line_offsets(text)
    n = len(text)

    # Only Entry blocks have byte-accurate start_line; sort by position.
    sorted_entries = sorted(src_lib.entries, key=lambda e: e.start_line)

    blocks: list[_SourceBlock] = []
    cursor = 0

    for bp_entry in sorted_entries:
        start = line_offsets[bp_entry.start_line]

        # Emit text (comments, whitespace, etc.) before this entry.
        if start > cursor:
            blocks.append(_SourceBlock(kind="text", text=text[cursor:start]))

        # Locate the opening delimiter of the entry body (skip @TYPE_NAME).
        j = start + 1  # skip '@'
        while j < n and text[j].isalpha():
            j += 1
        while j < n and text[j].isspace():
            j += 1

        if j >= n or text[j] not in "{(":
            # Unexpected format — emit remainder as text and stop.
            blocks.append(_SourceBlock(kind="text", text=text[start:]))
            cursor = n
            break

        open_char = text[j]
        close_char = "}" if open_char == "{" else ")"
        end = _find_block_end(text, j, open_char, close_char)

        if end < 0:
            blocks.append(_SourceBlock(kind="text", text=text[start:]))
            cursor = n
            break

        block_text = text[start:end]
        cursor = end

        parsed_entry: BibEntry | None = None
        try:
            parsed_entry = _to_bib_entry(bp_entry)
        except Exception:
            parsed_entry = None

        blocks.append(
            _SourceBlock(
                kind="entry",
                text=block_text,
                key=bp_entry.key,
                parsed_entry=parsed_entry,
            )
        )
        blocks[-1].bp_entry = bp_entry

    # Trailing text after the last entry.
    if cursor < n:
        blocks.append(_SourceBlock(kind="text", text=text[cursor:]))

    return blocks


def _detect_indent(block_text: str) -> str:
    """Return the indentation string used for fields in *block_text*."""
    for line in block_text.splitlines():
        stripped = line.lstrip()
        if stripped and not stripped.startswith("@") and "=" in stripped:
            return line[: len(line) - len(line.lstrip())]
    return "\t"


def _patch_entry_block(
    block_text: str, bp_entry: bpmodel.Entry, desired: BibEntry
) -> str:
    """Return *block_text* with only the changed/added/removed fields patched.

    Each field owns the lines from its ``Field.start_line`` (absolute, so made
    relative via ``Entry.start_line``) up to the line before the next field
    starts, minus trailing blank lines — so multi-line values are replaced or
    removed as a whole. Everything else — citekey, field casing, spacing,
    order — is left byte-for-byte identical. Layouts that can't be patched
    line-wise (several fields on one line, a field on the ``@type{key,`` line,
    a closing brace sharing a line with a value) fall back to serializing the
    whole entry.
    """
    entry_start_line = bp_entry.start_line
    indent = _detect_indent(block_text)
    lines = block_text.split("\n")

    close_idx = None
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].strip() in ("}", ")"):
            close_idx = i
            break
    if close_idx is None:
        return _serialize_entry(desired)

    starts: list[tuple[int, str]] = []
    for f in bp_entry.fields:
        rel_line = f.start_line - entry_start_line
        if rel_line <= 0 or rel_line >= close_idx:
            return _serialize_entry(desired)
        starts.append((rel_line, f.key.lower()))
    starts.sort()
    if len({line for line, _ in starts}) != len(starts):
        return _serialize_entry(desired)

    # key -> (first line, last line) of the field, inclusive.
    spans: dict[str, tuple[int, int]] = {}
    for n, (first, key_lower) in enumerate(starts):
        last = (starts[n + 1][0] if n + 1 < len(starts) else close_idx) - 1
        while last > first and not lines[last].strip():
            last -= 1
        spans[key_lower] = (first, last)

    desired_fields = _bp_field_map(_to_bp_entry(desired))
    # Normalise the original through the same BibEntry pipeline as *desired*, so
    # only genuine edits differ and untouched fields are never rewritten.
    current_fields = _bp_field_map(_to_bp_entry(_to_bib_entry(bp_entry)))

    deletions: set[int] = set()
    replacements: dict[int, str] = {}

    if bp_entry.entry_type.lower() != desired.entry_type.lower():
        header = re.match(r"(\s*@)(\w+)", lines[0])
        if header is None:
            return _serialize_entry(desired)
        replacements[0] = (
            header.group(1) + desired.entry_type + lines[0][header.end() :]
        )

    for key_lower, (first, last) in spans.items():
        if key_lower not in desired_fields:
            deletions.update(range(first, last + 1))
            continue

        new_value = desired_fields[key_lower]
        if new_value == current_fields.get(key_lower):
            continue

        eq_idx = lines[first].find("=")
        if eq_idx == -1:
            return _serialize_entry(desired)
        key_part = lines[first][:eq_idx].rstrip()
        comma = "," if lines[last].rstrip().endswith(",") else ""
        replacements[first] = f"{key_part} = {{{new_value}}}{comma}"
        deletions.update(range(first + 1, last + 1))

    result_lines = []
    for i, line in enumerate(lines):
        if i in deletions:
            continue
        result_lines.append(replacements.get(i, line))

    added = {k: v for k, v in desired_fields.items() if k not in spans}
    if added:
        close_idx = next(
            i
            for i in range(len(result_lines) - 1, -1, -1)
            if result_lines[i].strip() in ("}", ")")
        )

        prev_idx = close_idx - 1
        while prev_idx > 0 and not result_lines[prev_idx].strip():
            prev_idx -= 1

        # Keep the entry's trailing-comma style; a value spanning several lines
        # ends on a line without "=", so check the comma, not the "=".
        had_trailing_comma = True
        if prev_idx > 0:
            prev_trimmed = result_lines[prev_idx].rstrip()
            had_trailing_comma = prev_trimmed.endswith(",")
            if not had_trailing_comma:
                result_lines[prev_idx] = f"{prev_trimmed},"

        added_items = list(added.items())
        insert_lines = []
        for idx, (k, v) in enumerate(added_items):
            is_last = idx == len(added_items) - 1
            suffix = "," if (had_trailing_comma or not is_last) else ""
            insert_lines.append(f"{indent}{k} = {{{v}}}{suffix}")

        result_lines = (
            result_lines[:close_idx] + insert_lines + result_lines[close_idx:]
        )

    return "\n".join(result_lines)


def _bp_field_map(bp_entry: bpmodel.Entry) -> dict[str, str]:
    """Return a normalised ``{key_lower: value_str}`` map for all fields."""
    return {f.key.lower(): str(f.value) for f in bp_entry.fields}


def _entry_unchanged(block: "_SourceBlock", desired: BibEntry) -> bool:
    """Return True when *desired* is semantically identical to the original block.

    Both sides are normalised through the ``BibEntry -> bpmodel.Entry`` round-trip
    so the comparison is driven by bibtexparser field data with no hard-coded field
    list.  Custom / unknown fields stored in ``raw_fields`` are handled uniformly.
    """
    if block.parsed_entry is None or block.bp_entry is None:
        return False
    if block.bp_entry.key != desired.key:
        return False
    if block.bp_entry.entry_type.lower() != desired.entry_type.lower():
        return False
    # Normalise both sides through the same pipeline so brace-wrapping differences
    # and field-casing quirks cancel out on both sides.
    current_map = _bp_field_map(_to_bp_entry(block.parsed_entry))
    desired_map = _bp_field_map(_to_bp_entry(desired))
    return current_map == desired_map


def _serialize_entry(entry: BibEntry) -> str:
    text = entry_to_bibtex_str(entry)
    return text if text.endswith("\n") else text + "\n"


def _validate_entry_text(entry_text: str, expected_key: str) -> bool:
    """Return True if *entry_text* parses as exactly one entry with expected key."""
    try:
        text = entry_text if entry_text.endswith("\n") else entry_text + "\n"
        lib = bibtexparser.parse_string(text)
    except Exception:
        return False
    if len(lib.entries) != 1:
        return False
    return lib.entries[0].key == expected_key


def _entry_text_matches(
    entry_text: str, expected: BibEntry, strings_text: str = ""
) -> bool:
    """Return True if *entry_text* parses back to exactly *expected*.

    Stricter than :func:`_validate_entry_text`: besides the key it compares the
    entry type and every field value, so a patch that parses but carries the
    wrong data (a swallowed field, a clobbered value) is rejected.

    *strings_text* holds the file's ``@string`` definitions. *expected* was
    loaded with them resolved (``journal = jgr`` → ``J. Geophys. Res.``), so the
    patch must be parsed with them too or every macro would look like a change.
    """
    try:
        text = entry_text if entry_text.endswith("\n") else entry_text + "\n"
        lib = bibtexparser.parse_string(strings_text + text)
    except Exception:
        return False
    if len(lib.entries) != 1:
        return False
    got = lib.entries[0]
    return (
        got.key == expected.key
        and got.entry_type.lower() == expected.entry_type.lower()
        and _bp_field_map(_to_bp_entry(_to_bib_entry(got)))
        == _bp_field_map(_to_bp_entry(expected))
    )


def _detect_newline(raw_text: str) -> str:
    """Return the file's line ending: ``"\\r\\n"`` if it uses CRLF, else ``"\\n"``."""
    return "\r\n" if "\r\n" in raw_text else "\n"


def _write_text(path: Path, text: str, newline: str) -> None:
    """Write *text* (``\\n`` line endings) to *path* using *newline* endings."""
    with path.open("w", encoding="utf-8", newline=newline) as f:
        f.write(text)


def _full_rewrite(entries: list[BibEntry], path: str, newline: str = "\n") -> None:
    lib = bibtexparser.Library()
    for entry in entries:
        lib.add(_to_bp_entry(entry))
    _write_text(Path(path), bibtexparser.write_string(lib), newline)


# Identifier-like fields where an enclosing brace group is never meaningful.
# Some exporters (e.g. Web of Science) wrap *every* field as ``{{...}}``; without
# unwrapping, ``year = {{2020}}`` would load as ``{2020}`` and break sorting,
# DOI lookups and the JabRef ranking/priority fields.
_UNWRAP_FIELDS = frozenset(
    {"year", "doi", "url", "file", "ranking", "priority", "readstatus"}
)


def _strip_enclosing_group(value: str) -> str:
    """Remove one brace pair that encloses the *whole* value, if there is one.

    ``{2020}`` → ``2020``, but ``{a} and {b}`` is left alone because its first
    ``{`` closes before the end.
    """
    if not (value.startswith("{") and value.endswith("}")):
        return value
    depth = 0
    for i, ch in enumerate(value):
        escaped = i > 0 and value[i - 1] == "\\"
        if ch == "{" and not escaped:
            depth += 1
        elif ch == "}" and not escaped:
            depth -= 1
            if depth == 0 and i != len(value) - 1:
                return value
    return value[1:-1].strip() if depth == 0 else value


def _field_str(entry: bpmodel.Entry, key: str) -> str:
    """Extract string value from a bibtexparser Entry field.

    bibtexparser's ``RemoveEnclosingMiddleware`` has already removed the field's
    outer delimiter, so any braces left are part of the value (e.g. case
    protection in ``{{LiDAR}}``) and are kept for a lossless round-trip — except
    for the identifier fields in ``_UNWRAP_FIELDS``, where an enclosing group is
    unwrapped.

    Field name lookup is case-insensitive: ``AUTHOR`` and ``author`` both work.
    """
    # bibtexparser v2 preserves original casing — search case-insensitively
    f = entry.fields_dict.get(key) or entry.fields_dict.get(key.upper())
    if f is None:
        # Full case-insensitive scan as final fallback
        key_lower = key.lower()
        for k, v in entry.fields_dict.items():
            if k.lower() == key_lower:
                f = v
                break
    if f is None:
        return ""
    val = f.value
    text = (val if isinstance(val, str) else str(val)).strip()
    if key.lower() in _UNWRAP_FIELDS:
        return _strip_enclosing_group(text)
    return text


def _to_bib_entry(entry: bpmodel.Entry) -> BibEntry:
    known = {
        "title",
        "author",
        "year",
        "journal",
        "doi",
        "url",
        "abstract",
        "keywords",
        "comment",
        "ranking",
        "readstatus",
        "priority",
        "file",
    }
    raw = {}
    for k, f in entry.fields_dict.items():
        # Normalise to lowercase so raw_fields are always consistent
        k_norm = k.lower()
        if k_norm not in known:
            val = f.value
            raw[k_norm] = val if isinstance(val, str) else str(val)

    ranking_str = _field_str(entry, "ranking")  # JabRef format: rank1..rank5
    try:
        rating = (
            max(0, min(5, int(ranking_str.removeprefix("rank")))) if ranking_str else 0
        )
    except ValueError:
        rating = 0

    priority_str = _field_str(entry, "priority")  # JabRef format: prio1..prio3
    try:
        priority = (
            max(0, min(3, int(priority_str.removeprefix("prio"))))
            if priority_str
            else 0
        )
    except ValueError:
        priority = 0

    read_state = _field_str(entry, "readstatus")  # JabRef field name
    if read_state not in READ_STATES:
        read_state = ""

    return BibEntry(
        key=entry.key,
        entry_type=entry.entry_type,
        title=_field_str(entry, "title"),
        author=_field_str(entry, "author"),
        year=_field_str(entry, "year"),
        journal=_field_str(entry, "journal"),
        doi=_field_str(entry, "doi"),
        url=_field_str(entry, "url"),
        abstract=_field_str(entry, "abstract"),
        keywords=_field_str(entry, "keywords"),
        comment=_field_str(entry, "comment"),
        rating=rating,
        read_state=read_state,
        priority=priority,
        file=_field_str(entry, "file"),
        raw_fields=raw,
    )


def _to_bp_entry(entry: BibEntry) -> bpmodel.Entry:
    fields: list[bpmodel.Field] = []

    def add(key: str, value: str) -> None:
        if value:
            fields.append(bpmodel.Field(key=key, value=value))

    add("title", entry.title)
    add("author", entry.author)
    add("year", entry.year)
    add("journal", entry.journal)
    add("doi", entry.doi)
    add("url", entry.url)
    add("abstract", entry.abstract)
    add("keywords", entry.keywords)
    add("comment", entry.comment)

    if entry.rating:
        add("ranking", f"rank{entry.rating}")
    if entry.read_state:
        add("readstatus", entry.read_state)
    if entry.priority:
        add("priority", f"prio{entry.priority}")
    if entry.file:
        add("file", entry.file)

    for k, v in entry.raw_fields.items():
        if v:
            fields.append(bpmodel.Field(key=k, value=v))

    return bpmodel.Entry(key=entry.key, entry_type=entry.entry_type, fields=fields)


def entry_to_bibtex_str(entry: BibEntry) -> str:
    """Serialize a single BibEntry to a BibTeX string."""
    lib = bibtexparser.Library()
    lib.add(_to_bp_entry(entry))
    return bibtexparser.write_string(lib)


def is_serializable_entry(entry: BibEntry) -> bool:
    """Return True if *entry* serializes to BibTeX that parses back cleanly.

    Guards against writing malformed entries: the entry is rendered with
    bibtexparser and re-parsed; it must yield exactly one entry with the same
    key. Catches problems such as an unparseable cite key or field values with
    unbalanced braces before the entry ever reaches the ``.bib`` file.
    """
    try:
        text = entry_to_bibtex_str(entry)
    except Exception:
        return False
    return _validate_entry_text(text, entry.key)


def bibtex_str_to_entry(text: str) -> BibEntry:
    """Parse a BibTeX string containing a single entry back to a BibEntry.

    Raises ValueError if parsing fails or no entry is found.
    """
    lib = bibtexparser.parse_string(text)
    if not lib.entries:
        raise ValueError("No valid BibTeX entry found in the text.")
    return _to_bib_entry(lib.entries[0])


def bibtex_str_to_entries(text: str) -> list[BibEntry]:
    """Parse every entry of a BibTeX string; an empty list if there are none."""
    return [_to_bib_entry(e) for e in bibtexparser.parse_string(text).entries]


def load(path: str) -> list[BibEntry]:
    return load_library(path)[0]


def load_library(path: str) -> tuple[list[BibEntry], dict[str, int]]:
    """Parse *path* into its entries, plus the cite keys used more than once.

    When several entries share a key, bibtexparser keeps the first and turns
    the others into failed blocks, so they never reach the app (#83). Saving
    writes those blocks back unchanged, but the user can't see them: the
    second value maps each such key to how many entries use it, so the app
    can warn.
    """
    lib = bibtexparser.parse_file(path)
    duplicates: dict[str, int] = {}
    for block in lib.failed_blocks:
        # Repeated @string macros are DuplicateBlockKeyBlocks too, but they
        # hide no entry.
        if isinstance(block, bpmodel.DuplicateBlockKeyBlock) and isinstance(
            block.ignore_error_block, bpmodel.Entry
        ):
            duplicates[block.key] = duplicates.get(block.key, 1) + 1
    return [_to_bib_entry(e) for e in lib.entries], duplicates


def duplicate_keys_message(duplicates: dict[str, int]) -> str:
    """A warning for the cite keys *duplicates* (from :func:`load_library`)."""
    if len(duplicates) == 1:
        [(key, count)] = duplicates.items()
        return (
            f"{count} entries share the cite key '{key}': only the first is shown. "
            "Rename the others in the .bib file; saving keeps them unchanged."
        )
    keys = sorted(duplicates)
    shown = ", ".join(f"'{k}'" for k in keys[:5]) + (", …" if len(keys) > 5 else "")
    return (
        f"{len(keys)} cite keys are used by more than one entry ({shown}): only the "
        "first entry of each is shown. Rename the others in the .bib file; saving "
        "keeps them unchanged."
    )


def save(entries: list[BibEntry], path: str) -> None:
    path_obj = Path(path)
    try:
        # newline="" keeps "\r\n" so the file's line ending can be preserved;
        # all processing below works on "\n".
        with path_obj.open(encoding="utf-8", newline="") as f:
            raw_text = f.read()
    except OSError:
        _full_rewrite(entries, path)
        return
    newline = _detect_newline(raw_text)
    original_text = raw_text.replace("\r\n", "\n")

    try:
        source_lib = bibtexparser.parse_string(original_text)
    except Exception:
        _full_rewrite(entries, path, newline)
        return

    source_keys = [e.key for e in source_lib.entries]
    if len(source_keys) != len(set(source_keys)):
        # Duplicate keys: cannot safely patch incrementally.
        _full_rewrite(entries, path, newline)
        return

    strings_text = "".join(s.raw + "\n" for s in source_lib.strings)

    blocks = _parse_source_blocks(original_text, src_lib=source_lib)
    if not any(block.kind == "entry" for block in blocks):
        _full_rewrite(entries, path, newline)
        return

    current_by_key: dict[str, BibEntry] = {}
    for entry in entries:
        if entry.key in current_by_key:
            _full_rewrite(entries, path, newline)
            return
        current_by_key[entry.key] = entry

    output: list[str] = []
    used_keys: set[str] = set()

    def _is_blank(block: _SourceBlock) -> bool:
        return block.kind != "entry" and not block.text.strip()

    last_entry_idx = max(i for i, b in enumerate(blocks) if b.kind == "entry")
    skip_blank = False

    for i, block in enumerate(blocks):
        if block.kind != "entry" or block.key is None:
            if not (skip_blank and _is_blank(block)):
                output.append(block.text)
            skip_blank = False
            continue
        skip_blank = False

        current = current_by_key.get(block.key)
        if current is None:
            # Entry was deleted: drop the block together with one blank-line
            # separator — the one after it, or before it when it was the last
            # entry — so repeated deletes don't pile up empty lines.
            if i < last_entry_idx:
                skip_blank = True
            elif output and not output[-1].strip():
                output.pop()
            continue

        used_keys.add(block.key)
        if _entry_unchanged(block, current):
            output.append(block.text)
        else:
            if block.bp_entry is not None:
                candidate = _patch_entry_block(block.text, block.bp_entry, current)
            else:
                candidate = _serialize_entry(current)

            # Validate changed blocks before writing: the patch must parse back to
            # exactly the desired entry, otherwise serialize the entry instead.
            if not _entry_text_matches(candidate, current, strings_text):
                fallback = _serialize_entry(current)
                if not _validate_entry_text(fallback, current.key):
                    _full_rewrite(entries, path, newline)
                    return
                candidate = fallback

            output.append(candidate)

    new_entries = [entry for entry in entries if entry.key not in used_keys]
    if new_entries:
        existing = "".join(output)
        if existing and not existing.endswith("\n"):
            output.append("\n")
        if existing and not existing.endswith("\n\n"):
            output.append("\n")
        output.append(
            "\n\n".join(_serialize_entry(e).rstrip("\n") for e in new_entries)
        )
        output.append("\n")

    rewritten = "".join(output)
    if rewritten != original_text:
        _write_text(path_obj, rewritten, newline)
