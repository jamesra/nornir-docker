"""Static review sets from before the question service (build_questions.py v1 + publish_set.py).

Kept so the links already sent keep working: GET /<set path>/..., GET/POST /_review/answers, PUT /_review/sets/....
New questions go through the question API instead; remove this module once no v1 set is in use.

Layout under the data folder:
  sets/<set path>/      index.html, review.js, review.css, questions.json, images
  answers/<set path>/   answers.json (replaced atomically on each save) and answers.log.jsonl (every save)
<set path> is 2+ segments of [A-Za-z0-9_.-], e.g. MosaicRecovery/RC2/11/2026-12-01-placement.
"""
from __future__ import annotations

import datetime
import io
import json
import mimetypes
import os
import re
import shutil
import threading
import zipfile

SEGMENT = r"[A-Za-z0-9_\-][A-Za-z0-9_.\-]*"
SET_RE = re.compile(rf"^{SEGMENT}(/{SEGMENT})+$")
FILE_RE = re.compile(r"^[A-Za-z0-9_.\-]+\.(html|js|css|json|jpg|jpeg|png|gif)$")
MAX_BODY = 256 * 1024
MAX_SET_ZIP = 512 * 1024 * 1024
MAX_LOG = 5 * 1024 * 1024
ANSWER_KEYS = {"type", "at", "answer", "offset", "note"}
DATA = "/data"  # set by review_service.main
_lock = threading.Lock()


class BadRequest(Exception):
    """The request names no valid question set or carries invalid data."""


def now() -> str:
    """UTC time stamp."""
    return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def check_set_path(set_path: object) -> str:
    """Return set_path when it is a safe relative path of 2+ segments, else raise BadRequest."""
    if not isinstance(set_path, str) or not SET_RE.match(set_path) or ".." in set_path.split("/"):
        raise BadRequest("bad set path")
    return set_path


def set_dir(set_path: str) -> str:
    """Folder holding the set's pages."""
    return os.path.join(DATA, "sets", *set_path.split("/"))


def answers_dir(set_path: str) -> str:
    """Folder holding the set's answers."""
    return os.path.join(DATA, "answers", *set_path.split("/"))


def question_ids(set_path: str) -> set[str]:
    """Question ids of an existing set, or raise BadRequest."""
    try:
        with open(os.path.join(set_dir(set_path), "questions.json"), encoding="utf-8") as f:
            return {str(q["id"]) for q in json.load(f)["questions"]}
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise BadRequest("no question set there") from e


def check_answers(answers: object, ids: set[str]) -> dict:
    """Return answers when every entry names a known question and has the expected small fields."""
    if not isinstance(answers, dict):
        raise BadRequest("answers must be an object")
    for qid, a in answers.items():
        if qid not in ids:
            raise BadRequest(f"unknown question {qid[:40]}")
        if not isinstance(a, dict) or not set(a) <= ANSWER_KEYS:
            raise BadRequest(f"bad answer for {qid}")
        if not isinstance(a.get("answer"), str) or len(a["answer"]) > 100:
            raise BadRequest(f"bad answer for {qid}")
        if "note" in a and (not isinstance(a["note"], str) or len(a["note"]) > 2000):
            raise BadRequest(f"bad note for {qid}")
        if "offset" in a and not (isinstance(a["offset"], list) and len(a["offset"]) == 2
                                  and all(isinstance(v, (int, float)) for v in a["offset"])):
            raise BadRequest(f"bad offset for {qid}")
    return answers


def save_answers(set_path: str, answers: dict, client: str) -> None:
    """Replace answers.json and append the save to answers.log.jsonl."""
    folder = answers_dir(set_path)
    stamp = now()
    with _lock:
        os.makedirs(folder, exist_ok=True)
        tmp = os.path.join(folder, "answers.json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"set": set_path, "saved": stamp, "answers": answers}, f, indent=1)
        os.replace(tmp, os.path.join(folder, "answers.json"))
        log = os.path.join(folder, "answers.log.jsonl")
        if not os.path.exists(log) or os.path.getsize(log) < MAX_LOG:
            with open(log, "a", encoding="utf-8") as f:
                f.write(json.dumps({"at": stamp, "client": client, "answers": answers}) + "\n")


def install_set(set_path: str, body: bytes) -> int:
    """Unpack a zipped set folder into sets/<set path>; return the file count."""
    if os.path.exists(os.path.join(answers_dir(set_path), "answers.json")):
        raise BadRequest("this set already has answers; publish under a new set path")
    try:
        archive = zipfile.ZipFile(io.BytesIO(body))
    except zipfile.BadZipFile as e:
        raise BadRequest("body is not a zip") from e
    names = archive.namelist()
    if "questions.json" not in names or "index.html" not in names:
        raise BadRequest("zip lacks questions.json or index.html")
    for name in names:
        if not FILE_RE.match(name):
            raise BadRequest(f"unexpected file {name[:60]}")
    try:
        doc = json.loads(archive.read("questions.json"))
        if not isinstance(doc["questions"], list):
            raise TypeError("questions is not a list")
    except (ValueError, KeyError, TypeError) as e:
        raise BadRequest("questions.json is not a question set") from e
    target = set_dir(set_path)
    tmp = target + ".uploading"
    with _lock:
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp)
        for name in names:
            with open(os.path.join(tmp, name), "wb") as f:
                f.write(archive.read(name))
        if os.path.exists(target):
            shutil.rmtree(target)
        os.replace(tmp, target)
    return len(names)


def list_sets() -> list[tuple[str, str, int, int]]:
    """(set path, title, questions, answered) for every set, newest folders first."""
    root = os.path.join(DATA, "sets")
    found = []
    for folder, _dirs, files in os.walk(root):
        if "questions.json" not in files:
            continue
        rel = os.path.relpath(folder, root).replace(os.sep, "/")
        try:
            with open(os.path.join(folder, "questions.json"), encoding="utf-8") as f:
                doc = json.load(f)
            title, n = str(doc.get("title", rel)), len(doc["questions"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        answered = 0
        try:
            with open(os.path.join(answers_dir(rel), "answers.json"), encoding="utf-8") as f:
                answered = len(json.load(f)["answers"])
        except (OSError, ValueError, KeyError):
            pass
        found.append((rel, title, n, answered, os.path.getmtime(folder)))
    found.sort(key=lambda s: -s[4])
    return [s[:4] for s in found]


def static_file(path: str) -> tuple[int, bytes, str, str | None]:
    """(status, body, content type, redirect location) for GET of a set file; raise BadRequest('not found')."""
    parts = [p for p in path.split("/") if p]
    if ".." in parts:
        raise BadRequest("not found")
    whole = "/".join(parts)
    if not path.endswith("/") and SET_RE.match(whole) and os.path.isfile(os.path.join(set_dir(whole), "index.html")):
        return 301, b"", "text/plain", path + "/"
    if path.endswith("/"):
        parts.append("index.html")
    set_path, name = "/".join(parts[:-1]), parts[-1] if parts else ""
    if not SET_RE.match(set_path) or not FILE_RE.match(name):
        raise BadRequest("not found")
    try:
        with open(os.path.join(set_dir(set_path), name), "rb") as f:
            data = f.read()
    except OSError as e:
        raise BadRequest("not found") from e
    return 200, data, mimetypes.guess_type(name)[0] or "application/octet-stream", None


def get_answers(set_path: str) -> dict:
    """Saved answers of a set ({"answers": {}} before the first save)."""
    question_ids(check_set_path(set_path))
    try:
        with open(os.path.join(answers_dir(set_path), "answers.json"), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"set": set_path, "answers": {}}


def post_answers(body: object, client: str) -> dict:
    """Save the page's answers for a set."""
    if not isinstance(body, dict):
        raise BadRequest("body must be an object")
    set_path = check_set_path(body.get("set"))
    answers = check_answers(body.get("answers"), question_ids(set_path))
    save_answers(set_path, answers, client)
    return {"saved": len(answers)}
