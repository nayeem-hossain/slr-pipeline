"""
io.py -- atomic file writes for decision-bearing artifacts.

Measured failure (RQ3 fault runs, 2026-12-12): killing screening-sheet
regeneration mid-write at 94,178-record scale truncated screening.csv to
0 bytes and destroyed every recorded decision, because the sheet was
rewritten in place. state.json already had temp-file-plus-rename
protection; the screening sheet, the file that actually holds the human
record, did not.

Every write here goes to a temp file in the same directory, is flushed
and fsynced, then os.replace() swaps it in atomically on NTFS and POSIX:
a crash leaves either the old file or the new one, never a torn one.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path


def _atomic_write(path, write_fn) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".",
                               suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            write_fn(f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        # BaseException, not Exception: a KeyboardInterrupt here must still
        # clean up the temp file rather than litter the run directory.
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_csv(df, path, **kwargs) -> None:
    """df.to_csv(path) with crash safety. Defaults match the codebase:
    index=False, utf-8."""
    kwargs.setdefault("index", False)
    kwargs.setdefault("encoding", "utf-8")
    # to_csv writes to the open handle; encoding is already set on it.
    kwargs.pop("encoding")
    _atomic_write(path, lambda f: df.to_csv(f, **kwargs))


def atomic_write_text(path, text: str) -> None:
    _atomic_write(path, lambda f: f.write(text))


def atomic_write_json(path, payload) -> None:
    _atomic_write(path, lambda f: json.dump(payload, f, indent=2))
