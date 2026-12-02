"""The image and mask lines of a .stos file, for questions answered in Pyre's review mode.

A question that carries ``pyre`` links a .stos whose image and mask lines are http(s) URLs, or paths relative to the
.stos URL (a .stos served as it sits in its folder, e.g. on storage2's https). Pyre downloads those files next to its
local copy and opens it there; the .stos it submits (or that James drops on the page after a local save)
names the local copies. restore_urls() puts the question's lines back, role by role (the URL, or the relative path
as the question's .stos wrote it), so the answer refers to the same images as the question and the asking session can
map them to its own paths (pyre.paths), or use the .stos as is next to its original.

Line layout (nornir_imageregistration StosFile.Load): 0 control image, 1 mapped image, 2-3 unused, 4-5 image
dimensions, 6 transform, then optionally 'two_user_supplied_masks:' with 8 control mask and 9 mapped mask.
"""
from __future__ import annotations

import posixpath
import re
from urllib.parse import quote, unquote, urljoin, urlsplit

ROLES = ("control image", "mapped image", None, None, None, None, None, None, "control mask", "mapped mask")
URL_RE = re.compile(r"^https?://", re.IGNORECASE)
ABSOLUTE_PATH_RE = re.compile(r"^([A-Za-z]:|[\\/]{2})")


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


def resolve(line: str, base_url: str | None) -> str:
    """The URL an image or mask line names: itself, or a relative path resolved against the .stos URL (as Pyre does)."""
    if URL_RE.match(line):
        return line
    if base_url is None or not line or ABSOLUTE_PATH_RE.match(line):
        raise StosError(f"names an image by a path that is not under the .stos URL: {line[:200]}")
    return urljoin(base_url, quote(line.replace("\\", "/")))


def url_lines(text: str, base_url: str | None = None) -> dict[str, tuple[str, str]]:
    """Role -> (URL, the line as written) of a question's .stos. Each image and mask line is an http(s) URL, or a path
    relative to *base_url* (the .stos URL; a blob .stos has none)."""
    lines = text.splitlines()
    out = {}
    for i in path_line_indexes(lines):
        value = lines[i].strip()
        try:
            out[ROLES[i]] = (resolve(value, base_url), value)
        except StosError as e:
            raise StosError(f"the question's .stos {ROLES[i]} {e}") from e
    return out


def restore_urls(submitted: str, original: str, base_url: str | None = None) -> str:
    """The submitted .stos with each image and mask line set back to the question's line for that role.

    A line may already be that URL (Pyre restores them itself) or a path whose file name ends with the URL's file
    name (Pyre names each download after its URL, sometimes with a prefix). Anything else means a different image
    was opened, and the .stos is refused.
    """
    urls = url_lines(original, base_url)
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
        value, (url, written) = lines[i].strip(), urls[ROLES[i]]
        if value not in (url, written) and (URL_RE.match(value) or not value
                                            or not _basename(value).endswith(_basename(url))):
            raise StosError(f"the {ROLES[i]} is {value[:200]}, not the question's {url}")
        lines[i] = written
    return "\n".join(lines) + "\n"
