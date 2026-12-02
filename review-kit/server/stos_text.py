"""The image and mask lines of a .stos file, for questions answered in Pyre's review mode.

A question that carries ``pyre`` links a .stos whose image and mask lines are http(s) URLs. Pyre downloads those files
next to its local copy and opens it there; the .stos it submits (or that James drops on the page after a local save)
names the local copies. restore_urls() puts the question's URLs back, role by role, so the answer refers to the same
images as the question and the asking session can map them to its own paths (pyre.paths).

Line layout (nornir_imageregistration StosFile.Load): 0 control image, 1 mapped image, 2-3 unused, 4-5 image
dimensions, 6 transform, then optionally 'two_user_supplied_masks:' with 8 control mask and 9 mapped mask.
"""
from __future__ import annotations

import posixpath
import re
from urllib.parse import unquote, urlsplit

ROLES = ("control image", "mapped image", None, None, None, None, None, None, "control mask", "mapped mask")
URL_RE = re.compile(r"^https?://", re.IGNORECASE)


class StosError(ValueError):
    """The text is not a .stos the question can take."""


def path_line_indexes(lines: list[str]) -> list[int]:
    """Indexes of the image and mask lines, as StosFile.Load reads them."""
    if len(lines) < 7:
        raise StosError("not a .stos file (fewer than 7 lines)")
    out = [0, 1]
    if len(lines) > 9 and lines[7].strip() == "two_user_supplied_masks:":
        out += [8, 9]
    elif len(lines) > 8:
        out += [8] + ([9] if len(lines) > 9 else [])
    return out


def _basename(path: str) -> str:
    """Last part of a Windows or POSIX path, or of a URL's path (percent-decoded)."""
    if URL_RE.match(path):
        return unquote(posixpath.basename(urlsplit(path).path))
    return re.split(r"[\\/]", path)[-1]


def url_lines(text: str) -> dict[str, str]:
    """Role -> URL of a question's .stos; every image and mask line must be an http(s) URL."""
    lines = text.splitlines()
    out = {}
    for i in path_line_indexes(lines):
        value = lines[i].strip()
        if not URL_RE.match(value):
            raise StosError(f"the question's .stos names its {ROLES[i]} by a path, not an http(s) URL: {value[:200]}")
        out[ROLES[i]] = value
    return out


def restore_urls(submitted: str, original: str) -> str:
    """The submitted .stos with each image and mask line set back to the question's URL for that role.

    A line may already be that URL (Pyre restores them itself) or a path whose file name ends with the URL's file
    name (Pyre names each download after its URL, sometimes with a prefix). Anything else means a different image
    was opened, and the .stos is refused.
    """
    urls = url_lines(original)
    lines = submitted.splitlines()
    indexes = path_line_indexes(lines)
    roles = [ROLES[i] for i in indexes]
    if sorted(roles) != sorted(urls):
        raise StosError(f"the .stos has {', '.join(roles)}, the question's has {', '.join(urls)}")
    try:
        for i in (4, 5):
            if len([float(x) for x in lines[i].split()]) not in (2, 4):
                raise ValueError
    except ValueError as e:
        raise StosError("lines 5 and 6 must be the image dimensions") from e
    if not lines[6].strip():
        raise StosError("line 7 (the transform) is empty")
    for i in indexes:
        value, url = lines[i].strip(), urls[ROLES[i]]
        if value == url:
            continue
        if URL_RE.match(value) or not value or not _basename(value).endswith(_basename(url)):
            raise StosError(f"the {ROLES[i]} is {value[:200]}, not the question's {url}")
        lines[i] = url
    return "\n".join(lines) + "\n"
