"""Question store of the review service: SQLite tables, the type registry, validation, answers, cleanup.

Nothing here knows a volume, transform kind or question type: types are files in <schema>/types/<type>.json and
volumes and projects are rows that agents create. See nornir-docker/review-kit/README.md for the formats.
"""
from __future__ import annotations

import contextlib
import datetime
import glob
import hashlib
import json
import os
import queue
import re
import sqlite3
import threading
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from typing import Any
from urllib.parse import urlsplit

from minischema import SchemaError, validate
from stos_text import StosError, restore_urls, url_lines

KEEP_ANSWERED_DAYS = 7
BLOB_RE = re.compile(r"^[0-9a-f]{64}\.[a-z0-9]{1,5}$")
EXT_BY_TYPE = {"image/jpeg": "jpg", "image/png": "png", "image/gif": "gif", "image/webp": "webp",
               "image/svg+xml": "svg", "application/pdf": "pdf", "text/plain": "txt", "application/json": "json",
               "image/tiff": "tif", "application/x-stos": "stos"}
BLOB_FILTER_RE = re.compile(r"(?:^|[/_])Blob(?:[/_.]|$)")  # the Blob filter's folder or file name (TEM_Blob, /Blob/)
BLOB_URL_RE = re.compile(r"/blobs/([0-9a-f]{64}\.[a-z0-9]{1,5})(?:/[^/]*)?$")
MAX_STOS = 16 * 1024 * 1024
# The answer a question with "pyre" takes from Pyre's Submit to Review or a .stos dropped on its page.
REGISTERED = {"value": "registered", "label": "Registered in Pyre",
              "data": {"type": "object", "required": ["stos"], "properties": {"stos": {"type": "string"}}}}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS volumes (name TEXT PRIMARY KEY, title TEXT, description TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS projects (name TEXT PRIMARY KEY, volume TEXT, title TEXT, goal TEXT, status TEXT,
    updated TEXT);
CREATE TABLE IF NOT EXISTS questions (id INTEGER PRIMARY KEY AUTOINCREMENT, type TEXT NOT NULL, project TEXT NOT NULL,
    volume TEXT NOT NULL, transform_kind TEXT, transform_name TEXT, batch TEXT, owner TEXT, dispatcher_item INTEGER,
    parent INTEGER, status TEXT NOT NULL, released INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL,
    changed TEXT NOT NULL, doc TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS question_sections (qid INTEGER NOT NULL, section INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS question_blobs (qid INTEGER NOT NULL, blob TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS answers (id INTEGER PRIMARY KEY AUTOINCREMENT, qid INTEGER NOT NULL, answer TEXT NOT NULL,
    data TEXT, note TEXT, by_ TEXT, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS relay_batches (batch TEXT PRIMARY KEY, stamp TEXT, imported TEXT, ids TEXT, error TEXT,
    withdraw_stamp TEXT, answers_written INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_q_status ON questions(status, volume, project);
CREATE INDEX IF NOT EXISTS ix_qs ON question_sections(section, qid);
CREATE INDEX IF NOT EXISTS ix_qb ON question_blobs(blob);
CREATE INDEX IF NOT EXISTS ix_a_qid ON answers(qid);
"""



TILE_ITEM_RE = re.compile(r"^tile (\d+)$")


def feed_match(q: dict, key: str, value: Any) -> bool:
    """Whether a question passes one /api/answers filter (the filters of find())."""
    subject = q["subject"]
    if key == "volume":
        return subject["volume"] == str(value)
    if key == "section":
        return int(value) in (subject.get("sections") or [])
    if key in ("transform_kind", "transform_name"):
        return str((subject.get("transform") or {}).get(key.split("_")[1])) == str(value)
    return str(q.get(key)) == str(value)


def tile_items(q: dict) -> set[str]:
    """The "tile N" items of a question's subject (normalized to "tile N")."""
    out = set()
    for item in (q.get("subject") or {}).get("items") or []:
        m = TILE_ITEM_RE.match(str(item).strip())
        if m:
            out.add(f"tile {int(m.group(1))}")
    return out


def superseded_ids(q: dict) -> list[str]:
    """The question ids a question names in supersedes (one id or a list)."""
    s = q.get("supersedes")
    return [] if s is None else [s] if isinstance(s, str) else list(s)

class Invalid(ValueError):
    """The request breaks the formats or refers to something that does not exist; the message says what."""


class NotFound(LookupError):
    """No such question, volume, project or type."""


def utcnow() -> datetime.datetime:
    """Current UTC time (patched by tests)."""
    return datetime.datetime.now(datetime.UTC)


def stamp(t: datetime.datetime | None = None) -> str:
    """ISO UTC time stamp to the second."""
    return (t or utcnow()).strftime("%Y-%m-%dT%H:%M:%SZ")


def qid_text(n: int) -> str:
    """Public question id for a row id."""
    return f"q{n:06d}"


def qid_int(text: object) -> int:
    """Row id for a public question id, or raise NotFound."""
    if not isinstance(text, str) or not re.fullmatch(r"q[0-9]{6,}", text):
        raise NotFound(f"no question {str(text)[:20]}")
    return int(text[1:])


def walk_strings(value: Any, key: str) -> Iterable[str]:
    """Every string stored under `key` anywhere inside value."""
    if isinstance(value, dict):
        for k, v in value.items():
            if k == key and isinstance(v, str):
                yield v
            else:
                yield from walk_strings(v, key)
    elif isinstance(value, list):
        for v in value:
            yield from walk_strings(v, key)


class TypeRegistry:
    """Question types read from <schema dir>/types/*.json, re-read when the files change."""
    _dir: str
    _web: str
    _stamp: tuple
    _types: dict[str, dict]

    def __init__(self, schema_dir: str, web_dir: str) -> None:
        self._dir = os.path.join(schema_dir, "types")
        self._web = web_dir
        self._stamp = ()
        self._types = {}

    def all(self) -> dict[str, dict]:
        """Every registered type by name, each with "has_view" (a web/types/<type>.js module exists)."""
        files = sorted(glob.glob(os.path.join(self._dir, "*.json")))
        key = tuple((f, os.path.getmtime(f)) for f in files)
        if key != self._stamp:
            types = {}
            for f in files:
                with open(f, encoding="utf-8") as fh:
                    t = json.load(fh)
                name = os.path.splitext(os.path.basename(f))[0]
                if t.get("type") != name:
                    raise RuntimeError(f"{f}: 'type' must be {name}")
                types[name] = t
            self._types, self._stamp = types, key
        for name, t in self._types.items():
            t["has_view"] = os.path.isfile(os.path.join(self._web, "types", name + ".js"))
        return self._types

    def get(self, name: str) -> dict:
        """One type, or raise Invalid."""
        t = self.all().get(name)
        if t is None:
            raise Invalid(f"unknown question type '{name}' (GET /api/types lists them)")
        return t


def allowed_answers(qtype: dict, payload: dict, pyre: bool = False) -> dict[str, dict]:
    """Answer value -> its definition: the type's answers, options listed in the payload, and "registered" when the
    question links a .stos for Pyre."""
    out: dict[str, dict] = {"registered": REGISTERED} if pyre else {}
    field = qtype.get("answers_from_payload")
    if field:
        for opt in payload.get(field) or []:
            out[opt["value"]] = {"value": opt["value"], "label": opt.get("label", opt["value"])}
    for a in qtype.get("answers", []):
        out.setdefault(a["value"], a)
    return out


def check_link(url: str, timeout: float = 10.0) -> str | None:
    """None when url answers HEAD (or a one-byte GET) with 2xx/3xx, else the reason."""
    for method, headers in (("HEAD", {}), ("GET", {"Range": "bytes=0-0"})):
        req = urllib.request.Request(url, method=method, headers={"User-Agent": "nornir-review-kit", **headers})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                if r.status < 400:
                    return None
        except urllib.error.HTTPError as e:
            if method == "GET" or e.code not in (403, 405, 501):
                return f"HTTP {e.code}"
        except (OSError, ValueError) as e:
            return str(e)[:120]
    return "not reachable"


def copy_database(src: str, dst: str) -> int:
    """Copy an SQLite database with the backup API (consistent even while src is open); return its question count.

    Writes dst.tmp, checks it, then renames it to dst, so a failed copy never leaves a half-written dst."""
    tmp = dst + ".tmp"
    with contextlib.suppress(FileNotFoundError):
        os.remove(tmp)
    source = sqlite3.connect(src)
    try:
        target = sqlite3.connect(tmp)
        try:
            source.backup(target)
            check = target.execute("PRAGMA integrity_check").fetchone()[0]
            if check != "ok":
                raise RuntimeError(f"copy of {src} failed its integrity check: {check}")
            n = target.execute("SELECT count(*) FROM questions").fetchone()[0]
        finally:
            target.close()
    finally:
        source.close()
    os.replace(tmp, dst)
    return n


class Store:
    """All state of the review service. Thread safe: writes go through one connection under a lock; reads take a
    connection of their own from a pool, so they never queue behind the lock (WAL lets them run beside a write)."""
    data_dir: str
    db_path: str
    types: TypeRegistry
    check_links: bool
    on_answer: Callable[[dict, dict], None] | None
    _db: sqlite3.Connection
    _lock: threading.RLock
    _readers: queue.SimpleQueue

    def __init__(self, data_dir: str, schema_dir: str, web_dir: str, check_links: bool = True,
                 db_path: str | None = None) -> None:
        """db_path: the database file (default <data_dir>/review.db). It belongs on a local disk: SQLite's WAL
        shared memory does not work over a network or 9p mount (2026-12-05: every request queued behind 9p I/O)."""
        self.data_dir = data_dir
        for sub in ("blobs", "archive"):
            os.makedirs(os.path.join(data_dir, sub), exist_ok=True)
        self.types = TypeRegistry(schema_dir, web_dir)
        with open(os.path.join(schema_dir, "question.v1.json"), encoding="utf-8") as f:
            self._question_schema = json.load(f)
        with open(os.path.join(schema_dir, "answer.v1.json"), encoding="utf-8") as f:
            self._answer_schema = json.load(f)
        self.check_links = check_links
        self.on_answer = None
        self.db_path = db_path or os.path.join(data_dir, "review.db")
        self._move_legacy_db()
        self._lock = threading.RLock()
        self._readers = queue.SimpleQueue()
        self._db = self._connect()
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA_SQL)
        # applied: the owner's mark that it acted on the latest answer (JSON {by, at, note?, answer}); added 2026-12-02
        if "applied" not in {r["name"] for r in self._db.execute("PRAGMA table_info(questions)")}:
            self._db.execute("ALTER TABLE questions ADD COLUMN applied TEXT")

    def _move_legacy_db(self) -> None:
        """When the database moved off the data folder and the new file doesn't exist yet, copy the old one there and
        rename the old one to review.db.moved (kept, not deleted), so no question or answer is left behind."""
        legacy = os.path.join(self.data_dir, "review.db")
        if os.path.abspath(legacy) == os.path.abspath(self.db_path) or os.path.exists(self.db_path):
            return
        if not os.path.exists(legacy):
            return
        os.makedirs(os.path.dirname(os.path.abspath(self.db_path)), exist_ok=True)
        n = copy_database(legacy, self.db_path)
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(legacy + suffix):
                os.replace(legacy + suffix, legacy + ".moved" + suffix)
        print(f"review.db: moved {n} questions from {legacy} to {self.db_path}; the old file is {legacy}.moved",
              flush=True)

    def _connect(self) -> sqlite3.Connection:
        """A new connection to the database (rows as sqlite3.Row)."""
        con = sqlite3.connect(self.db_path, check_same_thread=False, timeout=30)
        con.row_factory = sqlite3.Row
        return con

    @contextlib.contextmanager
    def _reader(self) -> Iterator[sqlite3.Connection]:
        """A read-only connection from the pool (opened when none is free), returned to the pool afterwards."""
        try:
            con = self._readers.get_nowait()
        except queue.Empty:
            con = self._connect()
            con.execute("PRAGMA query_only=ON")
        try:
            yield con
        finally:
            self._readers.put(con)

    def close(self) -> None:
        """Close the write connection and every pooled read connection."""
        with self._lock:
            self._db.close()
            while True:
                try:
                    self._readers.get_nowait().close()
                except queue.Empty:
                    break

    def snapshot(self, path: str) -> int:
        """Copy the database to path (the backup API; reads and writes go on meanwhile); return its question count."""
        return copy_database(self.db_path, path)

    # ---- volumes and projects ------------------------------------------------------------------------------
    def _check_name(self, name: object, what: str = "name") -> None:
        """Raise Invalid unless name is a key ([A-Za-z0-9_.-], 1-80 chars)."""
        try:
            validate(name, self._question_schema["definitions"]["key"])
        except SchemaError as e:
            raise Invalid(f"bad {what} {str(name)[:40]!r}: use 1-80 of [A-Za-z0-9_.-]") from e

    def put_volume(self, name: str, body: dict) -> dict:
        """Create or update a volume's title and description."""
        self._check_name(name)
        if not isinstance(body, dict):
            raise Invalid("a volume is a JSON object")
        title, desc = body.get("title"), body.get("description")
        if not isinstance(title, str) or not title or not isinstance(desc, str) or not desc:
            raise Invalid("a volume needs 'title' and 'description'")
        with self._lock, self._db:
            self._db.execute("INSERT INTO volumes VALUES (?,?,?,?) ON CONFLICT(name) DO UPDATE SET title=excluded.title,"
                             " description=excluded.description, updated=excluded.updated",
                             (name, title, desc, stamp()))
        return {"name": name, "title": title, "description": desc}

    def put_project(self, name: str, body: dict) -> dict:
        """Create or update a project: title, goal (what answering achieves), optional volume and status."""
        self._check_name(name)
        if not isinstance(body, dict):
            raise Invalid("a project is a JSON object")
        title, goal = body.get("title"), body.get("goal")
        volume, status = body.get("volume"), body.get("status", "active")
        if not isinstance(title, str) or not title or not isinstance(goal, str) or not goal:
            raise Invalid("a project needs 'title' and 'goal' (what answering its questions achieves)")
        if volume is not None:
            self._check_name(volume, "volume")
        if status not in ("active", "done"):
            raise Invalid("status is 'active' or 'done'")
        with self._lock, self._db:
            self._db.execute("INSERT INTO projects VALUES (?,?,?,?,?,?) ON CONFLICT(name) DO UPDATE SET"
                             " volume=excluded.volume, title=excluded.title, goal=excluded.goal,"
                             " status=excluded.status, updated=excluded.updated",
                             (name, volume, title, goal, status, stamp()))
        return {"name": name, "volume": volume, "title": title, "goal": goal, "status": status}

    def volumes(self) -> dict[str, dict]:
        """Volume rows by name."""
        with self._reader() as db:
            return {r["name"]: dict(r) for r in db.execute("SELECT * FROM volumes")}

    def projects(self) -> dict[str, dict]:
        """Project rows by name."""
        with self._reader() as db:
            return {r["name"]: dict(r) for r in db.execute("SELECT * FROM projects")}

    # ---- relay batches (kept by relay.Relay) ---------------------------------------------------------------
    def relay_batch(self, name: str) -> dict | None:
        """The relay_batches row of batch name, or None when the relay has not seen it."""
        with self._lock:
            row = self._db.execute("SELECT * FROM relay_batches WHERE batch=?", (name,)).fetchone()
        return dict(row) if row else None

    def put_relay_batch(self, row: dict) -> None:
        """Insert or replace a relay_batches row (every column of the table is a key of row)."""
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO relay_batches VALUES (?,?,?,?,?,?,?)",
                             (row["batch"], row["stamp"], row["imported"], row["ids"], row["error"],
                              row["withdraw_stamp"], row["answers_written"]))

    def relay_batch_errors(self) -> list[dict]:
        """{batch, error} of every relay batch whose last import failed."""
        with self._lock:
            rows = self._db.execute("SELECT batch, error FROM relay_batches WHERE error IS NOT NULL").fetchall()
        return [dict(r) for r in rows]

    def relay_imported_batches(self) -> list[sqlite3.Row]:
        """The relay_batches rows of every imported batch (ids set)."""
        with self._lock:
            return self._db.execute("SELECT * FROM relay_batches WHERE ids IS NOT NULL").fetchall()

    # ---- blobs ---------------------------------------------------------------------------------------------
    def put_blob(self, data: bytes, content_type: str) -> str:
        """Store bytes once by content; return '<sha256>.<ext>'."""
        ext = EXT_BY_TYPE.get(content_type.split(";")[0].strip().lower())
        if ext is None:
            raise Invalid(f"unsupported blob type {content_type[:60]} (use {', '.join(EXT_BY_TYPE)})")
        if not data:
            raise Invalid("empty blob")
        name = f"{hashlib.sha256(data).hexdigest()}.{ext}"
        path = self.blob_path(name)
        if not os.path.exists(path):
            tmp = path + ".tmp"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        return name

    def blob_path(self, name: str) -> str:
        """File of a blob (name checked)."""
        if not BLOB_RE.match(name):
            raise NotFound("no such blob")
        return os.path.join(self.data_dir, "blobs", name)

    # ---- questions -----------------------------------------------------------------------------------------
    def _check_question(self, q: dict) -> dict:
        """Validate one question envelope and payload; return its payload with the type's defaults filled in."""
        if not isinstance(q, dict):
            raise Invalid("a question is a JSON object")
        try:
            validate(q, self._question_schema)
        except SchemaError as e:
            raise Invalid(str(e)) from e
        qtype = self.types.get(q["type"])
        payload = {**qtype.get("default_payload", {}), **q["payload"]}
        try:
            validate(payload, qtype["payload"], path="$.payload")
        except SchemaError as e:
            raise Invalid(str(e)) from e
        if q["type"] == "approve_images":
            # choices[i].frame ties a choice to a frame's colour (James, 2026-12-03): it must name one of the frames
            labels = {f["label"] for f in payload.get("frames", [])}
            for i, c in enumerate(payload.get("choices", [])):
                if "frame" in c and c["frame"] not in labels:
                    raise Invalid(f"$.payload.choices[{i}].frame: '{c['frame']}' is not a frame label "
                                  f"({', '.join(sorted(labels))})")
        project = self.projects().get(q["project"])
        if project is None:
            raise Invalid(f"unknown project '{q['project']}': PUT /api/projects/<name> with its title and goal first")
        if project["volume"] and project["volume"] != q["subject"]["volume"]:
            raise Invalid(f"project '{q['project']}' belongs to volume {project['volume']}, "
                          f"not {q['subject']['volume']}")
        images = q.get("images", {})
        subject = q["subject"]
        if (qtype.get("images_required_for_tiles") and not images
                and (subject.get("items") or subject.get("transform", {}).get("kind") == "mosaic")):
            # James, 2026-12-01, on a tile choice asked without images: "I need to see the tiles to decide."
            raise Invalid(f"add images: a {q['type']} question about tiles or a mosaic must show them "
                          "(for where a tile or fragment goes, use image_overlap; when the tiles underneath are "
                          "mis-merged, use layout_merge)")
        for key in walk_strings(payload, "image"):
            if key not in images:
                raise Invalid(f"payload refers to image '{key}', which is not in 'images'")
        for key, ref in images.items():
            if "blob" in ref:
                if not os.path.exists(self.blob_path(ref["blob"])):
                    raise Invalid(f"image '{key}': blob {ref['blob']} was not uploaded (POST /api/blobs)")
            elif self.check_links:
                problem = check_link(ref["url"])
                if problem:
                    raise Invalid(f"image '{key}': {ref['url']} is not reachable ({problem})")
        if "parent" in q:
            self.get_row(qid_int(q["parent"]))
        for qid in superseded_ids(q):
            self.get_row(qid_int(qid))
        if "pyre" in q:
            self._check_pyre(q["pyre"])
        blocked = q.get("blocked_by", {})
        if "question" in blocked:
            self.get_row(qid_int(blocked["question"]))
        return payload

    def _pyre_stos_text(self, pyre: dict) -> str:
        """The question's .stos (its image and mask lines are URLs)."""
        ref = pyre["stos"]
        if "blob" in ref:
            try:
                with open(self.blob_path(ref["blob"]), encoding="utf-8") as f:
                    return f.read()
            except OSError as e:
                raise Invalid(f"pyre.stos: blob {ref['blob']} was not uploaded (POST /api/blobs)") from e
        req = urllib.request.Request(ref["url"], headers={"User-Agent": "nornir-review-kit"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read(MAX_STOS).decode("utf-8")
        except (OSError, ValueError) as e:
            raise Invalid(f"pyre.stos: {ref['url']} could not be read ({str(e)[:120]})") from e

    def _check_pyre(self, pyre: dict) -> None:
        """The linked .stos must name its images and masks by URL (or relative to its own URL), and pyre.paths (when
        given) must cover the URLs."""
        self._refuse_blob_filter([pyre["stos"].get("url", ""), *(pyre.get("paths") or {}).items()])
        if "url" in pyre["stos"] and not self.check_links:
            return
        try:
            urls = url_lines(self._pyre_stos_text(pyre), pyre["stos"].get("url"))
        except StosError as e:
            raise Invalid(f"pyre.stos: {e}") from e
        self._refuse_blob_filter([u for u, _ in urls.values()])
        # James, 2026-12-02: "Lets not use blob images for manual stos registrations." The images come from the
        # volume's own web address, so the answer refers to the volume's files.
        blobs = [u for u, _ in urls.values() if BLOB_URL_RE.search(urlsplit(u).path)]
        if blobs:
            raise Invalid(f"pyre.stos names images by review-kit blob ({blobs[0]}); use the volume's web address "
                          "(about.xml or the identity server), not uploaded blobs")
        paths = pyre.get("paths")
        if paths is not None:
            missing = [u for u, _ in urls.values() if u not in paths]
            if missing:
                raise Invalid(f"pyre.paths has no local path for {', '.join(missing)}")

    @staticmethod
    def _refuse_blob_filter(names: list) -> None:
        """Refuse a manual registration on the Blob filter's images (James, 2026-12-03, q000319: Blob is not for
        manual registration unless he asks for it). Use the Leveled or Quantized images (Stos-overlay-contrast rule)."""
        for name in (n for item in names for n in (item if isinstance(item, tuple) else (item,))):
            if BLOB_FILTER_RE.search(str(name).replace("\\", "/")):
                raise Invalid(f"pyre: {name} is a Blob filter image; manual registrations use the Leveled or Quantized "
                              "images with their masks, not Blob, unless James asked for Blob")

    @staticmethod
    def _pyre_blobs(pyre: dict) -> set[str]:
        """Blobs a Pyre question uses: its .stos and any image or mask URL that is a blob of this service."""
        out = {pyre["stos"]["blob"]} if "blob" in pyre["stos"] else set()
        for url in [*(pyre.get("paths") or {}), pyre["stos"].get("url", "")]:
            m = BLOB_URL_RE.search(url)
            if m:
                out.add(m.group(1))
        return out

    def _covered(self, q: dict, before: int) -> tuple[list[int], dict[str, list[str]]]:
        """Older open questions of q's project, volume, type, owner and sections that name tiles q also names.

        RC2 (2026-12-02, q000168): James answered tile questions that a newer question about the same tiles already
        covered. An older question whose every "tile N" item is in q's items is superseded by q; one that shares only
        some is returned as an overlap for the submitter to resolve. Only questions stored before this submit
        (id < before) count, so the questions of one batch never supersede each other; a held new question
        supersedes nothing (James would see neither until it is released); and another owner's or another type's
        question is never closed behind its owner's back.
        """
        mine = tile_items(q)
        sections = q["subject"].get("sections", [])
        if not mine or not sections or q.get("blocked_by"):
            return [], {}
        rows = self._db.execute(
            "SELECT DISTINCT q.id, q.doc FROM questions q JOIN question_sections s ON s.qid = q.id WHERE q.status='open'"
            " AND q.project=? AND q.volume=? AND q.type=? AND q.owner IS ? AND q.id<?"
            f" AND s.section IN ({','.join('?' * len(sections))})",
            (q["project"], q["subject"]["volume"], q["type"], q.get("owner"), before, *sections)).fetchall()
        covered, overlaps = [], {}
        for r in rows:
            theirs = tile_items(json.loads(r["doc"]))
            if theirs and theirs <= mine:
                covered.append(r["id"])
            elif theirs & mine:
                overlaps[qid_text(r["id"])] = sorted(theirs & mine)
        return covered, overlaps

    def submit(self, questions: list[dict], report: dict | None = None) -> list[str]:
        """Validate every question, then store all of them (all or none); return their ids.

        Older open questions the new ones cover are superseded; *report* (if given) receives "superseded"
        {new id: [old ids]} and "overlaps" {new id: {old id: shared tile items}}.
        """
        if not isinstance(questions, list) or not questions:
            raise Invalid("send a question or a non-empty list of questions")
        checked = []
        for i, q in enumerate(questions):
            try:
                checked.append(self._check_question(q))
            except (Invalid, NotFound) as e:
                raise Invalid(f"question {i}: {e}") from e
        ids = []
        now = stamp()
        first = None  # the first id of this submit: only questions before it can be superseded automatically
        with self._lock, self._db:
            for q, payload in zip(questions, checked, strict=True):
                doc = {**q, "payload": payload}
                subject = q["subject"]
                transform = subject.get("transform", {})
                cur = self._db.execute(
                    "INSERT INTO questions (type, project, volume, transform_kind, transform_name, batch, owner,"
                    " dispatcher_item, parent, status, created, changed, doc) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (q["type"], q["project"], subject["volume"], transform.get("kind"), transform.get("name"),
                     q.get("batch"), q.get("owner"), q.get("dispatcher_item"),
                     qid_int(q["parent"]) if "parent" in q else None, "open", now, now, json.dumps(doc)))
                n = cur.lastrowid
                first = first or n
                for s in subject.get("sections", []):
                    self._db.execute("INSERT INTO question_sections VALUES (?,?)", (n, s))
                blobs = {ref["blob"] for ref in q.get("images", {}).values() if "blob" in ref}
                if "pyre" in q:
                    blobs |= self._pyre_blobs(q["pyre"])
                for b in sorted(blobs):
                    self._db.execute("INSERT INTO question_blobs VALUES (?,?)", (n, b))
                covered, overlaps = self._covered(q, first)
                old = sorted({qid_int(x) for x in superseded_ids(q)} | set(covered))
                # a question this one supersedes is not an overlap to resolve (RC2 515: q000577 over q000575)
                overlaps = {k: v for k, v in overlaps.items() if qid_int(k) not in old}
                for o in old:
                    self._db.execute("UPDATE questions SET status='superseded', changed=? WHERE id=? AND status='open'",
                                     (now, o))
                ids.append(qid_text(n))
                if report is not None:
                    if old:
                        report.setdefault("superseded", {})[qid_text(n)] = [qid_text(o) for o in old]
                    if overlaps:
                        report.setdefault("overlaps", {})[qid_text(n)] = overlaps
        return ids

    def get_row(self, n: int) -> sqlite3.Row:
        """Question row, or raise NotFound."""
        with self._reader() as db:
            row = db.execute("SELECT * FROM questions WHERE id=?", (n,)).fetchone()
        if row is None:
            raise NotFound(f"no question {qid_text(n)}")
        return row

    def _answers_of(self, n: int) -> list[dict]:
        """Every answer of one question, oldest first."""
        with self._reader() as db:
            rows = db.execute("SELECT * FROM answers WHERE qid=? ORDER BY id", (n,)).fetchall()
        return [self._answer_out(r) for r in rows]

    @staticmethod
    def _answer_out(r: sqlite3.Row) -> dict:
        out = {"answer": r["answer"], "at": r["at"], "by": r["by_"], "cursor": r["id"]}
        if r["data"]:
            out["data"] = json.loads(r["data"])
        if r["note"]:
            out["note"] = r["note"]
        return out

    @staticmethod
    def _blocker(row: sqlite3.Row, doc: dict) -> int | None | bool:
        """What holds a question: False (not held), True (held until released) or the id of the question it waits on
        (held while that one is open). An unparseable blocker question id holds nothing."""
        blocked = doc.get("blocked_by")
        if not blocked or row["released"]:
            return False
        if "question" in blocked:
            try:
                return qid_int(blocked["question"])
            except NotFound:
                return False
        return True

    def _views(self, db: sqlite3.Connection, rows: list[sqlite3.Row], history: bool) -> list[dict]:
        """Public views of question rows: three queries for any number of rows (answers, children, blockers)."""
        if not rows:
            return []
        ids = json.dumps([r["id"] for r in rows])
        if history:
            answer_rows = db.execute("SELECT * FROM answers WHERE qid IN (SELECT value FROM json_each(?)) ORDER BY id",
                                     (ids,)).fetchall()
        else:  # only the latest answer of each
            answer_rows = db.execute("SELECT * FROM answers WHERE id IN (SELECT max(id) FROM answers WHERE qid IN"
                                     " (SELECT value FROM json_each(?)) GROUP BY qid)", (ids,)).fetchall()
        answers: dict[int, list[dict]] = {}
        for r in answer_rows:
            answers.setdefault(r["qid"], []).append(self._answer_out(r))
        kids: dict[int, list[str]] = {}
        for r in db.execute("SELECT parent, id FROM questions WHERE parent IN (SELECT value FROM json_each(?))"
                            " ORDER BY id", (ids,)):
            kids.setdefault(r["parent"], []).append(qid_text(r["id"]))
        docs = [json.loads(r["doc"]) for r in rows]
        blockers = [self._blocker(r, d) for r, d in zip(rows, docs, strict=True)]
        waits = [b for b in blockers if not isinstance(b, bool)]
        open_blockers = {r["id"] for r in db.execute(
            "SELECT id FROM questions WHERE status='open' AND id IN (SELECT value FROM json_each(?))",
            (json.dumps(waits),))} if waits else set()
        out = []
        for row, doc, blocker in zip(rows, docs, blockers, strict=True):
            n = row["id"]
            mine = answers.get(n, [])
            held = blocker if isinstance(blocker, bool) else blocker in open_blockers
            q = {**doc, "id": qid_text(n), "status": row["status"], "held": held, "created": row["created"],
                 "changed": row["changed"], "latest": mine[-1] if mine else None, "children": kids.get(n, [])}
            if row["applied"]:
                applied = json.loads(row["applied"])
                # stale: James answered again after the owner applied, so there is something new to act on
                q["applied"] = {**applied, "stale": bool(mine) and mine[-1]["cursor"] != applied["answer"]}
            if history:
                q["answers"] = mine
            out.append(q)
        return out

    def question(self, n: int, history: bool = True) -> dict:
        """Public view of one question: its envelope plus id, status, held, answers and children."""
        with self._reader() as db:
            row = db.execute("SELECT * FROM questions WHERE id=?", (n,)).fetchone()
            if row is None:
                raise NotFound(f"no question {qid_text(n)}")
            return self._views(db, [row], history)[0]

    def find(self, volume: str | None = None, project: str | None = None, section: int | None = None,
             qtype: str | None = None, status: str | None = None, batch: str | None = None,
             owner: str | None = None, dispatcher_item: int | None = None, transform_kind: str | None = None,
             transform_name: str | None = None, held: bool | None = None) -> list[dict]:
        """Questions matching every given filter, oldest first. status 'open' excludes nothing else; held is separate."""
        sql, args = "SELECT * FROM questions WHERE 1=1", []
        for column, value in (("volume", volume), ("project", project), ("type", qtype), ("status", status),
                              ("batch", batch), ("owner", owner), ("dispatcher_item", dispatcher_item),
                              ("transform_kind", transform_kind), ("transform_name", transform_name)):
            if value is not None:
                sql += f" AND {column}=?"
                args.append(value)
        if section is not None:
            sql += " AND id IN (SELECT qid FROM question_sections WHERE section=?)"
            args.append(section)
        with self._reader() as db:
            found = self._views(db, db.execute(sql + " ORDER BY id", args).fetchall(), history=False)
        return [q for q in found if held is None or q["held"] == held]

    # ---- answers -------------------------------------------------------------------------------------------
    def answer(self, n: int, body: dict) -> dict:
        """Record an answer (latest wins); close the question unless the answer keeps it open."""
        if not isinstance(body, dict):
            raise Invalid("an answer is a JSON object")
        body = {k: v for k, v in body.items() if k not in ("schema", "question")}
        try:
            validate(body, self._answer_schema)
        except SchemaError as e:
            raise Invalid(str(e)) from e
        row = self.get_row(n)
        if row["status"] in ("withdrawn", "superseded"):
            raise Invalid(f"{qid_text(n)} was {row['status']} by the agent; it takes no answers")
        doc = json.loads(row["doc"])
        qtype = self.types.get(row["type"])
        allowed = allowed_answers(qtype, doc["payload"], "pyre" in doc)
        spec = allowed.get(body["answer"])
        if spec is None:
            raise Invalid(f"answer must be one of {sorted(allowed)}")
        note = body.get("note", "")
        if spec.get("requires_note") and not note.strip():
            raise Invalid(f"'{body['answer']}' needs a note")
        if "data" in spec:
            try:
                validate(body.get("data", {}), spec["data"], path="$.data")
            except SchemaError as e:
                raise Invalid(str(e)) from e
        now = stamp()
        status = row["status"] if spec.get("keeps_open") else "answered"
        with self._lock, self._db:
            # the status may have changed since get_row (withdrawn or superseded by the agent meanwhile)
            if not self._db.execute("UPDATE questions SET status=?, changed=? WHERE id=?"
                                    " AND status NOT IN ('withdrawn', 'superseded')", (status, now, n)).rowcount:
                raise Invalid(f"{qid_text(n)} was just withdrawn or superseded by the agent; it takes no answers")
            cur = self._db.execute("INSERT INTO answers (qid, answer, data, note, by_, at) VALUES (?,?,?,?,?,?)",
                                   (n, body["answer"], json.dumps(body["data"]) if "data" in body else None,
                                    note or None, body.get("by", "james"), now))
        q = self.question(n)
        if self.on_answer:
            self.on_answer(q, q["latest"])
        return {"id": qid_text(n), "status": status, "cursor": cur.lastrowid}

    def answer_stos(self, n: int, text: str, via: str) -> dict:
        """Answer "registered" with a .stos from Pyre or a dropped file, its image and mask lines set back to the
        question's URLs."""
        doc = json.loads(self.get_row(n)["doc"])
        if "pyre" not in doc:
            raise Invalid(f"{qid_text(n)} links no .stos for Pyre, so it takes no .stos answer")
        try:
            stos = restore_urls(text, self._pyre_stos_text(doc["pyre"]), doc["pyre"]["stos"].get("url"))
        except StosError as e:
            raise Invalid(f"the .stos was not accepted: {e}") from e
        return self.answer(n, {"answer": "registered", "data": {"stos": stos, "via": via}})

    def answers_since(self, since: int = 0, limit: int = 500, context: bool = False, latest: bool = False,
                      **filters: Any) -> dict:
        """Answers after cursor `since`, each with its question's cross-references; filters as in find().

        context: also the question's payload, so an answer's coordinates (A's frame, piece origins) can be applied
        without the asking session's local files. latest: the newest `limit` answers instead, newest first (the
        site's Recent answers page, so James can find and change one; q000351)."""
        order = "a.id DESC" if latest else "a.id"
        with self._reader() as db:
            rows = db.execute("SELECT a.*, q.id AS q FROM answers a JOIN questions q ON q.id=a.qid"
                              f" WHERE a.id>? ORDER BY {order} LIMIT ?", (since, limit)).fetchall()
            qrows = db.execute("SELECT * FROM questions WHERE id IN (SELECT value FROM json_each(?))",
                               (json.dumps(sorted({r["q"] for r in rows})),)).fetchall()
            views = {qid_int(v["id"]): v for v in self._views(db, qrows, history=False)}
        out, cursor = [], since
        for r in rows:
            cursor = r["id"]
            q = views[r["q"]]
            if not all(v is None or feed_match(q, k, v) for k, v in filters.items()):
                continue
            out.append({"id": q["id"], "type": q["type"], "project": q["project"], "subject": q["subject"],
                        "batch": q.get("batch"), "owner": q.get("owner"), "dispatcher_item": q.get("dispatcher_item"),
                        "prompt": q["prompt"], "status": q["status"], **self._answer_out(r),
                        **({"payload": q["payload"]} if context else {})})
        return {"answers": out, "cursor": cursor}

    def mark_applied(self, n: int, body: dict) -> dict:
        """The owner applied the latest answer: record it, so no session applies it twice (mine hides it)."""
        if not isinstance(body, dict) or not isinstance(body.get("by"), str) or not body["by"].strip():
            raise Invalid("applied needs {'by': '<session name>', 'note'?: '...'}")
        answers = self._answers_of(n)
        if not answers:
            raise Invalid(f"{qid_text(n)} has no answer to apply")
        mark = {"by": body["by"], "at": stamp(), "answer": answers[-1]["cursor"]}
        if isinstance(body.get("note"), str) and body["note"].strip():
            mark["note"] = body["note"].strip()
        with self._lock, self._db:
            self._db.execute("UPDATE questions SET applied=? WHERE id=?", (json.dumps(mark), n))
        return {"id": qid_text(n), "applied": mark}

    def set_status(self, n: int, status: str) -> dict:
        """Withdraw an open question (the agent no longer needs it)."""
        row = self.get_row(n)
        if row["status"] != "open":
            raise Invalid(f"{qid_text(n)} is {row['status']}")
        with self._lock, self._db:
            if not self._db.execute("UPDATE questions SET status=?, changed=? WHERE id=? AND status='open'",
                                    (status, stamp(), n)).rowcount:
                raise Invalid(f"{qid_text(n)} was answered meanwhile")
        return {"id": qid_text(n), "status": status}

    def release(self, n: int) -> dict:
        """Show a held (blocked_by) question again."""
        self.get_row(n)
        with self._lock, self._db:
            self._db.execute("UPDATE questions SET released=1, changed=? WHERE id=?", (stamp(), n))
        return {"id": qid_text(n), "held": False}

    # ---- cleanup -------------------------------------------------------------------------------------------
    def _remove(self, ids: list[int], reason: str) -> int:
        """Archive then delete questions, their answers and any blob no remaining question uses."""
        if not ids:
            return 0
        now = utcnow()
        archive = os.path.join(self.data_dir, "archive", f"answers-{now:%Y-%m}.jsonl")
        with self._lock:
            with open(archive, "a", encoding="utf-8") as f:
                for n in ids:
                    q = self.question(n)
                    f.write(json.dumps({"removed": stamp(now), "reason": reason, "question": q}) + "\n")
            blobs = set()
            with self._db:
                for n in ids:
                    blobs.update(r["blob"] for r in self._db.execute("SELECT blob FROM question_blobs WHERE qid=?", (n,)))
                    for table, column in (("answers", "qid"), ("question_sections", "qid"),
                                          ("question_blobs", "qid"), ("questions", "id")):
                        self._db.execute(f"DELETE FROM {table} WHERE {column}=?", (n,))
            for b in blobs:
                if not self._db.execute("SELECT 1 FROM question_blobs WHERE blob=?", (b,)).fetchone():
                    try:
                        os.remove(self.blob_path(b))
                    except FileNotFoundError:
                        pass
        return len(ids)

    def finalize(self, body: dict) -> dict:
        """Remove every closed question about one transform of the given sections (open ones stay).

        Transform names repeat across sections (Grid.mosaic in every section), so the sections are required: [] for a
        volume-wide transform. Only questions with exactly those sections are removed."""
        volume, transform, sections = body.get("volume"), body.get("transform") or {}, body.get("sections")
        if (not isinstance(volume, str) or not transform.get("kind") or not transform.get("name")
                or not isinstance(sections, list) or not all(isinstance(x, int) for x in sections)):
            raise Invalid("finalize needs 'volume', 'sections' ([] for volume-wide) and 'transform': {'kind', 'name'}")
        want = sorted(sections)
        with self._lock:
            ids = [r["id"] for r in self._db.execute(
                "SELECT id, (SELECT group_concat(section) FROM (SELECT section FROM question_sections WHERE qid=q.id"
                " ORDER BY section)) AS secs FROM questions q"
                " WHERE volume=? AND transform_kind=? AND transform_name=? AND status!='open'",
                (volume, transform["kind"], transform["name"]))
                if [int(x) for x in (r["secs"] or "").split(",") if x] == want]
        return {"removed": self._remove(ids, f"finalized {transform['kind']} {transform['name']}")}

    def cleanup(self) -> int:
        """Remove closed questions unchanged for KEEP_ANSWERED_DAYS. Open questions never expire."""
        cutoff = stamp(utcnow() - datetime.timedelta(days=KEEP_ANSWERED_DAYS))
        with self._lock:
            ids = [r["id"] for r in self._db.execute("SELECT id FROM questions WHERE status!='open' AND changed<?",
                                                     (cutoff,))]
        return self._remove(ids, f"closed more than {KEEP_ANSWERED_DAYS} days")

    # ---- overview ------------------------------------------------------------------------------------------
    def overview(self) -> dict:
        """Volumes and projects with descriptions and open / held / answered counts, plus sections per volume."""
        vols, projs = self.volumes(), self.projects()
        counts: dict[str, dict[str, dict]] = {"volume": {}, "project": {}}
        sections: dict[str, dict[str, int]] = {}
        for q in self.find():
            state = "held" if q["held"] and q["status"] == "open" else q["status"]
            v = q["subject"]["volume"]
            for kind, key in (("volume", v), ("project", q["project"])):
                c = counts[kind].setdefault(key, {})
                c[state] = c.get(state, 0) + 1
            if state == "open":
                for s in q["subject"].get("sections") or ["volume-wide"]:
                    sections.setdefault(v, {})[str(s)] = sections.setdefault(v, {}).get(str(s), 0) + 1
        names = sorted(set(vols) | set(counts["volume"]))
        return {
            "volumes": [{"name": n, "title": vols.get(n, {}).get("title") or n,
                         "description": vols.get(n, {}).get("description") or "",
                         "counts": counts["volume"].get(n, {}), "sections": sections.get(n, {})} for n in names],
            "projects": [{**p, "counts": counts["project"].get(name, {})} for name, p in sorted(projs.items())],
        }
