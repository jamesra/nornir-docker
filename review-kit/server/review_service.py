"""Review service: agents post typed questions, James answers them on the site, agents read the answers.

usage: review_service.py [--data /data] [--port 8097] [--host 0.0.0.0]

Runs in the internal-only review-kit container (James, 2026-12-01: "I want it internal only"). Formats, routes and the
relay are described in nornir-docker/review-kit/README.md. Environment:
  REVIEW_KIT_DATA, REVIEW_KIT_PORT      data folder (review.db, blobs/, archive/, legacy sets/ and answers/), port
  REVIEW_KIT_SCHEMA, REVIEW_KIT_WEB     schema and web folders (default: next to this file's folder)
  REVIEW_KIT_MQTT                       broker host:port for answer events (unset: no events)
  REVIEW_KIT_RELAY_INBOX_URL            https listing of the relay inbox on storage2 (unset: no relay)
  REVIEW_KIT_RELAY_OUT                  folder for relay answer files (served by rogue1)
  REVIEW_KIT_CHECK_LINKS=0              skip the reachability check of image links (tests only)
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import sys
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import legacy_sets
import mqtt_lite
from minischema import SchemaError
from relay import Relay, apply_batch
from store import MAX_STOS, Invalid, NotFound, Store, qid_int

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAX_JSON = 4 * 1024 * 1024
MAX_BLOB = 64 * 1024 * 1024
PAGE_RE = re.compile(r"^/(|next|v/.*|p/.*|q/.*)$")
STATIC_RE = re.compile(r"^/static/((?:types/)?[A-Za-z0-9_\-]+\.(?:js|css|html|svg|png))$")
API_Q_RE = re.compile(r"^/api/questions/(q[0-9]{6,})(?:/(answer|stos|withdraw|release))?$")
FILTERS = {"volume": str, "project": str, "section": int, "type": str, "status": str, "batch": str, "owner": str,
           "dispatcher_item": int, "transform_kind": str, "transform_name": str}


class Service:
    """Process-wide state shared by request handlers."""
    store: Store
    web_dir: str
    relay: Relay | None
    mqtt: str | None

    def __init__(self, store: Store, web_dir: str, relay: Relay | None, mqtt: str | None) -> None:
        self.store, self.web_dir, self.relay, self.mqtt = store, web_dir, relay, mqtt
        store.on_answer = self.announce

    def announce(self, q: dict, latest: dict) -> None:
        """Publish an MQTT event for an answer (in the background; failures only logged)."""
        if not self.mqtt:
            return
        topic = f"nornir/review/{q['subject']['volume']}/{q['type']}/{q['id']}"
        body = json.dumps({"id": q["id"], "batch": q.get("batch"), "project": q["project"], "owner": q.get("owner"),
                           "dispatcher_item": q.get("dispatcher_item"), "subject": q["subject"], "status": q["status"],
                           "answer": latest}).encode("utf-8")

        def send() -> None:
            try:
                mqtt_lite.publish(self.mqtt, topic, body)
            except OSError as e:
                print(f"mqtt: {topic}: {e}", flush=True)
        threading.Thread(target=send, daemon=True).start()


SERVICE: Service


def query_filters(query: dict[str, list[str]]) -> dict[str, Any]:
    """Filters from a query string; unknown keys are refused."""
    out: dict[str, Any] = {}
    for key, values in query.items():
        if key in ("since", "limit", "held"):
            continue
        if key not in FILTERS:
            raise Invalid(f"unknown filter '{key}' (use {', '.join(FILTERS)})")
        try:
            out[key] = FILTERS[key](values[0])
        except ValueError as e:
            raise Invalid(f"bad {key}") from e
    return out


class Handler(BaseHTTPRequestHandler):
    """HTTP routes of the review service, plus the v1 static sets."""
    server_version = "nornir-review-kit"

    def _send(self, code: int, data: bytes, content_type: str, headers: dict[str, str] | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _json(self, code: int, body: Any) -> None:
        self._send(code, json.dumps(body).encode("utf-8"), "application/json")

    def _body(self, limit: int) -> bytes:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError as e:
            raise Invalid("Content-Length is not a number") from e
        if length <= 0 or length > limit:
            raise Invalid(f"body empty or larger than {limit} bytes")
        return self.rfile.read(length)

    def _json_body(self) -> Any:
        try:
            return json.loads(self._body(MAX_JSON))
        except ValueError as e:
            raise Invalid(f"body is not JSON: {e}") from e

    def _file(self, path: str, cache: bool = False) -> None:
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError as e:
            raise NotFound("not found") from e
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        self._send(200, data, ctype, {"Cache-Control": "public, max-age=31536000, immutable"} if cache else None)

    def _dispatch(self, fn: Any) -> None:
        try:
            fn()
        except (Invalid, SchemaError) as e:
            self._json(400, {"error": str(e)})
        except NotFound as e:
            self._json(404, {"error": str(e)})
        except legacy_sets.BadRequest as e:
            self._json(404 if str(e) == "not found" else 400, {"error": str(e)})
        except Exception:  # noqa: BLE001 - answer 500 and keep serving; the log has the traceback
            traceback.print_exc()
            self._json(500, {"error": "server error; see the container log"})

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        self._dispatch(self._get)

    def do_POST(self) -> None:
        self._dispatch(self._post)

    def do_PUT(self) -> None:
        self._dispatch(self._put)

    def _get(self) -> None:
        url = urlparse(self.path)
        path, query = unquote(url.path), parse_qs(url.query)
        store = SERVICE.store
        if PAGE_RE.match(path):
            return self._file(os.path.join(SERVICE.web_dir, "index.html"))
        m = STATIC_RE.match(path)
        if m:
            return self._file(os.path.join(SERVICE.web_dir, *m.group(1).split("/")))
        if path.startswith("/blobs/"):
            # /blobs/<sha>.<ext> or /blobs/<sha>.<ext>/<file name>: the name only labels the link (Pyre names its
            # download after it, and two files with the same content keep separate URLs).
            return self._file(store.blob_path(path[len("/blobs/"):].split("/")[0]), cache=True)
        if path == "/api/types":
            return self._json(200, {"types": store.types.all()})
        if path == "/api/overview":
            out = store.overview()
            out["relay_errors"] = SERVICE.relay.errors() if SERVICE.relay else []
            out["legacy_sets"] = [{"path": p, "title": t, "questions": n, "answered": a}
                                  for p, t, n, a in legacy_sets.list_sets()]
            return self._json(200, out)
        if path == "/api/questions":
            held = query.get("held", [None])[0]
            return self._json(200, {"questions": store.find(**_find_args(query_filters(query)),
                                                             held=None if held is None else held == "1")})
        m = API_Q_RE.match(path)
        if m and not m.group(2):
            return self._json(200, store.question(qid_int(m.group(1))))
        if path == "/api/answers":
            try:
                since = int(query.get("since", ["0"])[0])
                limit = min(int(query.get("limit", ["500"])[0]), 5000)
            except ValueError as e:
                raise Invalid("since and limit are whole numbers (since: the cursor of the last call)") from e
            return self._json(200, store.answers_since(since, limit, **query_filters(query)))
        if path == "/api/volumes":
            return self._json(200, store.volumes())
        if path == "/api/projects":
            return self._json(200, store.projects())
        if path == "/_review/answers":
            return self._json(200, legacy_sets.get_answers(query.get("set", [""])[0]))
        code, data, ctype, location = legacy_sets.static_file(path)
        self._send(code, data, ctype, {"Location": location} if location else None)

    def _post(self) -> None:
        path = unquote(urlparse(self.path).path)
        store = SERVICE.store
        if path == "/api/blobs":
            name = store.put_blob(self._body(MAX_BLOB), self.headers.get("Content-Type", ""))
            return self._json(200, {"blob": name, "url": f"/blobs/{name}"})
        if path == "/api/questions":
            body = self._json_body()
            report: dict = {}
            ids = store.submit(body if isinstance(body, list) else [body], report)
            return self._json(200, {"ids": ids, "urls": [f"/q/{i}" for i in ids], **report})
        if path == "/api/batch":
            report = {}
            ids = apply_batch(store, self._json_body(), None, None, report)
            return self._json(200, {"ids": ids, "urls": [f"/q/{i}" for i in ids], **report})
        m = API_Q_RE.match(path)
        if m and m.group(2):
            n = qid_int(m.group(1))
            if m.group(2) == "answer":
                return self._json(200, store.answer(n, self._json_body()))
            if m.group(2) == "stos":
                # The raw .stos from Pyre's Submit to Review, or from a file dropped on the page (?via=drop).
                try:
                    text = self._body(MAX_STOS).decode("utf-8")
                except UnicodeDecodeError as e:
                    raise Invalid("the .stos is not UTF-8 text") from e
                via = "drop" if parse_qs(urlparse(self.path).query).get("via") == ["drop"] else "pyre"
                return self._json(200, store.answer_stos(n, text, via))
            if m.group(2) == "withdraw":
                return self._json(200, store.set_status(n, "withdrawn"))
            return self._json(200, store.release(n))
        if path == "/api/finalize":
            return self._json(200, store.finalize(self._json_body()))
        if path == "/api/cleanup":
            return self._json(200, {"removed": store.cleanup()})
        if path == "/_review/answers":
            try:
                body = json.loads(self._body(legacy_sets.MAX_BODY))
            except ValueError as e:
                raise Invalid("body is not JSON") from e
            return self._json(200, legacy_sets.post_answers(body, self.client_address[0]))
        raise NotFound("not found")

    def _put(self) -> None:
        path = unquote(urlparse(self.path).path)
        store = SERVICE.store
        for prefix, fn in (("/api/volumes/", store.put_volume), ("/api/projects/", store.put_project)):
            if path.startswith(prefix):
                return self._json(200, fn(path[len(prefix):], self._json_body()))
        if path.startswith("/_review/sets/"):
            set_path = legacy_sets.check_set_path(path[len("/_review/sets/"):].strip("/"))
            count = legacy_sets.install_set(set_path, self._body(legacy_sets.MAX_SET_ZIP))
            return self._json(200, {"set": set_path, "files": count, "url": f"/{set_path}/"})
        raise NotFound("not found")


def _find_args(filters: dict[str, Any]) -> dict[str, Any]:
    """Map query filter names to Store.find keyword names."""
    return {("qtype" if k == "type" else k): v for k, v in filters.items()}


def background(store: Store, relay: Relay | None) -> None:
    """Hourly cleanup and the relay loop, each in its own daemon thread."""
    def cleanup_loop() -> None:
        stop = threading.Event()
        while True:
            try:
                removed = store.cleanup()
                if removed:
                    print(f"cleanup: removed {removed} closed questions (archived)", flush=True)
            except Exception:  # noqa: BLE001 - keep the loop alive; the log has the traceback
                traceback.print_exc()
            stop.wait(3600)
    threading.Thread(target=cleanup_loop, daemon=True).start()
    if relay:
        def relay_loop() -> None:
            stop = threading.Event()
            while True:
                try:
                    relay.import_once()
                except Exception:  # noqa: BLE001 - keep the relay alive; the log has the traceback
                    print("relay pass failed:\n" + traceback.format_exc(), flush=True)
                stop.wait(60)
        threading.Thread(target=relay_loop, daemon=True).start()


def make_service(data: str, schema: str, web: str, check_links: bool, mqtt: str | None,
                 relay_inbox: str | None, relay_out: str | None) -> Service:
    """Build the store, relay and service (also used by tests)."""
    global SERVICE
    legacy_sets.DATA = data
    for sub in ("sets", "answers"):
        os.makedirs(os.path.join(data, sub), exist_ok=True)
    store = Store(data, schema, web, check_links=check_links)
    relay = None
    if relay_inbox and relay_out:
        relay = Relay(store, relay_inbox, relay_out, log=lambda m: print(m, flush=True))
    SERVICE = Service(store, web, relay, mqtt)
    return SERVICE


def main() -> None:
    """Serve until stopped."""
    env = os.environ.get
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--data", default=env("REVIEW_KIT_DATA", "/data"))
    p.add_argument("--port", type=int, default=int(env("REVIEW_KIT_PORT", "8097")))
    p.add_argument("--host", default="0.0.0.0")
    args = p.parse_args()
    service = make_service(args.data, env("REVIEW_KIT_SCHEMA", os.path.join(HERE, "schema")),
                           env("REVIEW_KIT_WEB", os.path.join(HERE, "web")), env("REVIEW_KIT_CHECK_LINKS") != "0",
                           env("REVIEW_KIT_MQTT") or None, env("REVIEW_KIT_RELAY_INBOX_URL") or None,
                           env("REVIEW_KIT_RELAY_OUT") or None)
    background(service.store, service.relay)
    print(f"review service: {args.host}:{args.port}, data {args.data}, types {sorted(service.store.types.all())},"
          f" mqtt {service.mqtt or 'off'}, relay {'on' if service.relay else 'off'}", flush=True)
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
