"""The watcher's state folder: capture records, lab map, exclude list, outbox, answers, jobs."""

import os
from pathlib import Path
from typing import Any

from capture_watcher.fileio import read_json, write_json_atomic

Capture = dict[str, Any]

FIRST_RUN_MARKER = "first_run"
LOCK_NAME = "watcher.lock"
SEQ_NAME = "outbox_seq.json"


class StateStore:
    """Read and write the files under ``<state>``; every write is atomic."""

    root: Path

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    # --- folders -------------------------------------------------------------
    @property
    def captures_dir(self) -> Path:
        return self.root / "captures"

    @property
    def outbox_dir(self) -> Path:
        return self.root / "outbox"

    @property
    def answers_dir(self) -> Path:
        return self.root / "answers"

    @property
    def jobs_dir(self) -> Path:
        return self.root / "jobs"

    @property
    def lock_path(self) -> Path:
        return self.root / LOCK_NAME

    # --- first run -----------------------------------------------------------
    def first_run_done(self) -> bool:
        return (self.root / FIRST_RUN_MARKER).exists()

    def mark_first_run_done(self, at: str) -> None:
        write_json_atomic(self.root / FIRST_RUN_MARKER, {"at": at})

    # --- captures ------------------------------------------------------------
    def capture_path(self, capture_id: str) -> Path:
        return self.captures_dir / f"{capture_id}.json"

    def load_capture(self, capture_id: str) -> Capture | None:
        return read_json(self.capture_path(capture_id))

    def save_capture(self, capture: Capture) -> None:
        write_json_atomic(self.capture_path(capture["id"]), capture)

    def load_all_captures(self) -> dict[str, Capture]:
        """Every capture record, keyed by id."""
        out: dict[str, Capture] = {}
        if not self.captures_dir.is_dir():
            return out
        for p in sorted(self.captures_dir.glob("*.json")):
            rec = read_json(p)
            if isinstance(rec, dict) and "id" in rec:
                out[rec["id"]] = rec
        return out

    # --- lists and maps ------------------------------------------------------
    def load_lab_map(self) -> dict[str, dict[str, Any]]:
        return read_json(self.root / "lab_map.json", {}) or {}

    def save_lab_map(self, lab_map: dict[str, dict[str, Any]]) -> None:
        write_json_atomic(self.root / "lab_map.json", lab_map)

    def load_folder_map(self) -> dict[str, dict[str, Any]]:
        """Capture parent folder (drop-relative) -> the organization and volume a person chose for it."""
        return read_json(self.root / "folder_map.json", {}) or {}

    def save_folder_map(self, folder_map: dict[str, dict[str, Any]]) -> None:
        write_json_atomic(self.root / "folder_map.json", folder_map)

    def load_exclude(self) -> list[str]:
        """Volume dirs or names never to import into; created empty on first use."""
        path = self.root / "exclude.json"
        data = read_json(path)
        if data is None:
            write_json_atomic(path, [])
            return []
        return [str(x) for x in data]

    # --- outbox --------------------------------------------------------------
    def next_seq(self) -> int:
        """Advance and return the outbox sequence counter (only the lock holder calls this)."""
        path = self.root / SEQ_NAME
        seq = int((read_json(path, {"seq": 0}) or {"seq": 0}).get("seq", 0)) + 1
        write_json_atomic(path, {"seq": seq})
        return seq

    def write_event(self, event: dict[str, Any]) -> Path:
        """Write ``outbox/<seq>-<id>.json`` and return its path."""
        seq = self.next_seq()
        path = self.outbox_dir / f"{seq:08d}-{event['capture']}.json"
        write_json_atomic(path, event)
        return path

    # --- answers -------------------------------------------------------------
    def answer_path(self, capture_id: str) -> Path:
        return self.answers_dir / f"{capture_id}.json"

    def pending_answers(self) -> list[Path]:
        if not self.answers_dir.is_dir():
            return []
        return sorted(self.answers_dir.glob("*.json"))

    def remove_answer(self, path: Path) -> None:
        """Delete an applied answer (it can hold an owner email, which lives only in the capture record)."""
        try:
            os.remove(path)
        except FileNotFoundError:
            pass

    # --- jobs ----------------------------------------------------------------
    def job_request_path(self, capture_id: str) -> Path:
        return self.jobs_dir / f"{capture_id}.json"

    def job_result_path(self, capture_id: str) -> Path:
        return self.jobs_dir / f"{capture_id}.result.json"

    def job_started_path(self, capture_id: str) -> Path:
        """The runner's marker for a started job (deploy/host/capture-runner.sh writes it)."""
        return self.root / "runner" / f"{capture_id}.started"
