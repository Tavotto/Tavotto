"""Short-lived test installations and venvs whose files are read by real Windows children."""

import shutil
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def python_tree(prefix: str) -> Iterator[Path]:
    """Only retry Windows sharing/lock violations on the tree we just created."""
    folder = Path(tempfile.mkdtemp(prefix=prefix)).resolve()
    try:
        yield folder
    finally:
        # An exited child can leave many freshly read files briefly locked on WinLab.
        # Budget 2.75 s total for the whole tree, never reset the budget per file.
        retries = 10
        for attempt in range(retries + 1):
            try:
                shutil.rmtree(folder)
                break
            except PermissionError as exc:
                if getattr(exc, "winerror", None) not in (32, 33) or attempt == retries:
                    raise
                time.sleep(0.05 * (attempt + 1))
