"""Writing a file that another program may be reading at the same moment."""

import json
import time
from pathlib import Path

TRIES, WAIT_SECONDS = 5, 0.05


def replace_text(path: Path, text: str) -> None:
    """Write the whole file at once, so that a reader never sees a half of it.

    Windows refuses this while a reader has the file open. The chart and Zone desk read for a moment
    only, so it is tried again before it fails.
    """
    partial = path.with_suffix(".part")
    partial.write_text(text, encoding="utf-8")
    for left in range(TRIES - 1, -1, -1):
        try:
            partial.replace(path)
            return
        except PermissionError:
            if not left:
                raise
            time.sleep(WAIT_SECONDS)


def read_json(path: Path) -> dict:
    """The file's content, or an empty dict if it is missing or unreadable."""
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}
