"""Notice when a file is changed by another program.

The TUI keeps the .bib file in memory, and saving patches the file on disk
from that copy, so changes made meanwhile by the CLI, an AI agent, an editor
or ``git pull`` would be lost (#92). :class:`DiskState` remembers what the
file looked like when it was last read or written.
"""

import hashlib
import os
from dataclasses import dataclass


def _digest(path: str) -> str | None:
    try:
        with open(path, "rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()
    except OSError:
        return None


def _stat(path: str) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


@dataclass
class DiskState:
    """A file's content as last read or written by us.

    The cheap ``stat`` is compared first; the content hash decides only when
    it differs, so a ``touch`` or a checkout that leaves the bytes as they
    were doesn't count as a change.
    """

    path: str
    stat: tuple[int, int] | None = None
    digest: str | None = None

    @classmethod
    def of(cls, path: str) -> "DiskState":
        return cls(path, _stat(path), _digest(path))

    def changed(self) -> bool:
        """Whether the file's content now differs from this snapshot."""
        stat = _stat(self.path)
        if stat == self.stat:
            return False
        digest = _digest(self.path)
        if digest == self.digest:
            # Same bytes, new timestamp: remember it, so the next check is
            # cheap again.
            self.stat = stat
            return False
        return True
