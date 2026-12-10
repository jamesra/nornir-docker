"""CLI tests: the answer forms, authorization, status, poll-once and the lock."""

import json
from typing import TYPE_CHECKING

import pytest

from capture_watcher.cli import EXIT_LOCKED, EXIT_UNAUTHORIZED, EXIT_UNKNOWN_CAPTURE, main
from capture_watcher.fileio import InstanceLock

if TYPE_CHECKING:
    from conftest import Env


def _cli(env: Env, *argv: str) -> int:
    cfg_file = env.tmp / "cfg.json"
    cfg_file.write_text(
        json.dumps(
            {
                "drop_roots": env.config.drop_roots,
                "state_dir": env.config.state_dir,
                "staging_dir": env.config.staging_dir,
                "storage_mount_pattern": env.config.storage_mount_pattern,
            }
        ),
        encoding="utf-8",
    )
    return main(["--config", str(cfg_file), *argv])


@pytest.fixture
def held(env: Env) -> Env:
    env.capture("Core/c1", meta={"Investigator": "X"})
    env.watcher().poll_once()
    return env


def test_by_must_be_a_slack_user_id(held: Env) -> None:
    assert _cli(held, "answer", "Core__c1", "--by", "becca", "--org", "1") == EXIT_UNAUTHORIZED
    assert not held.store.answer_path("Core__c1").exists()


def test_any_slack_user_may_answer(held: Env) -> None:
    """The bot checks channel membership (James, 2026-12-10); the watcher keeps no list."""
    assert _cli(held, "answer", "Core__c1", "--by", "U9GH5B3XX", "--org", "1") == 0
    assert held.store.answer_path("Core__c1").exists()


def test_unknown_capture(held: Env) -> None:
    assert _cli(held, "answer", "Nope", "--by", "U1", "--org", "1") == EXIT_UNKNOWN_CAPTURE


@pytest.mark.parametrize(
    "argv",
    [
        ["--org", "1"],
        ["--new-lab", "Zed Lab", "--owner-email", "z@example.org"],
        ["--new-lab", "Zed", "--owner-email", "z@example.org", "--storage", "3"],
        ["--volume", "Marc Lab", "--section", "41"],
        ["--volume", "A"],
        ["--new-volume", "B"],
        ["--new-volume", "B", "--storage", "2"],
        ["--lab", "Marc"],
    ],
)
def test_answer_forms_accepted(held: Env, argv: list[str]) -> None:
    assert _cli(held, "answer", "Core__c1", "--by", "U1", *argv) == 0
    ans = json.loads(held.store.answer_path("Core__c1").read_text(encoding="utf-8"))
    assert ans["by"] == "U1" and ans["capture"] == "Core__c1"


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["--new-lab"],
        ["--new-lab", "Zed"],
        ["--new-lab", "Zed", "--owner-email", "not-an-email"],
        ["--org", "1", "--volume", "A"],
        ["--org", "1", "--section", "4"],
        ["--org", "1", "--storage", "2"],
        ["--volume", "A", "--storage", "2"],
        ["--volume", "A", "--section", "0"],
        ["--new-volume", "B", "--section", "4"],
        ["--lab", "X", "--owner-email", "z@example.org"],
        ["--vol", "A"],
        ["--org", "1", "extra"],
        ["--new-volume", ".."],
    ],
)
def test_answer_forms_rejected(held: Env, argv: list[str]) -> None:
    try:
        code = _cli(held, "answer", "Core__c1", "--by", "U1", *argv)
    except SystemExit as e:  # argparse usage errors
        code = int(e.code or 0)
    assert code != 0
    assert not held.store.answer_path("Core__c1").exists()


def test_status(held: Env, capsys: pytest.CaptureFixture[str]) -> None:
    assert _cli(held, "status") == 0
    assert "Core__c1\tcopying\t" in capsys.readouterr().out
    assert _cli(held, "status", "Core__c1") == 0
    assert json.loads(capsys.readouterr().out)["id"] == "Core__c1"


def test_status_hides_owner_email(held: Env, capsys: pytest.CaptureFixture[str]) -> None:
    rec = held.rec("Core__c1")
    rec["override"] = {"owner_email": "z@example.org"}
    held.store.save_capture(rec)
    _cli(held, "status", "Core__c1")
    assert "z@example.org" not in capsys.readouterr().out


def test_poll_once_and_lock(held: Env) -> None:
    assert _cli(held, "poll-once") == 0
    with InstanceLock(held.store.lock_path):
        assert _cli(held, "poll-once") == EXIT_LOCKED
