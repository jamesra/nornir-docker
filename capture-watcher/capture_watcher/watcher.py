"""The watcher's poll: discovery, completeness, lab and volume resolution, staging, job requests, registration."""

import hashlib
import json
import logging
import os
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

from capture_watcher import identity as idn
from capture_watcher import volumes as vol
from capture_watcher.config import Config
from capture_watcher.discovery import Found, discover
from capture_watcher.fileio import read_json, write_json_atomic
from capture_watcher.identity import IdentityApi, IdentityUnavailable
from capture_watcher.idoc import read_image_names
from capture_watcher.metadata import block_number, investigator, read_metadata
from capture_watcher.mqtt import TransitionPublisher
from capture_watcher.state import Capture, StateStore

log = logging.getLogger(__name__)

#: The import wrapper as installed on PATH in nornir-build (/root/scripts; the .sh exists only in the source tree).
IMPORT_SCRIPT = "TEMBuild-import"
#: After a section builds, the warp spot check runs as its own job (James, 2026-12-12: "let's have it as a job the
#: watcher does"); its capture_warnings are posted by the same re-read as the build's (_emit_new_warnings).
WARP_CHECK_ARGS = ["WarpCheck", "-InputFilter", "Quantized", "-Downsample", "4", "-Channels", "TEM"]
#: Job ids of warp checks are the capture's id with this suffix (<state>/jobs/<id>.warpcheck.json).
WARP_CHECK_JOB_SUFFIX = ".warpcheck"
REMINDER_AFTER = timedelta(hours=24)
HELD = ("needs_org", "needs_volume")
TERMINAL = ("ignored", "excluded", "failed", "done")
RESOLVING = ("complete", *HELD)
#: An answer also reopens an excluded capture (its volume may have left exclude.json); if the volume is still
#: excluded, resolving excludes it again.
ANSWERABLE = (*RESOLVING, "excluded")
EXACT_MATCH = "exact-match"
#: approvedBySlackUserId for a volume created with no Slack answer (a known lab with no volume yet; James: existing
#: labs need no approval). Identity refuses it on organizational units, which always need a person's approval.
AUTO_APPROVER = "capture-watcher:auto"
NEW_LAB_LABEL = "New lab"
#: James's wording (2026-12-10) for a lab that matches no organization.
UNKNOWN_LAB_QUESTION = "I don't recognize this lab. Is it a new one, or does it belong to a lab I already know?"
NEW_VOLUME_LABEL = "New volume"
#: How long after ``done`` a capture's reports (WarpCheck, and TranslateReports before 2026-12-12) are re-read for new capture warnings: a section rebuilt by
#: hand never passes through _finish again, and James wants the lab told whenever warping shows up (2026-12-11:
#: "When these indicators show up the humans need to be told").
WARNING_RECHECK = timedelta(days=14)


def utc_now() -> datetime:
    return datetime.now(UTC)


def iso(t: datetime) -> str:
    return t.astimezone(UTC).isoformat(timespec="seconds")


def parse_iso(s: str) -> datetime:
    return datetime.fromisoformat(s)


class RetryLater(RuntimeError):
    """Something the capture needs is not readable now (a share, VolumeData.xml); the next poll retries."""


def argv_value(args: list[str]) -> str:
    """A choice value: the JSON argv array the bot appends to ``answer <id> --by <user>``."""
    return json.dumps(args)


class Watcher:
    """One watcher over a state folder. Call :meth:`poll_once` every poll interval while holding the lock."""

    config: Config
    store: StateStore
    identity: IdentityApi | None
    clock: Callable[[], datetime]
    publisher: TransitionPublisher | None
    _orgs: list[dict[str, Any]] | None
    _captures: dict[str, Capture]
    _now: datetime

    def __init__(
        self,
        config: Config,
        identity: IdentityApi | None,
        clock: Callable[[], datetime] = utc_now,
        publisher: TransitionPublisher | None = None,
    ) -> None:
        self.config = config
        self.store = StateStore(config.state_path)
        self.identity = identity
        self.clock = clock
        self.publisher = publisher
        self._orgs = None
        self._captures = {}
        self._now = clock()

    # ------------------------------------------------------------------ poll
    def poll_once(self) -> None:
        """Run one poll over the drop roots and every capture in state."""
        self._now = self.clock()
        self._orgs = None
        self._captures = self.store.load_all_captures()
        self.store.load_exclude()  # creates the empty list on the first poll
        first = not self.store.first_run_done()
        for found in discover(self.config.drop_roots):
            self._record_found(found, first)
        if first:
            self.store.mark_first_run_done(iso(self._now))
            log.info("first run: %d existing captures recorded as ignored", len(self._captures))
            return
        self._apply_answers()
        for rec in list(self._captures.values()):
            if rec["status"] not in TERMINAL:
                self._advance(rec)
            elif rec["status"] == "done" and self._recently_done(rec):
                self._emit_new_warnings(rec)

    def _record_found(self, found: Found, first: bool) -> None:
        rec = self._captures.get(found.id)
        if rec is not None:
            if os.path.normpath(rec["path"]) != os.path.normpath(str(found.path)):
                log.warning("capture id %s already names %s; skipping %s", found.id, rec["path"], found.path)
            return
        rec = {
            "id": found.id,
            "path": str(found.path),
            "idoc": str(found.idoc),
            "first_seen": iso(self._now),
            "status": "",
            "tiles_listed": 0,
            "tiles_present": 0,
            "sizes": {},
            "metadata": {},
            "override": {},
            "lab": "",
            "org": None,
            "volume": None,
            "section": None,
            "job": None,
            "history": [],
        }
        self._captures[found.id] = rec
        if first:
            self._set_status(rec, "ignored", "present at first start")
        else:
            self._set_status(rec, "copying", "found")

    def _advance(self, rec: Capture) -> None:
        """Move one capture as far as it can go in this poll."""
        for _ in range(12):
            before = rec["status"]
            try:
                match before:
                    case "copying":
                        self._check_complete(rec)
                    case "complete" | "needs_org" | "needs_volume":
                        self._resolve(rec)
                    case "ready":
                        self._queue(rec)
                    case "queued" | "importing":
                        self._check_job(rec)
                    case "built":
                        self._register(rec)
                    case "registered":
                        self._finish(rec)
                    case _:
                        return
            except (IdentityUnavailable, RetryLater) as e:
                self._note_wait(rec, str(e))
                return
            if rec["status"] == before or rec["status"] in TERMINAL:
                return

    def _note_wait(self, rec: Capture, reason: str) -> None:
        """Log why a capture can't move, and record it in history once per distinct reason."""
        log.warning("capture %s waits: %s", rec["id"], reason)
        note = f"waiting: {reason}"
        history = rec.setdefault("history", [])
        if history and history[-1].get("note") == note:
            return
        history.append({"at": iso(self._now), "status": rec["status"], "note": note})
        self.store.save_capture(rec)

    # ------------------------------------------------------------- transitions
    def _set_status(self, rec: Capture, status: str, note: str = "") -> None:
        """Record a transition in history, save the record and publish it."""
        old = rec.get("status")
        rec["status"] = status
        entry = {"at": iso(self._now), "status": status, "note": note}
        rec.setdefault("history", []).append(entry)
        self.store.save_capture(rec)
        log.info("capture %s: %s -> %s %s", rec["id"], old or "-", status, note)
        if self.publisher is not None:
            self.publisher.publish(rec["id"], {"id": rec["id"], **entry})

    def _emit(
        self,
        rec: Capture,
        etype: str,
        summary: str,
        choices: list[dict[str, str]] | None = None,
        suggested: str | None = None,
        image: str | None = None,
    ) -> None:
        """Write a Slack event; ``suggested`` names the choice to offer as a Yes/No first (its label); ``image`` is an
        https URL of an image the bot links in the thread."""
        event: dict[str, Any] = {"type": etype, "capture": rec["id"], "summary": summary, "choices": choices or []}
        if suggested is not None:
            event["suggested"] = suggested
        if image is not None:
            event["image"] = image
        self.store.write_event(event)

    def _fail(self, rec: Capture, reason: str) -> None:
        self._set_status(rec, "failed", reason)
        self._emit(rec, "failed", f"{rec['id']}: failed: {reason}")

    def _hold(
        self,
        rec: Capture,
        status: str,
        summary: str,
        choices: Callable[[], list[dict[str, str]]],
        suggested: str | None = None,
    ) -> None:
        """Hold a capture; ask on entering the hold, and again every 24 h while it stays held.

        ``choices`` is called only when an event is written (it may read every volume's VolumeData.xml).
        """
        asked = rec.get("asked_at")
        entering = rec["status"] != status
        if entering:
            self._set_status(rec, status, summary)
        elif asked and self._now - parse_iso(asked) < REMINDER_AFTER:
            return
        prefix = "" if entering or not asked else "Reminder: "
        self._emit(rec, status, prefix + summary, choices(), suggested)
        rec["asked_at"] = iso(self._now)
        self.store.save_capture(rec)

    # ------------------------------------------------------------ completeness
    def _check_complete(self, rec: Capture) -> None:
        """Complete when every listed tile exists and every size matches the previous poll."""
        folder = Path(rec["path"])
        idoc = Path(rec["idoc"])
        try:
            names = read_image_names(idoc)
            sizes: dict[str, int] = {idoc.name: idoc.stat().st_size}
        except OSError as e:
            log.warning("capture %s: cannot read %s: %s", rec["id"], idoc, e)
            return
        present = 0
        for name in names:
            try:
                sizes[name] = (folder / name).stat().st_size
                present += 1
            except OSError:
                continue
        previous = rec.get("sizes") or {}
        changed = (sizes, len(names), present) != (previous, rec.get("tiles_listed"), rec.get("tiles_present"))
        rec["sizes"] = sizes
        rec["tiles_listed"] = len(names)
        rec["tiles_present"] = present
        if names and present == len(names) and sizes == previous:
            self._read_metadata(rec)
            self._set_status(rec, "complete", f"{present} tiles, sizes stable")
            self._emit(rec, "arrived", self._arrived_summary(rec))
        elif changed:
            self.store.save_capture(rec)

    def _arrived_summary(self, rec: Capture) -> str:
        """The top-level Slack line (James's wording): the capture's folders joined by spaces, and the tile count."""
        return f"New capture, {rec['id'].replace('__', ' ')}, {rec['tiles_listed']} tiles."

    def _read_metadata(self, rec: Capture) -> None:
        name = Path(rec["idoc"]).stem
        fields, _source = read_metadata(Path(rec["path"]), name)
        rec["metadata"] = fields
        rec["lab"] = (rec.get("override") or {}).get("lab") or investigator(fields)

    # ------------------------------------------------------------- resolution
    def _org_units(self) -> list[dict[str, Any]]:
        if self._orgs is None:
            if self.identity is None:
                raise IdentityUnavailable("Identity is not configured")
            self._orgs = self.identity.list_org_units()
        return self._orgs

    def _org_by_id(self, org_id: Any) -> dict[str, Any] | None:
        for o in self._org_units():
            if str(o.get(idn.F_ORG_ID)) == str(org_id):
                return o
        return None

    def _orgs_matching(self, name: str) -> list[dict[str, Any]]:
        key = vol.normalize_org_name(name)
        if not key:
            return []
        return [o for o in self._org_units() if vol.normalize_org_name(str(o.get(idn.F_ORG_NAME, ""))) == key]

    def _resolve(self, rec: Capture) -> None:
        """Resolve organization, volume and section; hold, exclude or fail when that is not possible."""
        self._read_metadata(rec)
        org = self._resolve_org(rec)
        if org is None:
            return
        rec["org"] = {**(rec.get("org") or {}), "id": org.get(idn.F_ORG_ID), "name": org.get(idn.F_ORG_NAME)}
        volume = self._resolve_volume(rec, org)
        if volume is None:
            return
        section = self._resolve_section(rec, volume)
        if section is None:
            return
        rec["volume"] = volume
        rec["section"] = section
        self._folder_remember(rec, org, volume)
        kind = "new volume" if volume["new"] else "volume"
        self._set_status(rec, "ready", f"{kind} {volume['name']} ({volume['dir']}), section {section}")

    def _map_lookup(self, lab: str) -> dict[str, Any] | None:
        lab_map = self.store.load_lab_map()
        if lab in lab_map:
            return lab_map[lab]
        key = " ".join(lab.split()).lower()
        for k, v in lab_map.items():
            if " ".join(k.split()).lower() == key:
                return v
        return None

    def _map_add(self, keys: list[str], org: dict[str, Any], by: str) -> None:
        """Add lab-map entries for each non-empty key not already mapped to this organization."""
        lab_map = self.store.load_lab_map()
        changed = False
        for k in dict.fromkeys(k.strip() for k in keys if k and k.strip()):
            entry = lab_map.get(k)
            if entry and str(entry.get("org_id")) == str(org.get(idn.F_ORG_ID)):
                continue
            lab_map[k] = {
                "org_id": org.get(idn.F_ORG_ID),
                "org_name": org.get(idn.F_ORG_NAME),
                "by": by,
                "at": iso(self._now),
            }
            changed = True
        if changed:
            self.store.save_lab_map(lab_map)

    @staticmethod
    def _folder_key(rec: Capture) -> str:
        """The capture's parent folder, drop-relative (``Dominic`` for ``Dominic/2616567``); empty at the top."""
        return "/".join(str(rec["id"]).split("__")[:-1])

    def _folder_entry(self, rec: Capture) -> dict[str, Any] | None:
        key = self._folder_key(rec)
        return self.store.load_folder_map().get(key) if key else None

    def _folder_remember(self, rec: Capture, org: dict[str, Any], volume: dict[str, Any]) -> None:
        """After a person's answer, remember the folder's organization and volume for its later captures (James)."""
        by = (rec.get("override") or {}).get("by")
        key = self._folder_key(rec)
        if not by or not key:
            return
        folder_map = self.store.load_folder_map()
        folder_map[key] = {
            "org_id": org.get(idn.F_ORG_ID),
            "org_name": org.get(idn.F_ORG_NAME),
            "volume": {k: volume[k] for k in ("name", "dir", "url", "new")},
            "by": str(by),
            "at": iso(self._now),
        }
        self.store.save_folder_map(folder_map)

    def _answered_map_keys(self, rec: Capture) -> list[str]:
        return [investigator(rec.get("metadata") or {}), rec.get("lab") or ""]

    def _resolve_org(self, rec: Capture) -> dict[str, Any] | None:
        """Return the capture's allowed organization, or hold/fail it and return ``None``."""
        ov: dict[str, Any] = rec.setdefault("override", {})
        lab: str = rec.get("lab") or ""
        by: str = ov.get("by") or ""
        if ov.get("org_id") is not None:
            org = self._org_by_id(ov["org_id"])
            if org is not None and org.get(idn.F_ORG_ALLOWED):
                self._map_add(self._answered_map_keys(rec), org, by)
                return org
            self._ask_org(rec, f"organization {ov['org_id']} is not allowed for the watcher")
            return None
        if ov.get("new_lab"):
            return self._resolve_new_lab(rec, ov)
        folder = self._folder_entry(rec)
        if folder is not None:
            org = self._org_by_id(folder.get("org_id"))
            if org is not None and org.get(idn.F_ORG_ALLOWED):
                return org
        entry = self._map_lookup(lab) if lab else None
        if entry is not None:
            org = self._org_by_id(entry.get("org_id"))
            if org is not None and org.get(idn.F_ORG_ALLOWED):
                if by:  # a --lab correction: the original Investigator maps here too
                    self._map_add(self._answered_map_keys(rec), org, by)
                return org
            self._ask_org(rec, f"lab {lab} maps to organization {entry.get('org_name')}, which is not allowed")
            return None
        matches = self._orgs_matching(lab)
        if len(matches) == 1:
            org = matches[0]
            self._map_add([lab], org, EXACT_MATCH)
            if by:
                self._map_add(self._answered_map_keys(rec), org, by)
            if org.get(idn.F_ORG_ALLOWED):
                return org
            self._ask_org(rec, f"Which lab? {org.get(idn.F_ORG_NAME)} is not allowed for the watcher.")
            return None
        if len(matches) > 1:
            self._ask_org(rec, f"Which lab? {lab} matches {len(matches)} organizations.")
        else:
            self._ask_org(rec, UNKNOWN_LAB_QUESTION)
        return None

    def _resolve_new_lab(self, rec: Capture, ov: dict[str, Any]) -> dict[str, Any] | None:
        """A new lab answer: use an allowed unit of that name, else create it with its owner."""
        name: str = ov["new_lab"]
        by: str = ov.get("by") or ""
        allowed = [o for o in self._orgs_matching(name) if o.get(idn.F_ORG_ALLOWED)]
        if len(allowed) == 1:
            self._map_add(self._answered_map_keys(rec), allowed[0], by)
            return allowed[0]
        if not ov.get("owner_email"):
            self._ask_org(rec, f"Which lab? Waiting for Identity to allow new lab {name}.")
            return None
        if self.identity is None:
            raise IdentityUnavailable("Identity is not configured")
        result = self.identity.create_org_unit(name, ov["owner_email"], by)
        body = result.body if isinstance(result.body, dict) else {}
        if result.status in (200, 201):
            org_id = body.get(idn.F_ORG_ID)
            self._orgs = None
            org = self._org_by_id(org_id) if org_id is not None else None
            if org is None:
                org = {idn.F_ORG_ID: org_id, idn.F_ORG_NAME: name, idn.F_ORG_ALLOWED: True, idn.F_ORG_VOLUMES: []}
            owner = body.get(idn.F_ORG_OWNER)
            rec["org"] = {"id": org.get(idn.F_ORG_ID), "name": org.get(idn.F_ORG_NAME)}
            if owner:
                rec["org"]["owner"] = str(owner)
            verb = "created" if result.status == 201 else "already existed"
            rec.setdefault("history", []).append(
                {"at": iso(self._now), "status": rec["status"], "note": f"organization {name} {verb}, owner set"}
            )
            self._map_add(self._answered_map_keys(rec), org, by)
            return org
        if result.status == 422:
            ov.pop("owner_email", None)
            reason = str(body.get(idn.F_ERROR) or "")
            text = {
                idn.UNKNOWN_OWNER: "the owner email has no Identity account",
                idn.INVALID_OWNER_EMAIL: "Identity says the owner email isn't a valid address",
            }.get(reason, "Identity refused it")
            self._ask_org(rec, f"New lab {name}: {text}; which owner email should I use?", force=True)
            return None
        if result.status in (400, 409):
            detail = idn.error_text(result.body).replace(ov.get("owner_email") or "\0", "(owner)")
            self._fail(rec, f"Identity refused new lab {name} ({result.status}): {detail}")
            return None
        raise IdentityUnavailable(f"POST organizationalUnits answered {result.status}")

    def _ask_org(self, rec: Capture, question: str, force: bool = False) -> None:
        """Hold in ``needs_org`` with a choice per allowed organization plus "new lab".

        ``question`` is posted as is, one bullet under the capture's "New capture" line.
        """
        choices = [
            {"label": str(o.get(idn.F_ORG_NAME)), "value": argv_value(["--org", str(o.get(idn.F_ORG_ID))])}
            for o in sorted(self._org_units(), key=lambda o: str(o.get(idn.F_ORG_NAME, "")).lower())
            if o.get(idn.F_ORG_ALLOWED)
        ]
        choices.append({"label": NEW_LAB_LABEL, "value": argv_value(["--new-lab"])})
        if force and rec["status"] == "needs_org":
            rec["asked_at"] = None
        self._hold(rec, "needs_org", question, lambda: choices)

    def _existing_volume(self, rec: Capture, v: dict[str, Any]) -> dict[str, Any] | None:
        url = str(v.get(idn.F_VOL_URL) or "")
        vdir = vol.dir_from_url(url, self.config.storage_url_pattern, self.config.storage_mount_pattern)
        if vdir is None:
            self._fail(rec, f"cannot derive a volume folder from {url}")
            return None
        return {"name": str(v.get(idn.F_VOL_NAME)), "dir": vdir, "url": url, "new": False}

    def _new_volume(self, folder: str, storage: int) -> dict[str, Any]:
        vdir, url = vol.new_volume_paths(
            folder, storage, self.config.storage_url_pattern, self.config.storage_mount_pattern
        )
        return {"name": folder, "dir": vdir, "url": url, "new": True}

    def _resolve_volume(self, rec: Capture, org: dict[str, Any]) -> dict[str, Any] | None:
        """Pick the volume: answer, single volume, new volume for none, or hold for several."""
        ov: dict[str, Any] = rec.get("override") or {}
        vols: list[dict[str, Any]] = list(org.get(idn.F_ORG_VOLUMES) or [])
        chosen: dict[str, Any] | None
        if ov.get("volume"):
            want = " ".join(str(ov["volume"]).split()).lower()
            hits = [v for v in vols if " ".join(str(v.get(idn.F_VOL_NAME, "")).split()).lower() == want]
            if len(hits) != 1:
                self._ask_volume(rec, org, vols, f"Which volume? No single volume is named {ov['volume']}.", force=True)
                return None
            chosen = self._existing_volume(rec, hits[0])
        elif ov.get("new_volume"):
            folder = vol.safe_folder_name(str(ov["new_volume"]))
            chosen = self._new_volume(folder, int(ov.get("storage") or self._default_storage(vols)))
        elif (remembered := self._remembered_volume(rec, org, vols)) is not None:
            chosen = remembered
        elif (match := self._folder_named_volume(rec, vols)) is not None:
            # James 2026-12-10: a volume named like the capture's folder is confirmed with Yes/No, even if it is the
            # lab's only volume; No shows every volume plus "New volume" (the bot's side).
            self._ask_volume(rec, org, vols, f"Does this go in volume {match}?", suggested=match)
            return None
        elif len(vols) == 1:
            chosen = self._existing_volume(rec, vols[0])
        elif not vols:
            folder = vol.lab_folder_name(str(ov.get("new_lab") or org.get(idn.F_ORG_NAME) or ""))
            if not folder:
                self._fail(rec, "cannot make a folder name for the new volume")
                return None
            chosen = self._new_volume(folder, int(ov.get("storage") or self.config.default_storage))
        else:
            self._ask_volume(rec, org, vols, f"Which volume? {org.get(idn.F_ORG_NAME)} has {len(vols)} volumes.")
            return None
        if chosen is None:
            return None
        if self._is_excluded(chosen):
            rec["volume"] = chosen
            self._set_status(rec, "excluded", f"volume {chosen['name']} is on the exclude list")
            return None
        return chosen

    def _remembered_volume(
        self, rec: Capture, org: dict[str, Any], vols: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        """The volume a person chose earlier for this capture's folder, if it still applies.

        Found in Identity by URL: that volume. A new volume the watcher hasn't registered yet: the remembered paths
        (registration is idempotent). Otherwise ``None`` and the normal rules apply.
        """
        entry = self._folder_entry(rec)
        if entry is None or str(entry.get("org_id")) != str(org.get(idn.F_ORG_ID)):
            return None
        want: dict[str, Any] = entry.get("volume") or {}
        url = str(want.get("url") or "").lower()
        for v in vols:
            if url and str(v.get(idn.F_VOL_URL) or "").lower() == url:
                return self._existing_volume(rec, v)
        if want.get("new") and want.get("dir") and want.get("url"):
            return {"name": str(want["name"]), "dir": str(want["dir"]), "url": str(want["url"]), "new": True}
        return None

    def _default_storage(self, vols: list[dict[str, Any]]) -> int:
        """Storage host of the organization's existing volumes, else the configured default."""
        return vol.default_storage(vols, self.config.storage_url_pattern, idn.F_VOL_URL, self.config.default_storage)

    def _is_excluded(self, volume: dict[str, Any]) -> bool:
        names = {" ".join(volume["name"].split()).lower(), vol.norm_dir(volume["dir"])}
        for entry in self.store.load_exclude():
            if " ".join(entry.split()).lower() in names or vol.norm_dir(entry) in names:
                return True
        return False

    def _reserved_sections(self, rec: Capture, vdir: str) -> set[int]:
        """Sections other captures in state already hold in this volume (in flight, done or failed)."""
        out: set[int] = set()
        for other in self._captures.values():
            if other["id"] == rec["id"] or other.get("section") is None or not other.get("volume"):
                continue
            if other["status"] in ("ignored", "excluded"):
                continue
            if vol.norm_dir(other["volume"]["dir"]) == vol.norm_dir(vdir):
                out.add(int(other["section"]))
        return out

    def _used_sections(self, rec: Capture, vdir: str) -> set[int]:
        try:
            on_disk = vol.used_sections_in_volume(vdir)
        except (OSError, SyntaxError) as e:  # ET.ParseError is a SyntaxError
            raise RetryLater(f"cannot read VolumeData.xml in {vdir}: {e}") from None
        return on_disk | self._reserved_sections(rec, vdir)

    def _next_free(self, rec: Capture, vdir: str) -> int:
        return max(self._used_sections(rec, vdir) | {0}) + 1

    def _default_section(self, rec: Capture, vdir: str) -> int:
        """The capture's block number when it is free in the volume (James: section = block number), else the next
        free number."""
        block = block_number(rec.get("metadata") or {})
        if block is not None and block not in self._used_sections(rec, vdir):
            return block
        return self._next_free(rec, vdir)

    def _resolve_section(self, rec: Capture, volume: dict[str, Any]) -> int | None:
        ov: dict[str, Any] = rec.get("override") or {}
        if ov.get("section") is not None:
            n = int(ov["section"])
            if n in self._used_sections(rec, volume["dir"]):
                org = self._org_by_id((rec.get("org") or {}).get("id")) or {}
                vols = list(org.get(idn.F_ORG_VOLUMES) or [])
                self._ask_volume(
                    rec, org, vols, f"Which volume? Section {n} is already used in {volume['name']}.", force=True
                )
                return None
            return n
        block = block_number(rec.get("metadata") or {})
        if block is not None and block in self._used_sections(rec, volume["dir"]):
            # Already in the volume (e.g. imported by hand): ask rather than import it again under a new number.
            org = self._org_by_id((rec.get("org") or {}).get("id")) or {}
            vols = list(org.get(idn.F_ORG_VOLUMES) or [])
            self._ask_volume(
                rec,
                org,
                vols,
                f"Section {block} (this capture's block) is already in {volume['name']}. Which volume?",
                force=True,
            )
            return None
        return self._default_section(rec, volume["dir"])

    def _ask_volume(
        self,
        rec: Capture,
        org: dict[str, Any],
        vols: list[dict[str, Any]],
        question: str,
        force: bool = False,
        suggested: str | None = None,
    ) -> None:
        """Hold in ``needs_volume``: a choice per volume (with its next free section) plus "new volume".

        ``suggested`` (a volume name) is listed first and named in the event, so the bot can ask Yes/No about it.
        """

        def choices() -> list[dict[str, str]]:
            out: list[dict[str, str]] = []
            for v in sorted(
                vols, key=lambda v: (v.get(idn.F_VOL_NAME) != suggested, str(v.get(idn.F_VOL_NAME, "")).lower())
            ):
                name = str(v.get(idn.F_VOL_NAME))
                vdir = vol.dir_from_url(
                    str(v.get(idn.F_VOL_URL) or ""), self.config.storage_url_pattern, self.config.storage_mount_pattern
                )
                args = ["--volume", name]
                if vdir is not None:
                    args += ["--section", str(self._default_section(rec, vdir))]
                out.append({"label": name, "value": argv_value(args)})
            storage = self._default_storage(vols)
            new_name = vol.lab_folder_name(str(org.get(idn.F_ORG_NAME) or "")) + "_" + self._now.strftime("%Y%m%d")
            new_args = ["--new-volume", new_name, "--storage", str(storage)]
            out.append({"label": NEW_VOLUME_LABEL, "value": argv_value(new_args)})
            return out

        if force and rec["status"] == "needs_volume":
            rec["asked_at"] = None
        self._hold(rec, "needs_volume", question, choices, suggested)

    def _folder_named_volume(self, rec: Capture, vols: list[dict[str, Any]]) -> str | None:
        """The one volume named like the capture's parent folder (case, spaces and ``_`` ignored), else ``None``."""
        parts = str(rec["id"]).split("__")
        if len(parts) < 2:
            return None

        def norm(name: str) -> str:
            return " ".join(name.replace("_", " ").split()).lower()

        hits = [str(v.get(idn.F_VOL_NAME)) for v in vols if norm(str(v.get(idn.F_VOL_NAME, ""))) == norm(parts[-2])]
        return hits[0] if len(hits) == 1 else None

    # ------------------------------------------------------------------ answers
    def _apply_answers(self) -> None:
        """Apply ``answers/<id>.json`` files written by the answer CLI, then delete them."""
        for path in self.store.pending_answers():
            ans = read_json(path) or {}
            cid = str(ans.get("capture") or path.stem)
            rec = self._captures.get(cid)
            if rec is None:
                log.warning("answer for unknown capture %s dropped", cid)
            elif rec["status"] not in ANSWERABLE:
                rec.setdefault("history", []).append(
                    {"at": iso(self._now), "status": rec["status"], "note": f"answer ignored in {rec['status']}"}
                )
                self.store.save_capture(rec)
            else:
                self._apply_answer(rec, ans)
            self.store.remove_answer(path)

    def _apply_answer(self, rec: Capture, ans: dict[str, Any]) -> None:
        ov: dict[str, Any] = rec.setdefault("override", {})
        kind = ans.get("kind")
        if kind in ("org", "new_lab", "lab"):
            for k in ("org_id", "new_lab", "owner_email", "storage", "volume", "new_volume", "section"):
                ov.pop(k, None)
        else:
            for k in ("volume", "new_volume", "section", "storage"):
                ov.pop(k, None)
        match kind:
            case "org":
                ov["org_id"] = ans["value"]
            case "new_lab":
                ov["new_lab"] = ans["value"]
                ov["owner_email"] = ans["owner_email"]
            case "lab":
                ov["lab"] = ans["value"]
            case "volume":
                ov["volume"] = ans["value"]
            case "new_volume":
                ov["new_volume"] = ans["value"]
        if ans.get("storage") is not None:
            ov["storage"] = int(ans["storage"])
        if ans.get("section") is not None:
            ov["section"] = int(ans["section"])
        ov["by"] = ans.get("by")
        ov["at"] = ans.get("at")
        rec["asked_at"] = None
        self._set_status(rec, "complete", f"answer by {ans.get('by')}: {describe_answer(ans)}")

    # --------------------------------------------------------------- jobs
    def _queue(self, rec: Capture) -> None:
        """Stage symlinks to the capture's files and write the job request."""
        section = int(rec["section"])
        stage_parent = self.config.staging_root / rec["id"]
        stage = stage_parent / str(section)
        try:
            link_capture_files(Path(rec["path"]), stage)
        except OSError as e:
            self._fail(rec, f"staging failed: {e}")
            return
        volume_dir = rec["volume"]["dir"]
        request = {
            "capture": rec["id"],
            "volume_dir": volume_dir,
            "staging_dir": str(stage_parent),
            "section": section,
            "command": [IMPORT_SCRIPT, volume_dir, str(stage_parent), "-Sections", str(section)],
        }
        req_path = self.store.job_request_path(rec["id"])
        write_json_atomic(req_path, request)
        rec["job"] = {"request": str(req_path), "result": None}
        self._set_status(rec, "queued", f"job {req_path.name}")
        self._emit(rec, "queued", f"{rec['id']}: importing as section {section} of {rec['volume']['name']}")

    def _check_job(self, rec: Capture) -> None:
        result = read_json(self.store.job_result_path(rec["id"]))
        if result is None:
            if rec["status"] == "queued" and self.store.job_started_path(rec["id"]).exists():
                self._set_status(rec, "importing", "the runner started the job")
            return
        rec["job"] = {**(rec.get("job") or {}), "result": result}
        code = result.get("exit")
        if code == 0:
            self._queue_warp_check(rec)
            self._set_status(rec, "built", f"import exit 0, log {result.get('log')}")
        else:
            self._fail(rec, f"import exit {code}, log {result.get('log')}")

    def _queue_warp_check(self, rec: Capture) -> None:
        """Write the warp spot-check job for a built section; the runner runs it after the import, under the same
        build lock. Its result is not waited on: the warnings it writes are posted when they appear."""
        job_id = rec["id"] + WARP_CHECK_JOB_SUFFIX
        request = {
            "capture": rec["id"],
            "volume_dir": rec["volume"]["dir"],
            "section": int(rec["section"]),
            "command": ["nornir-build", rec["volume"]["dir"], *WARP_CHECK_ARGS, "-Sections", str(rec["section"])],
        }
        req_path = self.store.job_request_path(job_id)
        # A rebuilt capture gets a fresh check: clear the last one's result and the runner's markers.
        started = self.store.job_started_path(job_id)
        for old in (self.store.job_result_path(job_id), started, started.with_suffix(".launched")):
            old.unlink(missing_ok=True)
        write_json_atomic(req_path, request)
        rec["warp_job"] = str(req_path)

    def _approver(self, rec: Capture) -> str:
        """The Slack user who approved this capture's target: the answer's --by, else the lab map entry's ``by``.

        A lab mapped by exact name match had no person approve it, so the volume is created as ``AUTO_APPROVER``.
        """
        by = (rec.get("override") or {}).get("by")
        if by:
            return str(by)
        entry = self._map_lookup(rec.get("lab") or "") or {}
        entry_by = entry.get("by")
        return str(entry_by) if entry_by and entry_by != EXACT_MATCH else AUTO_APPROVER

    def _register(self, rec: Capture) -> None:
        """Register a new volume once its VikingXML URL answers 200; an existing volume needs no Identity write."""
        volume = rec["volume"]
        if not volume.get("new"):
            self._finish(rec)
            return
        if self.identity is None:
            raise IdentityUnavailable("Identity is not configured")
        if not self.identity.url_answers_200(volume["url"]):
            log.info("capture %s: %s is not served yet", rec["id"], volume["url"])
            return
        org = rec.get("org") or {}
        description = f"{org.get('name')} TEM captures (capture-watcher)"
        result = self.identity.create_volume(
            org.get("id"), volume["name"], description, volume["url"], self._approver(rec)
        )
        body = result.body if isinstance(result.body, dict) else {}
        if result.status in (200, 201):
            created = "registered" if result.status == 201 else "was already registered"
            self._set_status(rec, "registered", f"volume {volume['name']} {created} (id {body.get(idn.F_VOL_ID)})")
            self._finish(rec)
            return
        reasons = {
            400: "bad request",
            409: "the URL or the volume name is already registered",
            403: "the organization is not allowed",
            422: "Identity could not fetch or parse the VikingXML",
        }
        if result.status in reasons:
            detail = idn.error_text(result.body)
            self._fail(rec, f"registration refused ({result.status}, {reasons[result.status]}): {detail}")
            return
        raise IdentityUnavailable(f"POST volumes answered {result.status}")

    def _finish(self, rec: Capture) -> None:
        volume = rec["volume"]
        parts = [f"{rec['id']}: section {rec['section']} of {volume['name']} built"]
        if volume.get("new"):
            parts.append(f"new volume {volume['url']}")
        owner = (rec.get("org") or {}).get("owner")
        if owner == "invited":
            parts.append("the lab owner was emailed an invitation to register")
        elif owner:
            parts.append(f"owner {owner}")
        self._emit_new_warnings(rec)
        self._set_status(rec, "done", "")
        self._emit(rec, "done", ", ".join(parts))

    def _recently_done(self, rec: Capture) -> bool:
        """True while the capture's last ``done`` is within :data:`WARNING_RECHECK`."""
        done_at = [h["at"] for h in rec.get("history", []) if h.get("status") == "done"]
        return bool(done_at) and self._now - parse_iso(done_at[-1]) < WARNING_RECHECK

    def _emit_new_warnings(self, rec: Capture) -> None:
        """Emit each capture warning not posted before. ``rec["warned"]`` keeps a digest of every one sent, so a
        restart or a rebuild that writes the same warning stays quiet, and a new or changed one is posted."""
        warned: list[str] = rec.setdefault("warned", [])
        new = False
        for text, image in self._capture_warnings(rec):
            digest = hashlib.sha256(f"{text}\n{image or ''}".encode()).hexdigest()[:16]
            if digest in warned:
                continue
            warned.append(digest)
            new = True
            self._emit(rec, "capture_warning", f"{rec['id']}: {text}", image=image)
        if new:
            self.store.save_capture(rec)

    def _capture_warnings(self, rec: Capture) -> list[tuple[str, str | None]]:
        """Capture-quality warnings written for this section (``capture_warnings`` in its WarpCheck report, e.g.
        tissue warping between captures; James, 2026-12-11: report it to Slack for new captures, with the image).
        TranslateReports carried them until the warp test became its own pipeline (2026-12-12); older ones still do.

        Returns ``(text, image URL or None)``; the image is served beside the report under the volume's URL.
        """
        volume = rec["volume"]
        vdir = Path(volume["dir"])
        base = str(volume.get("url") or "").rsplit("/", 1)[0]
        section = int(rec["section"])
        out: list[tuple[str, str | None]] = []
        seen: set[Path] = set()
        for name in {str(section), f"{section:04d}"}:
            reports = [*vdir.glob(f"*/{name}/*/*_WarpCheck.json"), *vdir.glob(f"*/{name}/*/*_TranslateReport.json")]
            for report in sorted(reports):
                if report in seen:
                    continue
                seen.add(report)
                data = read_json(report) or {}
                warnings = [str(w) for w in data.get("capture_warnings") or []]
                if not warnings:
                    continue
                image = data.get("warp_image")
                url = None
                if image and base and (report.parent / str(image)).is_file():
                    rel = (report.parent / str(image)).relative_to(vdir).as_posix()
                    url = f"{base}/{quote(rel)}"
                out.extend((w, url) for w in warnings)
        return out


def describe_answer(ans: dict[str, Any]) -> str:
    """The answer as CLI options, with the owner email replaced by "owner set"."""
    flag = {"org": "--org", "new_lab": "--new-lab", "lab": "--lab", "volume": "--volume", "new_volume": "--new-volume"}
    parts = [flag.get(str(ans.get("kind")), str(ans.get("kind"))), str(ans.get("value"))]
    if ans.get("owner_email"):
        parts.append("(owner set)")
    if ans.get("storage") is not None:
        parts += ["--storage", str(ans["storage"])]
    if ans.get("section") is not None:
        parts += ["--section", str(ans["section"])]
    return " ".join(parts)


def link_capture_files(capture_dir: Path, stage: Path) -> None:
    """Make ``stage`` hold a symlink to every file in ``capture_dir`` (no copies; existing correct links kept)."""
    stage.mkdir(parents=True, exist_ok=True)
    for entry in os.scandir(capture_dir):
        if not entry.is_file():
            continue
        target = os.path.abspath(entry.path)
        link = stage / entry.name
        if link.is_symlink():
            if os.readlink(link) == target:
                continue
            link.unlink()
        elif link.exists():
            raise OSError(f"{link} exists and is not a symlink")
        os.symlink(target, link)
