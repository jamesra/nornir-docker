"""Relay for agents that cannot reach the container (build2 and other Pitt hosts).

The workstation cannot write to storage2 (SMB and SSH are closed from here; https works), so the relay is split:
- inbox: agents write <inbox>/<batch>/batch.json (+ image files), then READY, on storage2 claude-transfer/review/inbox/.
  The container reads it over https (nginx autoindex) every minute and imports each READY batch once (again only if
  READY is rewritten). A withdraw.json in the batch folder withdraws the listed question ids when it appears or changes.
- outbox: the container writes <outbox>/<batch>.json (answers) and <batch>.error.txt (import errors) into a folder
  that rogue1 serves (REVIEW_KIT_RELAY_OUT_URL), so the agent reads them over http.

batch.json is the same batch format review_client.py posts to /api/batch:
  {"volumes"?: {name: {title, description}}, "projects"?: {name: {volume?, title, goal}}, "questions": [...]}
or a bare list of questions. An image may be {"file": "<name in the batch folder>"} instead of a url or blob.
"""
from __future__ import annotations

import html
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable

from store import Invalid, NotFound, Store, qid_int, stamp

LISTING_RE = re.compile(r'<a href="([^"?]+)">[^<]*</a>\s+(\d{1,2}-\w{3}-\d{4} \d{2}:\d{2}(?::\d{2})?)')
FILE_NAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,120}$")
CONTENT_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif",
                 ".webp": "image/webp", ".svg": "image/svg+xml", ".pdf": "application/pdf", ".txt": "text/plain",
                 ".json": "application/json", ".tif": "image/tiff", ".tiff": "image/tiff"}


def named_entries(batch: dict, field: str) -> list[tuple[str, dict]]:
    """(name, body) pairs from batch[field]: {name: {...}} or [{"name": ..., ...}]; raise Invalid otherwise."""
    value = batch.get(field) or {}
    if isinstance(value, dict):
        pairs = list(value.items())
    elif isinstance(value, list) and all(isinstance(v, dict) and isinstance(v.get("name"), str) for v in value):
        pairs = [(v["name"], {k: x for k, x in v.items() if k != "name"}) for v in value]
    else:
        raise Invalid(f"'{field}' is {{name: {{...}}}} or a list of {{'name': ..., ...}} objects")
    for name, body in pairs:
        if not isinstance(body, dict):
            raise Invalid(f"{field} '{name}': expected an object")
    return pairs


def apply_batch(store: Store, batch: object, read_file: Callable[[str], bytes] | None, batch_name: str | None,
                report: dict | None = None) -> list[str]:
    """Create the batch's volumes and projects, upload {"file"} images, submit its questions; return their ids."""
    if isinstance(batch, list):
        batch = {"questions": batch}
    if not isinstance(batch, dict) or not isinstance(batch.get("questions"), list):
        raise Invalid("a batch is a list of questions or {'volumes'?, 'projects'?, 'questions'}")
    for name, body in named_entries(batch, "volumes"):
        store.put_volume(name, body)
    for name, body in named_entries(batch, "projects"):
        store.put_project(name, body)
    questions = batch["questions"]
    for q in questions:
        if not isinstance(q, dict):
            raise Invalid("a question is a JSON object")
        if batch_name and "batch" not in q:
            q["batch"] = batch_name
        if not isinstance(q.get("images") or {}, dict):
            raise Invalid("'images' is an object {key: {url | blob | file}}")
        for key, ref in (q.get("images") or {}).items():
            if isinstance(ref, dict) and "file" in ref:
                name = ref["file"]
                if read_file is None or not isinstance(name, str) or not FILE_NAME_RE.match(name):
                    raise Invalid(f"image '{key}': file images are only allowed in relay batches with a plain name")
                ctype = CONTENT_TYPES.get(os.path.splitext(name)[1].lower())
                if ctype is None:
                    raise Invalid(f"image '{key}': unsupported file type {name}")
                q["images"][key] = {"blob": store.put_blob(read_file(name), ctype)}
    return store.submit(questions, report)


def _get(url: str, timeout: float = 30.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "nornir-review-kit"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def listing(url: str) -> dict[str, str]:
    """Entries of an nginx autoindex page: name (folders end in /) -> modified time text."""
    text = _get(url).decode("utf-8", "replace")
    return {html.unescape(urllib.parse.unquote(m.group(1))): m.group(2) for m in LISTING_RE.finditer(text)
            if not m.group(1).startswith("..")}


class Relay:
    """Imports READY batches from the inbox URL and writes answer files to the outbox folder."""
    store: Store
    inbox_url: str
    outbox: str
    log: Callable[[str], None]

    def __init__(self, store: Store, inbox_url: str, outbox: str, log: Callable[[str], None] = print) -> None:
        self.store = store
        self.inbox_url = inbox_url.rstrip("/") + "/"
        self.outbox = outbox
        self.log = log
        os.makedirs(outbox, exist_ok=True)

    def _batch_row(self, name: str) -> dict | None:
        with self.store._lock:
            row = self.store._db.execute("SELECT * FROM relay_batches WHERE batch=?", (name,)).fetchone()
        return dict(row) if row else None

    def _save_row(self, name: str, **fields: object) -> None:
        row = self._batch_row(name) or {"batch": name, "stamp": None, "imported": None, "ids": None, "error": None,
                                        "withdraw_stamp": None, "answers_written": 0}
        row.update(fields)
        with self.store._lock, self.store._db:
            self.store._db.execute("INSERT OR REPLACE INTO relay_batches VALUES (?,?,?,?,?,?,?)",
                                   (row["batch"], row["stamp"], row["imported"], row["ids"], row["error"],
                                    row["withdraw_stamp"], row["answers_written"]))

    def _write(self, name: str, text: str) -> None:
        tmp = os.path.join(self.outbox, name + ".tmp")
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, os.path.join(self.outbox, name))

    def errors(self) -> list[dict]:
        """Batches whose last import failed."""
        with self.store._lock:
            rows = self.store._db.execute("SELECT batch, error FROM relay_batches WHERE error IS NOT NULL").fetchall()
        return [dict(r) for r in rows]

    def import_once(self) -> None:
        """One pass: import new or re-READY batches, apply withdrawals, rewrite changed answer files."""
        try:
            entries = listing(self.inbox_url)
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            entries = {}  # no agent has created the inbox yet
        for entry in entries:
            if not entry.endswith("/"):
                continue
            name = entry[:-1]
            if not FILE_NAME_RE.match(name):
                continue
            base = self.inbox_url + urllib.parse.quote(name) + "/"
            row = self._batch_row(name)
            if row and row["ids"] is None and row["error"] is None:
                continue
            try:
                files = listing(base)
            except OSError as e:
                self.log(f"relay: cannot list {name}: {e}")
                continue
            if "READY" in files and (row is None or files["READY"] != row["stamp"]):
                self._import(name, base, files["READY"])
            row = self._batch_row(name)
            if row and row["ids"] and "withdraw.json" in files and files["withdraw.json"] != row["withdraw_stamp"]:
                self._withdraw(name, base, files["withdraw.json"])
        self.write_answers()

    def _import(self, name: str, base: str, ready_stamp: str) -> None:
        try:
            batch = json.loads(_get(base + "batch.json"))
            ids = apply_batch(self.store, batch, lambda f: _get(base + urllib.parse.quote(f)), name)
        except OSError as e:
            if isinstance(e, urllib.error.HTTPError) and 400 <= e.code < 500:  # a file the batch names is missing
                self._refuse(name, ready_stamp, Invalid(f"{e}: {urllib.parse.unquote(e.url.rsplit('/', 1)[-1])}"))
                return
            # storage2 dropped or timed out (RC3 r2, 2026-12-03): not the agent's fault; the row is left as it was,
            # so the next pass retries the same READY
            self.log(f"relay: batch {name}: fetch failed, retrying next pass: {e}")
            return
        except Exception as e:  # noqa: BLE001 - any refusal must reach the agent (error.txt), or the batch retries forever
            self._refuse(name, ready_stamp, e)
            return
        self.log(f"relay: imported batch {name}: {len(ids)} questions")
        self._save_row(name, stamp=ready_stamp, imported=stamp(), ids=json.dumps(ids), error=None, answers_written=-1)
        error_file = os.path.join(self.outbox, f"{name}.error.txt")
        if os.path.exists(error_file):
            os.remove(error_file)

    def _refuse(self, name: str, ready_stamp: str, e: Exception) -> None:
        """Record a refused import and tell the agent in <batch>.error.txt; it retries only on a new READY."""
        self.log(f"relay: batch {name} refused: {e}")
        self._save_row(name, stamp=ready_stamp, error=str(e))
        self._write(f"{name}.error.txt", f"{stamp()} import refused; fix and rewrite READY to retry:\n{e}\n")

    def _withdraw(self, name: str, base: str, withdraw_stamp: str) -> None:
        """withdraw.json: a list of ids to withdraw, or {"withdraw"?: [ids], "applied"?: {"by", "ids", "note"?}};
        "applied" marks answers acted on (POST .../applied) for agents that only reach the relay."""
        try:
            ids = json.loads(_get(base + "withdraw.json"))
            applied = {}
            if isinstance(ids, dict):
                applied = ids.get("applied") or {}
                ids = ids.get("withdraw", [])
            for qid in applied.get("ids", []) if isinstance(applied, dict) else []:
                try:
                    self.store.mark_applied(qid_int(qid), {"by": applied.get("by", ""), "note": applied.get("note")})
                except (Invalid, NotFound) as e:
                    self.log(f"relay: applied {qid} in {name}: {e}")
            for qid in ids:
                try:
                    self.store.set_status(qid_int(qid), "withdrawn")
                except (Invalid, NotFound) as e:
                    self.log(f"relay: withdraw {qid} in {name}: {e}")
        except (ValueError, OSError) as e:
            self.log(f"relay: withdraw.json of {name}: {e}")
        self._save_row(name, withdraw_stamp=withdraw_stamp, answers_written=-1)

    def write_answers(self) -> None:
        """Rewrite <outbox>/<batch>.json for every imported batch whose answers or statuses changed."""
        with self.store._lock:
            rows = self.store._db.execute("SELECT * FROM relay_batches WHERE ids IS NOT NULL").fetchall()
        for row in rows:
            ids = json.loads(row["ids"])
            questions = {}
            newest = 0
            for qid in ids:
                try:
                    q = self.store.question(qid_int(qid))
                except NotFound:
                    continue  # cleaned up after its answer was final here
                newest = max([newest] + [a["cursor"] for a in q["answers"]])
                questions[qid] = {"status": q["status"], "dispatcher_item": q.get("dispatcher_item"),
                                  "prompt": q["prompt"], "latest": q["latest"], "answers": q["answers"],
                                  "applied": q.get("applied")}
            # rewrite when an answer, a status or an applied mark changes
            marker = (newest * 1_000_000 + sum(q["status"] != "open" for q in questions.values()) * 1000
                      + sum(bool(q["applied"]) for q in questions.values()))
            if marker == row["answers_written"] or not questions:
                continue
            self._write(f"{row['batch']}.json", json.dumps({"batch": row["batch"], "updated": stamp(),
                                                             "ids": ids, "questions": questions}, indent=1))
            self._save_row(row["batch"], answers_written=marker)
