"""The operator's metadata beside the ``.idoc``: ``<name>.json``, else ``<name>.txt`` ("Key: value" lines)."""

import json
from pathlib import Path
from typing import Any

INVESTIGATOR_KEY = "Investigator"
BLOCK_KEY = "Block"


def parse_txt(text: str) -> dict[str, str]:
    """Parse "Key: value" lines; lines without a colon are skipped."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        if key:
            out[key] = value.strip()
    return out


def read_metadata(capture_dir: Path, name: str) -> tuple[dict[str, Any], str | None]:
    """Return ``(fields, source file name)`` for a capture; ``({}, None)`` when there is no usable file."""
    json_path = capture_dir / f"{name}.json"
    if json_path.is_file():
        try:
            data = json.loads(json_path.read_text(encoding="utf-8-sig", errors="replace"))
            if isinstance(data, dict):
                return data, json_path.name
        except ValueError:
            pass
    txt_path = capture_dir / f"{name}.txt"
    if txt_path.is_file():
        return parse_txt(txt_path.read_text(encoding="utf-8-sig", errors="replace")), txt_path.name
    return {}, None


def block_number(metadata: dict[str, Any]) -> int | None:
    """The ``Block`` field as a positive integer, else ``None``. James: the section number is the block number."""
    for key, value in metadata.items():
        if key.strip().lower() == BLOCK_KEY.lower() and value is not None:
            try:
                n = int(str(value).strip())
            except ValueError:
                return None
            return n if n > 0 else None
    return None


def investigator(metadata: dict[str, Any]) -> str:
    """The ``Investigator`` field (key matched case-insensitively), trimmed; empty when absent."""
    for key, value in metadata.items():
        if key.strip().lower() == INVESTIGATOR_KEY.lower() and value is not None:
            return str(value).strip()
    return ""
