"""Command line: ``capture-watcher [--config F] run | poll-once | status [<id>] | answer <id> --by <user> ...``."""

import argparse
import json
import logging
import re
import sys
import time
from datetime import UTC, datetime
from typing import Any

from capture_watcher import volumes as vol
from capture_watcher.config import Config, load_config, read_secret
from capture_watcher.fileio import InstanceLock, LockedError, write_json_atomic
from capture_watcher.identity import IdentityClient
from capture_watcher.mqtt import TransitionPublisher
from capture_watcher.state import StateStore
from capture_watcher.watcher import Watcher

log = logging.getLogger("capture_watcher")

EXIT_USAGE = 2
EXIT_UNAUTHORIZED = 3
EXIT_UNKNOWN_CAPTURE = 4
EXIT_LOCKED = 5
#: A Slack user id (U… or W… for Enterprise Grid).
SLACK_USER_ID = re.compile(r"[UW][A-Z0-9]+")


class AnswerError(ValueError):
    """An answer that doesn't fit one of the plan's forms."""


def _positive(text: str) -> int:
    n = int(text)
    if n < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return n


def build_parser() -> argparse.ArgumentParser:
    """The CLI parser; abbreviations are off so only the exact option names are accepted."""
    p = argparse.ArgumentParser(prog="capture-watcher", allow_abbrev=False)
    p.add_argument("--config", help="JSON config file (default: $CAPTURE_WATCHER_CONFIG, then built-in defaults)")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("run", help="poll forever", allow_abbrev=False)
    sub.add_parser("poll-once", help="run one poll", allow_abbrev=False)
    st = sub.add_parser("status", help="list captures, or show one", allow_abbrev=False)
    st.add_argument("id", nargs="?")
    a = sub.add_parser("answer", help="answer a held capture", allow_abbrev=False)
    a.add_argument("id")
    a.add_argument("--by", required=True, help="Slack user id of the person answering")
    g = a.add_mutually_exclusive_group(required=True)
    g.add_argument("--org", help="Identity organization id")
    g.add_argument("--new-lab", help="new lab name (needs --owner-email)")
    g.add_argument("--volume", help="existing volume name")
    g.add_argument("--new-volume", help="new volume folder name")
    g.add_argument("--lab", help="corrected Investigator")
    a.add_argument("--owner-email", help="new lab owner's email (with --new-lab)")
    a.add_argument("--storage", type=_positive, help="storage host number (with --new-lab or --new-volume)")
    a.add_argument("--section", type=_positive, help="section number (with --volume)")
    return p


def answer_from_args(args: argparse.Namespace, now: datetime) -> dict[str, Any]:
    """Check the option combination and return the answer record; raise :class:`AnswerError` otherwise."""
    kinds = {"org": args.org, "new_lab": args.new_lab, "volume": args.volume, "new_volume": args.new_volume,
             "lab": args.lab}
    kind, value = next((k, v) for k, v in kinds.items() if v is not None)
    value = str(value).strip()
    if not value:
        raise AnswerError(f"--{kind.replace('_', '-')} needs a value")
    if (args.owner_email is not None) != (kind == "new_lab"):
        raise AnswerError("--owner-email goes with --new-lab, and --new-lab needs it")
    if args.storage is not None and kind not in ("new_lab", "new_volume"):
        raise AnswerError("--storage goes only with --new-lab or --new-volume")
    if args.section is not None and kind != "volume":
        raise AnswerError("--section goes only with --volume")
    if kind == "new_lab" and not vol.lab_folder_name(value):
        raise AnswerError("the new lab name makes an empty folder name")
    if kind == "new_volume" and not vol.safe_folder_name(value):
        raise AnswerError("the new volume name makes an empty folder name")
    ans: dict[str, Any] = {
        "capture": args.id,
        "by": args.by,
        "at": now.isoformat(timespec="seconds"),
        "kind": kind,
        "value": value,
    }
    if kind == "new_lab":
        email = str(args.owner_email).strip()
        if "@" not in email:
            raise AnswerError("--owner-email is not an email address")
        ans["owner_email"] = email
    if args.storage is not None:
        ans["storage"] = args.storage
    if args.section is not None:
        ans["section"] = args.section
    return ans


def cmd_answer(cfg: Config, args: argparse.Namespace) -> int:
    """Check ``--by`` and the capture, then write ``answers/<id>.json`` for the next poll.

    Who may answer is the bot's check (James, 2026-12-10: anyone in the captures channel); the watcher only records
    ``--by``, so it must be a Slack user id.
    """
    store = StateStore(cfg.state_path)
    if not SLACK_USER_ID.fullmatch(args.by):
        print("refused: --by is not a Slack user id", file=sys.stderr)
        return EXIT_UNAUTHORIZED
    rec = store.load_capture(args.id)
    if rec is None:
        print(f"unknown capture {args.id}", file=sys.stderr)
        return EXIT_UNKNOWN_CAPTURE
    try:
        ans = answer_from_args(args, datetime.now(UTC))
    except AnswerError as e:
        print(f"refused: {e}", file=sys.stderr)
        return EXIT_USAGE
    write_json_atomic(store.answer_path(args.id), ans)
    print(f"answer for {args.id} recorded; the next poll applies it (status now {rec['status']})")
    return 0


def _redacted(rec: dict[str, Any]) -> dict[str, Any]:
    out = json.loads(json.dumps(rec))
    if (out.get("override") or {}).get("owner_email"):
        out["override"]["owner_email"] = "(set)"
    return out


def cmd_status(cfg: Config, capture_id: str | None) -> int:
    """Print one capture's record (owner email hidden) or a line per capture."""
    store = StateStore(cfg.state_path)
    if capture_id:
        rec = store.load_capture(capture_id)
        if rec is None:
            print(f"unknown capture {capture_id}", file=sys.stderr)
            return EXIT_UNKNOWN_CAPTURE
        print(json.dumps(_redacted(rec), indent=2, ensure_ascii=False))
        return 0
    for rec in store.load_all_captures().values():
        volume = (rec.get("volume") or {}).get("name") or "-"
        section = rec.get("section") if rec.get("section") is not None else "-"
        print(f"{rec['id']}\t{rec['status']}\t{rec.get('lab') or '-'}\t{volume}\t{section}")
    return 0


def make_watcher(cfg: Config) -> Watcher:
    """A watcher with the Identity client (when configured) and the optional MQTT publisher."""
    if not (cfg.identity_url and cfg.identity_api_url):
        log.warning("VIKING_IDENTITY_URL or VIKING_IDENTITY_API_URL is not set: captures wait at the lab step")
    identity = IdentityClient(cfg.token_url, cfg.identity_api_url, cfg.client_id, read_secret, scope=cfg.scope)
    return Watcher(cfg, identity, publisher=TransitionPublisher(cfg.mqtt_host, cfg.mqtt_port))


def cmd_poll(cfg: Config, forever: bool) -> int:
    """Take the instance lock, then poll once or forever."""
    lock = InstanceLock(StateStore(cfg.state_path).lock_path)
    try:
        lock.acquire()
    except LockedError as e:
        print(str(e), file=sys.stderr)
        return EXIT_LOCKED
    watcher = make_watcher(cfg)
    try:
        while True:
            try:
                watcher.poll_once()
            except Exception:
                if not forever:
                    raise
                log.exception("poll failed; retrying after the interval")
            if not forever:
                return 0
            time.sleep(cfg.poll_interval)
    finally:
        if watcher.publisher is not None:
            watcher.publisher.close()
        lock.release()


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = load_config(args.config)
    match args.command:
        case "answer":
            return cmd_answer(cfg, args)
        case "status":
            return cmd_status(cfg, args.id)
        case "poll-once":
            return cmd_poll(cfg, forever=False)
        case "run":
            return cmd_poll(cfg, forever=True)
    return EXIT_USAGE
