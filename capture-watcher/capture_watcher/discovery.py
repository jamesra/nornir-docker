"""Find capture folders: under each drop root, lab/person folders, then up to 3 levels down, a ``<name>.idoc``."""

import logging
import os
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

# Folder levels below a lab/person folder searched for a ``<name>.idoc``.
# PROVISIONAL: no recorded source; settle from the deepest capture folder in the drop roots.
MAX_DEPTH = 3


@dataclass(frozen=True)
class Found:
    """A capture folder found on disk."""

    id: str
    path: Path
    idoc: Path


def capture_id(root: Path, folder: Path) -> str:
    """The drop-root-relative path of the capture folder with ``/`` → ``__``."""
    return "__".join(folder.relative_to(root).parts)


def _pick_idoc(folder: Path, idocs: list[str]) -> Path:
    """Prefer ``<folder name>.idoc``; else the first by name."""
    preferred = f"{folder.name}.idoc".lower()
    for name in idocs:
        if name.lower() == preferred:
            return folder / name
    return folder / min(idocs)


def _walk(root: Path, folder: Path, depth: int, out: list[Found]) -> None:
    try:
        entries = list(os.scandir(folder))
    except OSError as e:
        log.warning("cannot list %s: %s", folder, e)
        return
    idocs = [e.name for e in entries if e.name.lower().endswith(".idoc") and e.is_file()]
    if idocs:
        out.append(Found(capture_id(root, folder), folder, _pick_idoc(folder, idocs)))
        return  # a capture folder is not searched further
    if depth >= MAX_DEPTH:
        return
    for e in sorted(entries, key=lambda x: x.name):
        if e.is_dir() and not e.name.startswith("."):
            _walk(root, Path(e.path), depth + 1, out)


def discover(drop_roots: list[str]) -> list[Found]:
    """Every capture folder under the drop roots (lab/person folder = depth 0, captures at depth 0-3)."""
    out: list[Found] = []
    for root_s in drop_roots:
        root = Path(root_s)
        if not root.is_dir():
            log.warning("drop root %s is not a folder", root)
            continue
        for lab in sorted(os.scandir(root), key=lambda x: x.name):
            if lab.is_dir() and not lab.name.startswith("."):
                _walk(root, Path(lab.path), 0, out)
    return out
