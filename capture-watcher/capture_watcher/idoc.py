"""A minimal SerialEM ``.idoc`` reader: the file names in its ``[Image = <file>]`` sections."""

import re
from pathlib import Path

_IMAGE_RE = re.compile(r"^\s*\[\s*Image\s*=\s*(.+?)\s*\]\s*$", re.IGNORECASE)


def parse_image_names(text: str) -> list[str]:
    """Return the image file names listed in idoc text, in order, without duplicates.

    Backslashes are turned into ``/`` so a name written on Windows resolves on Linux.
    """
    names: list[str] = []
    seen: set[str] = set()
    for line in text.splitlines():
        m = _IMAGE_RE.match(line)
        if not m:
            continue
        name = m.group(1).replace("\\", "/")
        if name not in seen:
            seen.add(name)
            names.append(name)
    return names


def read_image_names(idoc_path: Path) -> list[str]:
    """Read an idoc file (any encoding SerialEM writes; undecodable bytes are replaced)."""
    return parse_image_names(idoc_path.read_text(encoding="utf-8", errors="replace"))
