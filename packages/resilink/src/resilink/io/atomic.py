"""Atomic publication of a directory written aside (releases, run results).

Both are written to a temporary sibling and renamed into place, so a reader never sees half a release or half a run.
On Windows the rename can fail for a moment with "Access is denied" when another process (an antivirus scan, the
search indexer) still holds a file just written; giving up then would throw away a release build or a campaign of
record at its very last step. The rename is therefore retried for a few seconds before the error is raised.
"""

from __future__ import annotations

import time
from pathlib import Path

RENAME_ATTEMPTS = 8
FIRST_WAIT_S = 0.05  # doubled after each failure: about 6 s in all


def rename_dir(src: Path, dst: Path, attempts: int = RENAME_ATTEMPTS, first_wait_s: float = FIRST_WAIT_S) -> None:
    """Rename ``src`` to ``dst``, retrying a transient PermissionError (Windows sharing violation)."""
    for i in range(attempts):
        try:
            src.rename(dst)
            return
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(first_wait_s * 2**i)
