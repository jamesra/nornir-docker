"""Volume paths and URLs, organization name matching, and the next free section number."""

import posixpath
import re
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlsplit

VIKING_XML_NAME = "Mosaic.VikingXML"
VOLUME_DATA_NAME = "VolumeData.xml"
_LAB_SUFFIX = " lab"


def normalize_org_name(name: str) -> str:
    """Lower-case, trimmed, with one trailing " Lab" removed: "X" and "X Lab" compare equal."""
    n = " ".join(name.split()).lower()
    if n.endswith(_LAB_SUFFIX) and len(n) > len(_LAB_SUFFIX):
        n = n[: -len(_LAB_SUFFIX)].rstrip()
    return n


def lab_folder_name(name: str) -> str:
    """The folder for a new lab's volume: the name without a trailing " Lab", unsafe characters as ``_``."""
    n = " ".join(name.split())
    if n.lower().endswith(_LAB_SUFFIX) and len(n) > len(_LAB_SUFFIX):
        n = n[: -len(_LAB_SUFFIX)].rstrip()
    return safe_folder_name(n)


def safe_folder_name(name: str) -> str:
    """Keep letters, digits, ``.``, ``_`` and ``-``; anything else becomes ``_``. Empty for ``.``/``..``."""
    n = re.sub(r"[^A-Za-z0-9._-]", "_", name.strip())
    return "" if n.strip(".") == "" else n


def _host_regex(url_pattern: str) -> re.Pattern[str]:
    host = urlsplit(url_pattern.replace("{N}", "0")).hostname or ""
    escaped = re.escape(host).replace("0", "(?P<N>\\d+)", 1) if "{N}" in url_pattern else re.escape(host)
    return re.compile(f"^{escaped}$", re.IGNORECASE)


def storage_of_url(url: str, url_pattern: str) -> int | None:
    """The storage number N of a ``https://storageN...`` URL, or ``None`` when the host doesn't match."""
    m = _host_regex(url_pattern).match(urlsplit(url).hostname or "")
    if not m or "N" not in m.groupdict():
        return None
    return int(m.group("N"))


def dir_from_url(url: str, url_pattern: str, mount_pattern: str) -> str | None:
    """``https://storageN.<domain>/<rel>/X.VikingXML`` → ``<mount N>/<rel>/``; ``None`` if the URL doesn't fit."""
    n = storage_of_url(url, url_pattern)
    if n is None:
        return None
    rel = posixpath.dirname(unquote(urlsplit(url).path)).strip("/")
    if not rel or ".." in rel.split("/"):
        return None
    return f"{mount_pattern.format(N=n).rstrip('/')}/{rel}/"


def new_volume_paths(folder: str, storage: int, url_pattern: str, mount_pattern: str) -> tuple[str, str]:
    """Return ``(dir, VikingXML url)`` for a new volume folder on storage N."""
    vol_dir = f"{mount_pattern.format(N=storage).rstrip('/')}/{folder}/"
    url = f"{url_pattern.format(N=storage).rstrip('/')}/{quote(folder)}/{VIKING_XML_NAME}"
    return vol_dir, url


def default_storage(volumes: list[dict[str, Any]], url_pattern: str, url_key: str, fallback: int) -> int:
    """The storage number most used by an organization's volumes, else ``fallback`` (storage2 by default)."""
    counts = Counter(n for v in volumes if (n := storage_of_url(str(v.get(url_key) or ""), url_pattern)) is not None)
    return counts.most_common(1)[0][0] if counts else fallback


def norm_dir(path: str) -> str:
    """A volume dir without trailing slashes, for comparisons."""
    return path.replace("\\", "/").rstrip("/")


def used_sections_in_volume(vol_dir: str) -> set[int]:
    """Every ``Number`` attribute of ``Section`` elements in ``<vol_dir>/VolumeData.xml`` (empty if no file)."""
    path = Path(vol_dir) / VOLUME_DATA_NAME
    used: set[int] = set()
    if not path.is_file():
        return used
    for _event, elem in ET.iterparse(path, events=("start",)):
        if elem.tag.rsplit("}", 1)[-1] == "Section":
            try:
                used.add(int(str(elem.get("Number", "")).strip()))
            except ValueError:
                continue
    return used
