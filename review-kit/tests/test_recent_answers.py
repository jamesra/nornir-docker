"""Recent answers (James, q000351), and approve_images payload.answers (RC2 on q000708)."""
from __future__ import annotations

import io
import os
import shutil
import sys

import pytest
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "server"))

import review_service
from store import Invalid, Store, qid_int


@pytest.fixture
def store(tmp_path):
    """A store over the real schema folder."""
    root = os.path.dirname(HERE)
    shutil.copytree(os.path.join(root, "schema"), tmp_path / "schema")
    os.makedirs(tmp_path / "web")
    s = Store(str(tmp_path / "data"), str(tmp_path / "schema"), str(tmp_path / "web"), check_links=False)
    s.put_project("p", {"title": "P", "goal": "Test the recent answers list"})
    return s


def choose(**extra) -> dict:
    """A minimal choose_one question."""
    q = {"schema": "review.question/1", "type": "choose_one", "project": "p", "subject": {"volume": "RC9", "sections": [1]},
         "by": "test", "prompt": "Pick", "description": "A test question", "payload": {"options": [{"value": "yes", "label": "Yes"}]}}
    q.update(extra)
    return q


def test_latest_lists_newest_first_and_keeps_the_feed_order(store):
    ids = store.submit([choose(batch="a"), choose(batch="b"), choose(batch="c")])
    for i in ids:
        store.answer(qid_int(i), {"answer": "yes"})
    store.answer(qid_int(ids[0]), {"answer": "yes", "note": "changed"})
    newest = store.answers_since(0, 2, latest=True)["answers"]
    assert [a["id"] for a in newest] == [ids[0], ids[2]]
    assert newest[0]["note"] == "changed"
    assert [a["id"] for a in store.answers_since(0)["answers"]] == [ids[0], ids[1], ids[2], ids[0]]


def test_recent_is_a_page_and_latest_is_not_a_filter():
    assert review_service.PAGE_RE.match("/recent")
    assert review_service.query_filters({"latest": ["1"], "limit": ["5"]}) == {}


def approve(store: Store, answers: list) -> dict:
    """An approve_images question that names the built-in answers to show."""
    buf = io.BytesIO()
    Image.new("L", (4, 4)).save(buf, "PNG")
    b = store.put_blob(buf.getvalue(), "image/png")
    q = choose(type="approve_images", images={"m": {"blob": b}},
               payload={"frames": [{"label": "v9", "image": "m"}], "answers": answers})
    return q


def test_payload_answers_limits_the_built_in_answers(store):
    assert store.submit([approve(store, ["cut", "needs work"])])
    with pytest.raises(Invalid):
        store.submit([approve(store, ["bogus"])])
    with pytest.raises(Invalid):
        store.submit([approve(store, [])])
