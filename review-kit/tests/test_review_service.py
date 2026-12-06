"""Tests of the review service: formats, type registry, answers, feed, holds, finalize, cleanup, relay, HTTP."""
from __future__ import annotations

import datetime
import functools
import http.client
import http.server
import json
import os
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server"))

import relay as relay_mod
import review_service
import store as store_mod
from store import Invalid, Store, qid_int

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


@pytest.fixture
def dirs(tmp_path):
    """A writable copy of schema/ and web/ (so tests can add a type) and an empty data folder."""
    shutil.copytree(os.path.join(ROOT, "schema"), tmp_path / "schema")
    shutil.copytree(os.path.join(ROOT, "web"), tmp_path / "web")
    (tmp_path / "data").mkdir()
    return tmp_path


@pytest.fixture
def store(dirs):
    s = Store(str(dirs / "data"), str(dirs / "schema"), str(dirs / "web"), check_links=False)
    s.put_volume("RC2", {"title": "Rabbit retina 2", "description": "2 nm TEM"})
    s.put_project("rc2-11", {"volume": "RC2", "title": "RC2 section 11 rescue", "goal": "Fix tile placement"})
    s.put_project("naming", {"title": "Training set naming", "goal": "Decide the v4 name"})
    return s


def blob(store: Store) -> str:
    return store.put_blob(PNG, "image/png")


def overlap(store: Store, **extra) -> dict:
    b = blob(store)
    q = {"schema": "review.question/1", "type": "image_overlap", "project": "rc2-11",
         "subject": {"volume": "RC2", "sections": [11], "transform": {"kind": "mosaic", "name": "Grid.mosaic"}},
         "prompt": "How do 115 and 116 overlap?", "description": "Tile pair seam", "images": {"a": {"blob": b}, "b": {"blob": b}},
         "payload": {"a": {"image": "a", "ds": 4}, "b": {"image": "b", "ds": 4}, "extra_field": {"kept": True}}}
    q.update(extra)
    return q


def choose(project: str = "naming", volume: str = "RC2", **extra) -> dict:
    q = {"schema": "review.question/1", "type": "choose_one", "project": project, "subject": {"volume": volume},
         "prompt": "Keep v4?", "description": "Training set naming", "payload": {}}
    q.update(extra)
    return q


# ---- formats ---------------------------------------------------------------------------------------------------
def test_envelope_rejects(store):
    for bad, why in [({**choose(), "description": ""}, "length"), ({k: v for k, v in choose().items() if k != "description"}, "description"),
                     (choose(project="nope"), "unknown project"), ({**choose(), "type": "nope"}, "unknown question type"),
                     ({**choose(), "surprise": 1}, "unexpected")]:
        with pytest.raises(Invalid, match=why):
            store.submit([bad])
    with pytest.raises(Invalid, match="not in 'images'"):
        store.submit([overlap(store, images={})])
    with pytest.raises(Invalid, match="belongs to volume"):
        store.submit([overlap(store, subject={"volume": "RC1"})])


def test_payload_defaults_and_extra_fields_kept(store):
    [yes_no, pair] = store.submit([choose(), overlap(store)])
    q = store.question(qid_int(yes_no))
    assert [o["value"] for o in q["payload"]["options"]] == ["yes", "no"]
    p = store.question(qid_int(pair))
    assert p["payload"]["extra_field"] == {"kept": True} and p["payload"]["allow"] == ["translate"]


def test_all_or_nothing(store):
    with pytest.raises(Invalid, match="question 1"):
        store.submit([choose(), {**choose(), "type": "nope"}])
    assert store.find() == []


def test_new_type_from_files_only(dirs, store):
    (dirs / "schema" / "types" / "rate.json").write_text(json.dumps({
        "type": "rate", "title": "Rate", "description": "Rate it",
        "payload": {"type": "object"}, "answers": [{"value": "good", "label": "Good"}]}))
    assert "rate" in store.types.all() and store.types.all()["rate"]["has_view"] is False
    [i] = store.submit([{**choose(), "type": "rate"}])
    store.answer(qid_int(i), {"answer": "good"})
    with pytest.raises(Invalid, match="one of"):
        store.answer(qid_int(i), {"answer": "bad"})
    assert store.types.all()["image_overlap"]["has_view"] is True


# ---- answers ---------------------------------------------------------------------------------------------------
def test_choose_one_about_tiles_needs_images(store):
    with pytest.raises(Invalid, match="add images"):
        store.submit([choose(subject={"volume": "RC2", "sections": [850], "items": ["tile 1219"]})])
    with pytest.raises(Invalid, match="add images"):
        store.submit([choose(subject={"volume": "RC2", "sections": [850], "transform": {"kind": "mosaic", "name": "m"}})])
    store.submit([choose(subject={"volume": "RC2", "sections": [226, 225]})])  # a decision about a section pair is fine


def test_choose_one_other_needs_note_and_latest_wins(store):
    [i] = store.submit([choose(payload={"options": [{"value": "a", "label": "Pyre"}, {"value": "b", "label": "Leave"}]})])
    n = qid_int(i)
    with pytest.raises(Invalid, match="needs a note"):
        store.answer(n, {"answer": "other"})
    store.answer(n, {"answer": "a", "note": "if there is a copy on Y:"})
    store.answer(n, {"answer": "other", "note": "Neither: re-import it first.\nThen ask again."})
    q = store.question(n)
    assert q["status"] == "answered" and q["latest"]["answer"] == "other"
    assert q["latest"]["note"] == "Neither: re-import it first.\nThen ask again."
    assert [a["answer"] for a in q["answers"]] == ["a", "other"]


def test_overlap_answer_data_checked(store):
    [i] = store.submit([overlap(store)])
    n = qid_int(i)
    with pytest.raises(Invalid, match="transform"):
        store.answer(n, {"answer": "placed"})
    store.answer(n, {"answer": "placed", "data": {"transform": {"translate": [12, -340]}}})
    assert store.question(n)["latest"]["data"]["transform"]["translate"] == [12, -340]


def test_tile_candidate_answers(store):
    b = blob(store)
    frames = [{"label": "repair", "image": "m"}, {"label": "2015", "image": "m"}]
    place = {"a": {"image": "m", "ds": 4}, "b": {"image": "m", "ds": 4}}
    [q1, q2, q3] = store.submit([{**choose(), "type": "approve_images", "images": {"m": {"blob": b}},
                                  "payload": {"frames": frames, "choices": [{"value": "repair", "label": "Repair place"}],
                                              "place": place}} for _ in range(3)])
    store.answer(qid_int(q1), {"answer": "more"})
    assert store.question(qid_int(q1))["status"] == "open"
    store.answer(qid_int(q1), {"answer": "mismerge", "data": {"marks": [{"point": [10, 20], "frame": "repair"}]}})
    assert store.question(qid_int(q1))["status"] == "answered"
    with pytest.raises(Invalid):
        store.answer(qid_int(q2), {"answer": "placed"})
    store.answer(qid_int(q2), {"answer": "placed", "data": {"transform": {"translate": [3, -4]}, "precision": 2}})
    store.answer(qid_int(q3), {"answer": "none fits"})
    with pytest.raises(Invalid, match="image"):
        store.submit([{**choose(), "type": "approve_images", "images": {"m": {"blob": b}},
                       "payload": {"frames": frames, "place": {"a": {"image": "x", "ds": 4}, "b": {"image": "m", "ds": 4}}}}])


def test_closeup_and_progress_keep_open(store):
    b = blob(store)
    [ap, task] = store.submit([
        {**choose(), "type": "approve_images", "images": {"m": {"blob": b}}, "payload": {"frames": [{"label": "v8", "image": "m"}]}},
        {**choose(), "type": "task", "payload": {"instructions": "Fix in Pyre", "items": [{"id": "1", "label": "258-259"}]}}])
    store.answer(qid_int(ap), {"answer": "closeup", "data": {"point": [100, 200], "frame": "v8", "radius": 50}})
    assert store.question(qid_int(ap))["status"] == "open"
    store.answer(qid_int(task), {"answer": "progress", "data": {"items": {"1": "saved"}}})
    assert store.question(qid_int(task))["status"] == "open"
    store.answer(qid_int(task), {"answer": "done", "data": {"items": {"1": "saved"}}})
    assert store.question(qid_int(task))["status"] == "answered"
    [follow] = store.submit([{**choose(), "parent": ap}])
    assert store.question(qid_int(ap))["children"] == [follow]


def test_withdraw_and_supersede(store):
    [a, b] = store.submit([choose(), choose()])
    store.set_status(qid_int(a), "withdrawn")
    with pytest.raises(Invalid, match="withdrawn"):
        store.answer(qid_int(a), {"answer": "yes"})
    [c] = store.submit([choose(supersedes=b)])
    assert store.question(qid_int(b))["status"] == "superseded"
    assert [q["id"] for q in store.find(status="open")] == [c]



def test_newer_question_covering_the_same_tiles_supersedes_older(store):
    """RC2 2026-12-02 (q000168): James answered a tile question a newer one already covered."""
    def tiles(*ts, section=11, **extra):
        q = overlap(store, **extra)
        q["subject"] = {**q["subject"], "sections": [section], "items": [f"tile {t}" for t in ts]}
        return q
    [partial, one, two, other_section] = store.submit([tiles(927, 930), tiles(927), tiles(928), tiles(927, section=12)])
    report = {}
    [region] = store.submit([tiles(927, 928, 929, supersedes=[partial])], report)
    status = lambda q: store.question(qid_int(q))["status"]
    assert [status(q) for q in (one, two, other_section, partial)] == ["superseded", "superseded", "open", "superseded"]
    assert report["superseded"] == {region: sorted([one, two, partial])}
    report = {}
    [late] = store.submit([tiles(929, 931)], report)
    assert status(region) == "open" and report["overlaps"] == {late: {region: ["tile 929"]}}
    report = {}
    [explicit] = store.submit([tiles(929, 932, supersedes=[late])], report)  # superseded, so no overlap warning
    assert status(late) == "superseded" and late not in report.get("overlaps", {}).get(explicit, {})


def test_auto_supersede_stays_within_owner_type_and_earlier_submits(store):
    """RC2 825 (2026-12-02): regions of one batch superseded each other; another owner's question is not ours."""
    def tiles(*ts, **extra):
        q = overlap(store, **extra)
        q["subject"] = {**q["subject"], "items": [f"tile {t}" for t in ts]}
        return q
    [small, big] = store.submit([tiles(1, owner="RC2"), tiles(1, 2, owner="RC2")])
    status = lambda q: store.question(qid_int(q))["status"]
    assert status(small) == "open"  # same submit: both stay
    [theirs] = store.submit([tiles(5, owner="RC3")])
    store.submit([tiles(1, 2, owner="RC2", blocked_by={"text": "later"})])
    assert status(small) == status(big) == "open"
    store.submit([tiles(1, 2, 5, owner="RC2")])
    assert (status(small), status(big), status(theirs)) == ("superseded", "superseded", "open")

def test_held_until_released_or_blocker_answered(store):
    [blocker] = store.submit([choose()])
    [by_q, by_text] = store.submit([choose(blocked_by={"text": "after 204", "question": blocker}),
                                    choose(blocked_by={"text": "after the v8 install", "dispatcher_item": 204})])
    open_ids = lambda: [q["id"] for q in store.find(status="open", held=False)]
    assert open_ids() == [blocker]
    store.answer(qid_int(blocker), {"answer": "yes"})
    assert open_ids() == [by_q]
    store.release(qid_int(by_text))
    assert open_ids() == [by_q, by_text]


# ---- feed, grouping, finalize, cleanup -------------------------------------------------------------------------
def test_feed_cross_references_and_cursor(store):
    [i, j] = store.submit([choose(owner="Nornir GPU Build RC2", dispatcher_item=204, batch="b1"), choose(batch="b2")])
    store.answer(qid_int(i), {"answer": "yes", "note": "Yes, and create dab-RC1 too"})
    feed = store.answers_since(0)
    [a] = feed["answers"]
    assert (a["id"], a["dispatcher_item"], a["owner"], a["note"]) == (i, 204, "Nornir GPU Build RC2", "Yes, and create dab-RC1 too")
    store.answer(qid_int(j), {"answer": "no"})
    assert [x["id"] for x in store.answers_since(feed["cursor"])["answers"]] == [j]
    assert store.answers_since(0, batch="b2")["answers"][0]["id"] == j


def test_feed_filters_by_section_and_transform(store):
    """section and transform_* are not top-level question fields; they used to drop every answer."""
    [a] = store.submit([overlap(store)])
    store.answer(qid_int(a), {"answer": "no overlap"})
    assert [x["id"] for x in store.answers_since(0, section=11)["answers"]] == [a]
    assert store.answers_since(0, section=12)["answers"] == []
    assert [x["id"] for x in store.answers_since(0, transform_kind="mosaic", transform_name="Grid.mosaic")["answers"]] == [a]
    assert store.answers_since(0, transform_kind="stos")["answers"] == []


def test_applied_mark_and_feed_context(store):
    """An owner marks an answer applied; a newer answer makes the mark stale. context=1 adds the payload."""
    [a] = store.submit([overlap(store)])
    with pytest.raises(Invalid):
        store.mark_applied(qid_int(a), {"by": "RC2"})  # nothing to apply yet
    store.answer(qid_int(a), {"answer": "no overlap"})
    store.mark_applied(qid_int(a), {"by": "RC2", "note": "left out"})
    q = store.question(qid_int(a))
    assert (q["applied"]["by"], q["applied"]["note"], q["applied"]["stale"]) == ("RC2", "left out", False)
    store.answer(qid_int(a), {"answer": "unsure", "note": "look again", "data": {"transform": {"translate": [1, 2]}}})
    assert store.question(qid_int(a))["applied"]["stale"] is True
    assert "payload" not in store.answers_since(0)["answers"][0]
    assert store.answers_since(0, context=True)["answers"][0]["payload"]["a"]["image"] == "a"


def test_withdraw_and_answer_do_not_overwrite_each_other(store):
    [a, b] = store.submit([overlap(store), overlap(store)])
    store.answer(qid_int(a), {"answer": "no overlap"})
    with pytest.raises(Invalid):
        store.set_status(qid_int(a), "withdrawn")
    assert store.question(qid_int(a))["status"] == "answered"
    store.set_status(qid_int(b), "withdrawn")
    with pytest.raises(Invalid):
        store.answer(qid_int(b), {"answer": "no overlap"})


def test_generic_grouping_two_volumes_stos_and_volume_wide(store):
    store.put_project("rc1", {"title": "RC1 stos", "goal": "Register 226 to 225"})
    stos = {"volume": "RC1", "sections": [226, 225], "transform": {"kind": "stos", "name": "226-225.stos"}}
    store.submit([overlap(store), choose(project="rc1", volume="RC1", subject=stos), choose(project="rc1", volume="RC1",
                                                                                         subject={"volume": "RC1"})])
    assert len(store.find(volume="RC1", section=225)) == 1 and len(store.find(volume="RC1", section=11)) == 0
    vols = {v["name"]: v for v in store.overview()["volumes"]}
    assert vols["RC1"]["sections"] == {"226": 1, "225": 1, "volume-wide": 1}
    assert vols["RC2"]["sections"] == {"11": 1}


def test_finalize_only_matching_closed(store):
    other = overlap(store, subject={"volume": "RC2", "sections": [12], "transform": {"kind": "mosaic", "name": "Other.mosaic"}})
    # the same mosaic name in another section (Grid.mosaic is in every section) must survive
    same_name = overlap(store, subject={"volume": "RC2", "sections": [12], "transform": {"kind": "mosaic", "name": "Grid.mosaic"}})
    [a, b, c, d] = store.submit([overlap(store), overlap(store), other, same_name])
    for x in (a, c, d):
        store.answer(qid_int(x), {"answer": "no overlap"})
    with pytest.raises(Invalid):
        store.finalize({"volume": "RC2", "transform": {"kind": "mosaic", "name": "Grid.mosaic"}})
    r = store.finalize({"volume": "RC2", "sections": [11], "transform": {"kind": "mosaic", "name": "Grid.mosaic"}})
    assert r == {"removed": 1}
    assert sorted(q["id"] for q in store.find()) == [b, c, d]
    archive = os.listdir(os.path.join(store.data_dir, "archive"))
    assert len(archive) == 1


def test_cleanup_after_7_days_never_open_ones(store, monkeypatch):
    [a, b] = store.submit([overlap(store), choose()])
    store.answer(qid_int(a), {"answer": "no overlap"})
    blob_name = store.question(qid_int(a))["images"]["a"]["blob"]
    later = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=30)
    monkeypatch.setattr(store_mod, "utcnow", lambda: later)
    assert store.cleanup() == 1
    assert [q["id"] for q in store.find()] == [b]
    assert not os.path.exists(store.blob_path(blob_name))
    with open(os.path.join(store.data_dir, "archive", f"answers-{later:%Y-%m}.jsonl")) as f:
        line = json.loads(f.readline())
    assert line["question"]["id"] == a and line["question"]["answers"][0]["answer"] == "no overlap"


def test_blob_shared_by_two_questions_kept(store, monkeypatch):
    [a, _b] = store.submit([overlap(store), overlap(store)])
    # James (2026-12-01): "Unsure" without a note is refused, so he can't advance before typing it.
    with pytest.raises(store_mod.Invalid, match="needs a note"):
        store.answer(qid_int(a), {"answer": "unsure"})
    store.answer(qid_int(a), {"answer": "unsure", "note": "can't tell at this zoom"})
    name = store.question(qid_int(a))["images"]["a"]["blob"]
    later = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=30)
    monkeypatch.setattr(store_mod, "utcnow", lambda: later)
    store.cleanup()
    assert os.path.exists(store.blob_path(name))


def test_blob_dedup(store):
    assert blob(store) == blob(store)
    assert len(os.listdir(os.path.join(store.data_dir, "blobs"))) == 1


# ---- HTTP, links, relay ----------------------------------------------------------------------------------------
@pytest.fixture
def server(dirs):
    service = review_service.make_service(str(dirs / "data"), str(dirs / "schema"), str(dirs / "web"), True, None, None, None)
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), review_service.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}", service
    httpd.shutdown()


def call(url, body=None, method=None, ctype="application/json"):
    data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method or ("POST" if data is not None else "GET"),
                                 headers={"Content-Type": ctype})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_http_flow_and_link_check(server):
    base, _ = server
    assert call(base + "/api/volumes/RC2", {"title": "RC2", "description": "d"}, "PUT")[0] == 200
    assert call(base + "/api/projects/p1", {"volume": "RC2", "title": "P", "goal": "G"}, "PUT")[0] == 200
    code, body = call(base + "/api/blobs", PNG, ctype="image/png")
    name = json.loads(body)["blob"]
    assert call(base + "/blobs/" + name)[1] == PNG
    linked = {**choose(project="p1"), "images": {"x": {"url": base + "/blobs/" + name}},
              "payload": {"images": [{"image": "x"}], "options": [{"value": "a", "label": "A"}]}}
    code, body = call(base + "/api/questions", linked)
    assert code == 200, body
    [qid] = json.loads(body)["ids"]
    bad = {**linked, "images": {"x": {"url": base + "/blobs/" + "0" * 64 + ".png"}}}
    code, body = call(base + "/api/questions", bad)
    assert code == 400 and b"not reachable" in body
    assert call(base + f"/api/questions/{qid}/answer", {"answer": "a", "note": "ok"})[0] == 200
    feed = json.loads(call(base + "/api/answers?since=0")[1])
    assert feed["answers"][0]["note"] == "ok"
    assert call(base + "/api/questions?bogus=1")[0] == 400
    for page in ("/", "/next", "/v/RC2/", "/p/p1/", f"/q/{qid}", "/static/app.js", "/static/types/choose_one.js"):
        assert call(base + page)[0] == 200, page
    assert call(base + "/api/overview")[0] == 200


def test_colour_blind_mode_is_served(server):
    """James, 2026-12-05: a colour-blind mode; the header has its checkbox and the palette module is served."""
    base, _ = server
    code, page = call(base + "/")
    assert code == 200 and b'id="cbmode"' in page
    code, js = call(base + "/static/palette.js")
    assert code == 200 and b"#0072B2" in js and b"#E69F00" in js and b"export const COLOURS" in js


def test_batch_projects_as_list_or_dict_and_clear_400s(server):
    base, _ = server
    body = {"volumes": [{"name": "RC2", "title": "RC2", "description": "d"}],
            "projects": [{"name": "p2", "volume": "RC2", "title": "P2", "goal": "G"}],
            "questions": [choose(project="p2")]}
    code, out = call(base + "/api/batch", body)
    assert code == 200, out
    for bad in ({**body, "projects": "p2"}, {**body, "projects": [{"title": "no name"}]},
                {**body, "projects": {"p3": ["not", "an", "object"]}}, {**body, "volumes": {"bad name!": {}}}):
        code, out = call(base + "/api/batch", bad)
        assert code == 400 and b"error" in out, (bad, code, out)
    assert call(base + "/api/projects/p4", ["x"], "PUT")[0] == 400
    assert call(base + "/api/volumes/bad%20name", {"title": "t", "description": "d"}, "PUT")[0] == 400


class _Index(http.server.SimpleHTTPRequestHandler):
    """Serves a folder with nginx-style autoindex lines, as storage2 does."""

    def list_directory(self, path):
        rows = "".join(f'<a href="{n}{"/" if os.path.isdir(os.path.join(path, n)) else ""}">{n}</a>'
                       f'      01-Dec-2026 10:{int(os.path.getmtime(os.path.join(path, n))) % 60:02d}       -\n'
                       for n in sorted(os.listdir(path)))
        data = f'<html><body><pre><a href="../">../</a>\n{rows}</pre></body></html>'.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def test_relay_import_answers_and_errors(store, tmp_path):
    inbox, outbox = tmp_path / "inbox", tmp_path / "out"
    (inbox / "b1").mkdir(parents=True)
    (inbox / "b1" / "a.png").write_bytes(PNG)
    batch = {"projects": {"rc3": {"volume": "RC3", "title": "RC3-v2 hand fixes", "goal": "Fix 37 pairs"}},
             "volumes": {"RC3": {"title": "RC3", "description": "Rabbit retina 3"}},
             "questions": [{**choose(project="rc3", volume="RC3", dispatcher_item=203),
                            "images": {"x": {"file": "a.png"}}, "payload": {"images": [{"image": "x"}]}}]}
    (inbox / "b1" / "batch.json").write_text(json.dumps(batch))
    (inbox / "b2").mkdir()
    (inbox / "b2" / "batch.json").write_text(json.dumps([choose(project="missing")]))
    (inbox / "b2" / "READY").write_text("")
    (inbox / "b3").mkdir()  # no READY yet: ignored
    (inbox / "b3" / "batch.json").write_text("[]")
    handler = functools.partial(_Index, directory=str(inbox))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        r = relay_mod.Relay(store, f"http://127.0.0.1:{httpd.server_port}/", str(outbox), log=lambda m: None)
        r.import_once()
        assert store.find(batch="b1") == []  # no READY yet
        (inbox / "b1" / "READY").write_text("")
        r.import_once()
        [q] = store.find(batch="b1")
        assert q["dispatcher_item"] == 203 and "blob" in q["images"]["x"]
        assert "unknown project" in (outbox / "b2.error.txt").read_text()
        assert [e["batch"] for e in r.errors()] == ["b2"]
        store.answer(qid_int(q["id"]), {"answer": "yes", "note": "go"})
        r.import_once()
        out = json.loads((outbox / "b1.json").read_text())
        assert out["questions"][q["id"]]["latest"]["note"] == "go"
        r.import_once()  # nothing new: no second import
        assert len(store.find(batch="b1")) == 1
        # an agent that only reaches the relay marks its answer applied through withdraw.json
        (inbox / "b1" / "withdraw.json").write_text(json.dumps({"withdraw": [], "applied": {"by": "RC3", "ids": [q["id"]]}}))
        os.utime(inbox / "b1" / "withdraw.json", (time.time() + 120, time.time() + 120))  # a new listing stamp
        r.import_once()
        assert store.question(qid_int(q["id"]))["applied"]["by"] == "RC3"
        assert json.loads((outbox / "b1.json").read_text())["questions"][q["id"]]["applied"]["by"] == "RC3"
    finally:
        httpd.shutdown()


def test_store_relay_batch_rows(store):
    """relay_batches rows round trip, INSERT OR REPLACE keeps one row per batch, and the two listings filter."""
    def row(batch, **fields):
        base = {"batch": batch, "stamp": None, "imported": None, "ids": None, "error": None, "withdraw_stamp": None,
                "answers_written": 0}
        return {**base, **fields}

    assert store.relay_batch("a") is None
    ok = row("a", stamp="s1", imported="t1", ids='["q1"]', withdraw_stamp="w1", answers_written=7)
    store.put_relay_batch(ok)
    assert store.relay_batch("a") == ok
    store.put_relay_batch({**ok, "answers_written": -1})  # replaces, never duplicates
    assert store.relay_batch("a")["answers_written"] == -1
    bad = row("b", stamp="s2", error="unknown project")
    store.put_relay_batch(bad)
    store.put_relay_batch(row("c"))  # neither imported nor failed
    assert store.relay_batch_errors() == [{"batch": "b", "error": "unknown project"}]
    assert [r["batch"] for r in store.relay_imported_batches()] == ["a"]


def test_relay_retries_a_dropped_fetch_without_error_file(store, tmp_path, monkeypatch):
    """storage2 dropping the connection is no refusal: no error.txt, and the next pass imports the same READY."""
    inbox, outbox = tmp_path / "inbox", tmp_path / "out"
    (inbox / "b1").mkdir(parents=True)
    (inbox / "b1" / "batch.json").write_text(json.dumps([choose()]))
    (inbox / "b1" / "READY").write_text("")
    (inbox / "b2").mkdir()
    (inbox / "b2" / "batch.json").write_text(json.dumps([{**choose(), "images": {"x": {"file": "gone.png"}}}]))
    (inbox / "b2" / "READY").write_text("")
    handler = functools.partial(_Index, directory=str(inbox))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    real_get, drops = relay_mod._get, {"n": 1}

    def flaky_get(url, timeout=30.0):
        if url.endswith("b1/batch.json") and drops["n"]:
            drops["n"] -= 1
            raise http.client.RemoteDisconnected("Remote end closed connection without response")
        return real_get(url, timeout)

    monkeypatch.setattr(relay_mod, "_get", flaky_get)
    try:
        r = relay_mod.Relay(store, f"http://127.0.0.1:{httpd.server_port}/", str(outbox), log=lambda m: None)
        r.import_once()
        assert store.find(batch="b1") == [] and not (outbox / "b1.error.txt").exists()
        assert "gone.png" in (outbox / "b2.error.txt").read_text()  # a missing named file is still a refusal
        r.import_once()
        assert len(store.find(batch="b1")) == 1 and [e["batch"] for e in r.errors()] == ["b2"]
    finally:
        httpd.shutdown()


# ---- Pyre review mode ------------------------------------------------------------------------------------------
STOS_URLS = ["http://h/v/s2.png", "http://h/v/s1.png", "http://h/v/m2.png", "http://h/v/m1.png"]


def stos_text(paths: list[str]) -> str:
    return "\n".join([paths[0], paths[1], "0", "0", "1 1 100 100", "1 1 100 100",
                      "AffineTransform_double_2_2 vp 6 1 0 0 1 0 0 fp 2 50 50",
                      "two_user_supplied_masks:", paths[2], paths[3]]) + "\n"


def pyre_question(store: Store) -> dict:
    stos = store.put_blob(stos_text(STOS_URLS).encode(), "application/x-stos")
    return {**choose(project="rc2-11"), "type": "task", "payload": {"instructions": "Register 1-2 in Pyre."},
            "pyre": {"stos": {"blob": stos}, "paths": {u: f"Y:/RC2/{u[-6:]}" for u in STOS_URLS}}}


def test_pyre_refuses_blob_filter_images(store):
    """James (2026-12-03, q000319): manual registrations don't use the Blob filter's images."""
    blob_urls = ["http://h/v/0226_TEM_Blob_ds64.png", "http://h/v/Blob/s1.png", "http://h/v/m2.png", "http://h/v/m1.png"]
    stos = store.put_blob(stos_text(blob_urls).encode(), "application/x-stos")
    q = {**choose(project="rc2-11"), "type": "task", "payload": {"instructions": "Register."}, "pyre": {"stos": {"blob": stos}}}
    with pytest.raises(Invalid, match="Blob filter"):
        store.submit([q])
    leveled = {**q, "pyre": {"stos": {"url": "http://h/v/a.stos"}, "paths": {"http://h/v/a.stos": "Y:/RC1/TEM/0225/TEM/Blob/a.png"}}}
    with pytest.raises(Invalid, match="Blob filter"):
        store.submit([leveled])


def test_pyre_stos_answer_restores_urls(store):
    [qid] = store.submit([pyre_question(store)])
    n = qid_int(qid)
    local = [r"C:\Users\x\AppData\Local\Pyre\review\abc\s2.png", "s1.png", r"C:\p\m2.png", "1_m1.png"]
    store.answer_stos(n, stos_text(local).replace("\n", "\r\n"), "pyre")
    latest = store.question(n)["latest"]
    assert latest["answer"] == "registered" and latest["data"]["via"] == "pyre"
    assert latest["data"]["stos"] == stos_text(STOS_URLS)
    store.answer_stos(n, stos_text(STOS_URLS), "drop")  # URLs already restored by Pyre
    for bad in (stos_text([r"C:\p\other.png"] + local[1:]), "too\nshort\n",
                stos_text(local).replace("1 1 100 100", "x")):
        with pytest.raises(Invalid):
            store.answer_stos(n, bad, "pyre")
    with pytest.raises(Invalid, match="links no .stos"):
        store.answer_stos(qid_int(store.submit([choose()])[0]), stos_text(STOS_URLS), "pyre")


def test_pyre_question_checks(store):
    q = pyre_question(store)
    with pytest.raises(Invalid, match="not under the .stos URL"):
        store.submit([{**q, "pyre": {"stos": {"blob": store.put_blob(stos_text(["a.png"] * 4).encode(), "application/x-stos")}}}])
    with pytest.raises(Invalid, match="no local path"):
        store.submit([{**q, "pyre": {**q["pyre"], "paths": {}}}])
    with pytest.raises(Invalid, match="answer must be one of"):
        store.answer(qid_int(store.submit([choose()])[0]), {"answer": "registered", "data": {"stos": "x"}})


def test_pyre_http_stos_route(server):
    base, service = server
    s = service.store
    s.put_volume("RC2", {"title": "RC2", "description": "d"})
    s.put_project("rc2-11", {"volume": "RC2", "title": "P", "goal": "G"})
    [qid] = s.submit([pyre_question(s)])
    code, body = call(base + f"/api/questions/{qid}/stos?via=drop", stos_text(["s2.png", "s1.png", "m2.png", "m1.png"]).encode(),
                      ctype="application/x-stos")
    assert code == 200, body
    assert s.question(qid_int(qid))["latest"]["data"] == {"stos": stos_text(STOS_URLS), "via": "drop"}
    assert call(base + f"/api/questions/{qid}/stos", b"\xff\xfe")[0] == 400


def test_pyre_stos_url_with_relative_lines(server):
    """A .stos served from its folder (storage2 https) names images relative to itself; answers keep those lines."""
    base, service = server
    s = service.store
    s.put_volume("RC2", {"title": "RC2", "description": "d"})
    s.put_project("rc2-11", {"volume": "RC2", "title": "P", "goal": "G"})
    relative = ["../imgs/s2.png", "../imgs/s1.png", r"..\imgs\m 2.png", "m1.png"]
    blob = s.put_blob(stos_text(relative).encode(), "application/x-stos")
    stos_url = f"{base}/blobs/{blob}/start/q.stos"
    q = {**pyre_question(s), "pyre": {"stos": {"url": stos_url}}}
    [qid] = s.submit([q])
    root = f"{base}/blobs/{blob}/"
    resolved = [root + "imgs/s2.png", root + "imgs/s1.png", root + "imgs/m%202.png", root + "start/m1.png"]
    code, body = call(base + f"/api/questions/{qid}/stos", stos_text(resolved).encode(), ctype="application/x-stos")
    assert code == 200, body
    assert s.question(qid_int(qid))["latest"]["data"]["stos"] == stos_text(relative)
    dropped = stos_text(["s2.png", "s1.png", "m 2.png", "m1.png"]).encode()
    assert call(base + f"/api/questions/{qid}/stos?via=drop", dropped, ctype="application/x-stos")[0] == 200
    bad = {**q, "pyre": {"stos": {"url": f"{base}/blobs/{s.put_blob(stos_text([r'C:\x.png'] * 4).encode(), 'application/x-stos')}"}}}
    with pytest.raises(Invalid, match="not under the .stos URL"):
        s.submit([bad])


def prune_question(store: Store) -> dict:
    b = blob(store)
    tiles = [{"id": str(i), "x": (i % 3) * 900, "y": (i // 3) * 900, "w": 1000, "h": 1000, "score": float(i * 100), "image": "t"}
             for i in range(6)]
    return {**choose(project="rc2-11"), "type": "prune", "subject": {"volume": "RC2", "sections": [1666]},
            "images": {"t": {"blob": b}},
            "payload": {"tiles": tiles, "threshold": 250,
                        "presets": [{"value": "legacy", "label": "2022 prune", "kept": ["0", "1", "2"]},
                                    {"value": "thr400", "label": "Thr400", "kept": ["4", "5"], "threshold": 400}]}}


def test_prune_type(store):
    [qid] = store.submit([prune_question(store)])
    n = qid_int(qid)
    with pytest.raises(Invalid):
        store.answer(n, {"answer": "kept"})
    store.answer(n, {"answer": "kept", "data": {"kept": ["3", "4", "5", "0"], "threshold": 250, "preset": None, "toggled": ["0"]}})
    assert store.question(n)["latest"]["data"]["toggled"] == ["0"]
    bad = prune_question(store)
    bad["payload"]["tiles"][0]["image"] = "missing"
    with pytest.raises(Invalid, match="image"):
        store.submit([bad])
    bad = prune_question(store)
    del bad["payload"]["tiles"][0]["w"]
    with pytest.raises(Invalid):
        store.submit([bad])


def test_pyre_refuses_blob_images(store):
    """James, 2026-12-02: no blob images for manual stos registrations."""
    b = blob(store)
    urls = [f"http://192.168.0.6:8097/blobs/{b}/s2.png", *STOS_URLS[1:]]
    stos = store.put_blob(stos_text(urls).encode(), "application/x-stos")
    q = {**pyre_question(store), "pyre": {"stos": {"blob": stos}}}
    with pytest.raises(Invalid, match="not uploaded blobs"):
        store.submit([q])


def layout_merge_question(store: Store) -> dict:
    b = blob(store)
    pieces = [{"label": "body", "image": "p", "ds": 16, "start": [0, 0], "fixed": True},
              {"label": "frag_869", "image": "p", "ds": 16, "start": [100, 2000], "tiles": ["869", 870]}]
    return {**choose(project="rc2-11"), "type": "layout_merge", "subject": {"volume": "RC2", "sections": [825]},
            "images": {"p": {"blob": b}},
            "payload": {"pieces": pieces, "focus": {"point": [500, 2500]},
                        "versions": [{"label": "installed", "offsets": {}},
                                     {"label": "first repair", "offsets": {"frag_869": [140, 1960]}}]}}


def test_layout_merge_type(store):
    """James, 2026-12-02: fix the merge of the tiles underneath instead of choosing a tile's place."""
    [qid] = store.submit([layout_merge_question(store)])
    n = qid_int(qid)
    with pytest.raises(Invalid):
        store.answer(n, {"answer": "placed", "data": {"moved": ["frag_869"]}})
    store.answer(n, {"answer": "placed", "data": {"pieces": {"body": [0, 0], "frag_869": [120, 1980]},
                                                  "moved": ["frag_869"], "from": "first repair", "precision": 4.0}})
    assert store.question(n)["latest"]["data"]["pieces"]["frag_869"] == [120, 1980]
    # James, 2026-12-05 (q000874): the pieces do not overlap at all
    store.answer(n, {"answer": "no overlap", "data": {}})
    store.answer(n, {"answer": "no overlap", "data": {"removed": ["frag_869"]}})
    assert store.question(n)["latest"]["answer"] == "no overlap"
    with pytest.raises(Invalid):
        store.answer(n, {"answer": "no overlap", "data": {"removed": "frag_869"}})
    bad = layout_merge_question(store)
    bad["payload"]["pieces"] = bad["payload"]["pieces"][:1]
    with pytest.raises(Invalid):
        store.submit([bad])
    bad = layout_merge_question(store)
    bad["payload"]["pieces"][1]["image"] = "missing"
    with pytest.raises(Invalid, match="image"):
        store.submit([bad])


def test_image_overlap_not_aligned(store):
    """James, 2026-12-02 (q000414): say which side's own mosaic is not aligned."""
    b = blob(store)
    q = {**choose(project="rc2-11"), "type": "image_overlap", "subject": {"volume": "RC2", "sections": [147]},
         "images": {"a": {"blob": b}, "b": {"blob": b}},
         "payload": {"a": {"image": "a", "ds": 8, "tiles": 40}, "b": {"image": "b", "ds": 8, "tiles": [1120, 1121]}}}
    [qid] = store.submit([q])
    n = qid_int(qid)
    with pytest.raises(Invalid):
        store.answer(n, {"answer": "not aligned", "data": {"frames": ["c"]}})
    store.answer(n, {"answer": "not aligned", "data": {"frames": ["a", "b"]}})
    assert store.question(n)["latest"]["data"]["frames"] == ["a", "b"]


def test_image_overlap_remove_names_its_tiles(store):
    """James, 2026-12-05 (q000824): remove the magenta tile, the green tile, or both; no frames still means green."""
    b = blob(store)
    q = {**choose(project="rc2-11"), "type": "image_overlap", "subject": {"volume": "RC2", "sections": [1619]},
         "images": {"a": {"blob": b}, "b": {"blob": b}},
         "payload": {"a": {"image": "a", "ds": 4, "label": "tile 537"}, "b": {"image": "b", "ds": 4, "label": "tile 569"}}}
    [qid] = store.submit([q])
    n = qid_int(qid)
    for bad in (["c"], [], ["a", "a"], ["a", "b", "a"]):
        with pytest.raises(Invalid):
            store.answer(n, {"answer": "remove", "data": {"frames": bad}})
    store.answer(n, {"answer": "remove", "data": {"transform": {"translate": [0, 3604]}}})
    assert "frames" not in store.question(n)["latest"]["data"]
    for frames in (["a"], ["b"], ["a", "b"]):
        store.answer(n, {"answer": "remove", "data": {"frames": frames, "transform": {"translate": [0, 3604]}}})
        assert store.question(n)["latest"]["data"]["frames"] == frames


def test_unsure_keeps_the_hand_placement(store):
    """James, 2026-12-02: an unsure answer also saves where he left B."""
    b = blob(store)
    q = {**choose(project="rc2-11"), "type": "image_overlap", "subject": {"volume": "RC2", "sections": [147]},
         "images": {"a": {"blob": b}, "b": {"blob": b}},
         "payload": {"a": {"image": "a", "ds": 8}, "b": {"image": "b", "ds": 8}}}
    [qid] = store.submit([q])
    n = qid_int(qid)
    store.answer(n, {"answer": "unsure", "note": "near the vessel?", "data": {"transform": {"translate": [10, 20]}, "precision": 4.0}})
    assert store.question(n)["latest"]["data"]["transform"]["translate"] == [10, 20]


def test_cut_at_marks_and_needs_work_carry_marks_and_lines(store):
    """James, 2026-12-03, q000702: any approval can say where to cut; "cut" and "needs work" carry the marks and lines."""
    b = blob(store)
    frames = [{"label": "v9", "image": "m", "ds": 8, "tile_centres": {"1": [100, 100], "2": [100, 900]},
               "tile_boxes": {"1": [0, 0, 200, 600], "2": [0, 500, 200, 1100]}}]
    [q1, q2, q3] = store.submit([{**choose(), "type": "approve_images", "images": {"m": {"blob": b}},
                                  "payload": {"frames": frames}} for _ in range(3)])
    data = {"marks": [{"point": [100, 550], "frame": "v9", "tiles": [1, 2]}],
            "lines": [{"points": [[0, 500], [200, 520], [400, 510]], "frame": "v9", "joins": [[1, 2]]}],
            "cuts": [{"tiles": [1, 2], "point": [100, 550], "frame": "v9"}]}
    store.answer(qid_int(q1), {"answer": "cut", "data": data})
    assert store.question(qid_int(q1))["status"] == "answered"
    assert store.question(qid_int(q1))["latest"]["data"]["cuts"][0]["tiles"] == [1, 2]
    with pytest.raises(Invalid, match="needs a note"):
        store.answer(qid_int(q2), {"answer": "needs work", "data": data})
    store.answer(qid_int(q2), {"answer": "needs work", "data": data, "note": "cut here, then redo"})
    assert store.question(qid_int(q2))["latest"]["data"]["lines"][0]["points"][1] == [200, 520]
    with pytest.raises(Invalid, match="points"):   # a line needs two points
        store.answer(qid_int(q3), {"answer": "cut", "data": {"lines": [{"points": [[0, 500]], "frame": "v9"}]}})
    with pytest.raises(Invalid, match="marks"):    # 200 marks at most
        store.answer(qid_int(q3), {"answer": "cut", "data": {"marks": [{"point": [1, 1], "frame": "v9"}] * 201}})
    store.answer(qid_int(q3), {"answer": "cut", "data": {"marks": [{"point": [1, 1], "frame": "v9"}] * 200}})
    with pytest.raises(Invalid, match="tile_centres"):
        store.submit([{**choose(), "type": "approve_images", "images": {"m": {"blob": b}},
                       "payload": {"frames": [{"label": "v9", "image": "m", "tile_centres": {"1": [1, 2, 3]}}]}}])


def test_choice_frame_ties_a_choice_to_a_frame(store):
    """James, 2026-12-03: a frame's border colour matches the options that pick it; choices[].frame names the frame."""
    b = blob(store)
    frames = [{"label": "layout", "image": "m"}, {"label": "relaxed", "image": "m"}]
    choices = [{"value": "layout", "label": "Layout is right", "frame": "layout"},
               {"value": "relaxed", "label": "Use the relaxed one", "frame": "relaxed"},
               {"value": "neither", "label": "Neither"}]
    [q] = store.submit([{**choose(), "type": "approve_images", "images": {"m": {"blob": b}},
                         "payload": {"frames": frames, "choices": choices}}])
    assert [c.get("frame") for c in store.question(qid_int(q))["payload"]["choices"]] == ["layout", "relaxed", None]
    for bad, why in [({"value": "x", "label": "X", "frame": "fixed"}, "not a frame label"),
                     ({"value": "x", "label": "X", "frame": 3}, "frame")]:
        with pytest.raises(Invalid, match=why):
            store.submit([{**choose(), "type": "approve_images", "images": {"m": {"blob": b}},
                           "payload": {"frames": frames, "choices": [bad]}}])


def test_frame_overlay_shapes_checked(store):
    """James, 2026-12-03, q000701: frames may carry an overlay of shapes (e.g. seams that got worse or better)."""
    b = blob(store)
    shapes = [{"type": "circle", "points": [[100, 200]], "r": 80, "colour": "#ff3b30", "label": "NCC -0.42"},
              {"type": "line", "points": [[0, 0], [10, 10]], "width": 3},
              {"type": "polyline", "points": [[0, 0], [10, 10], [20, 0]], "colour": "lime"},
              {"type": "rect", "points": [[0, 0], [50, 80]]},
              {"type": "text", "points": [[5, 5]], "label": "26/43"}]
    frames = [{"label": "v9", "image": "m", "overlay": shapes}, {"label": "v10", "image": "m"}]
    [q] = store.submit([{**choose(), "type": "approve_images", "images": {"m": {"blob": b}}, "payload": {"frames": frames}}])
    assert store.question(qid_int(q))["payload"]["frames"][0]["overlay"][0]["label"] == "NCC -0.42"
    for bad, why in [({"type": "star", "points": [[0, 0]]}, "type"), ({"type": "line"}, "points"),
                     ({"type": "circle", "points": [[1, 2, 3]]}, "points"), ({"type": "circle", "points": [[1, 2]], "r": -1}, "r"),
                     ({"type": "line", "points": [[0, 0], [1, 1]], "colour": "url(javascript:x)"}, "colour"),
                     ({"type": "line", "points": [[0, 0], [1, 1]], "svg": "<script>"}, "svg")]:
        with pytest.raises(Invalid, match=why):
            store.submit([{**choose(), "type": "approve_images", "images": {"m": {"blob": b}},
                           "payload": {"frames": [{"label": "v9", "image": "m", "overlay": [bad]}]}}])


def test_find_matches_one_question_views(store):
    """find() builds every view in bulk; each must equal the one-question view (answers, held, children, applied)."""
    a = store.submit([overlap(store)])[0]
    store.answer(qid_int(a), {"answer": "no overlap"})
    store.answer(qid_int(a), {"answer": "unsure", "note": "blurred"})
    store.mark_applied(qid_int(a), {"by": "RC2"})
    follow = store.submit([overlap(store, parent=a)])[0]
    held = store.submit([overlap(store, blocked_by={"text": "after the follow-up", "question": follow})])[0]
    plain = store.submit([overlap(store)])[0]
    found = {q["id"]: q for q in store.find()}
    assert set(found) == {a, follow, held, plain}
    for qid, q in found.items():
        assert q == store.question(qid_int(qid), history=False)
    assert found[a]["latest"]["answer"] == "unsure" and found[a]["children"] == [follow]
    assert found[held]["held"] is True and found[plain]["held"] is False
    assert [x["answer"] for x in store.question(qid_int(a))["answers"]] == ["no overlap", "unsure"]
    feed = store.answers_since(0)["answers"]
    assert [x["answer"] for x in feed] == ["no overlap", "unsure"] and feed[0]["id"] == a


def test_reads_do_not_wait_for_the_write_lock(store):
    """Readers use their own connections: a held write lock (a slow write) does not block find() or question()."""
    a = store.submit([overlap(store)])[0]
    got = []
    with store._lock:
        t = threading.Thread(target=lambda: got.append((len(store.find()), store.question(qid_int(a))["id"])))
        t.start()
        t.join(10)
    assert got == [(1, a)]


def test_database_moves_off_the_data_folder(dirs, store):
    """A db_path outside the data folder takes the old review.db's questions and answers once; the old file is kept as
    review.db.moved, and the hourly snapshot copies the moved database back into the data folder."""
    a = store.submit([overlap(store)])[0]
    store.answer(qid_int(a), {"answer": "no overlap"})
    store.close()
    data, db = str(dirs / "data"), str(dirs / "local" / "review.db")
    moved = Store(data, str(dirs / "schema"), str(dirs / "web"), check_links=False, db_path=db)
    assert moved.question(qid_int(a))["latest"]["answer"] == "no overlap"
    assert os.path.exists(os.path.join(data, "review.db.moved")) and not os.path.exists(os.path.join(data, "review.db"))
    moved.answer(qid_int(moved.submit([overlap(moved)])[0]), {"answer": "unsure", "note": "blurred"})
    again = Store(data, str(dirs / "schema"), str(dirs / "web"), check_links=False, db_path=db)  # no second move
    assert len(again.find()) == 2
    assert again.snapshot(os.path.join(data, "review-snapshot.db")) == 2
