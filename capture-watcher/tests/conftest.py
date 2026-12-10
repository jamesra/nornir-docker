"""Shared fixtures: temp drop/state/staging/storage folders, a fake Identity, a fake clock."""

import json
import os
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from capture_watcher.config import Config
from capture_watcher.identity import ApiResult
from capture_watcher.state import StateStore
from capture_watcher.watcher import Watcher

URL_PATTERN = "https://storage{N}.example.org"


def symlinks_work(tmp: Path) -> bool:
    """True when this OS user may create symlinks (Windows needs developer mode or admin)."""
    target = tmp / "_symlink_probe_target"
    link = tmp / "_symlink_probe_link"
    target.write_text("x")
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        return False
    finally:
        target.unlink()
    link.unlink()
    return True


@dataclass
class FakeIdentity:
    """In-memory Identity: org units, volume/org POST answers, served URLs, and a call log."""

    orgs: list[dict[str, Any]] = field(default_factory=list)
    served: set[str] = field(default_factory=set)
    volume_status: int = 201
    org_status: int = 201
    org_body: dict[str, Any] = field(default_factory=dict)
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    list_calls: int = 0

    def add_org(self, org_id: int, name: str, allowed: bool = True, volumes: list[dict[str, Any]] | None = None) -> None:
        self.orgs.append({"organizationalUnitId": org_id, "name": name, "allowed": allowed, "volumes": volumes or []})

    def list_org_units(self) -> list[dict[str, Any]]:
        self.list_calls += 1
        return json.loads(json.dumps(self.orgs))

    def create_org_unit(self, name: str, owner_email: str, approved_by: str) -> ApiResult:
        self.calls.append(("org", {"name": name, "ownerEmail": owner_email, "approvedBySlackUserId": approved_by}))
        if self.org_status in (200, 201):
            new_id = 900 + len(self.orgs)
            self.add_org(new_id, name)
            body = {"organizationalUnitId": new_id, "created": self.org_status == 201, **self.org_body}
            return ApiResult(self.org_status, body)
        return ApiResult(self.org_status, self.org_body)

    def create_volume(
        self, org_id: Any, name: str, description: str, viking_xml_url: str, approved_by: str
    ) -> ApiResult:
        self.calls.append(
            ("volume", {"org": org_id, "name": name, "url": viking_xml_url, "approvedBySlackUserId": approved_by})
        )
        body = {"volumeId": 77, "annotationContextId": 5, "created": self.volume_status == 201}
        if self.volume_status in (200, 201):
            return ApiResult(self.volume_status, body)
        return ApiResult(self.volume_status, {"error": f"refused-{self.volume_status}"})

    def url_answers_200(self, url: str) -> bool:
        return url in self.served


class FakeClock:
    """A settable UTC clock."""

    now: datetime

    def __init__(self) -> None:
        self.now = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw: float) -> None:
        self.now += timedelta(**kw)


@dataclass
class Env:
    """A watcher world in a temp folder."""

    tmp: Path
    drop: Path
    config: Config
    identity: FakeIdentity
    clock: FakeClock

    @property
    def store(self) -> StateStore:
        return StateStore(self.config.state_path)

    def watcher(self) -> Watcher:
        return Watcher(self.config, self.identity, clock=self.clock)

    def storage(self, n: int) -> Path:
        return Path(self.config.storage_mount_pattern.format(N=n))

    def capture(
        self,
        rel: str,
        tiles: dict[str, int] | None = None,
        listed: list[str] | None = None,
        meta: dict[str, str] | None = None,
        meta_format: str = "json",
    ) -> Path:
        """Make a capture folder ``<drop>/<rel>`` with an idoc listing ``listed`` and the ``tiles`` present."""
        tiles = {"001.tif": 10, "002.tif": 10} if tiles is None else tiles
        listed = list(tiles) if listed is None else listed
        folder = self.drop / rel
        folder.mkdir(parents=True, exist_ok=True)
        name = folder.name
        idoc = "PixelSpacing = 21.8\n\n" + "".join(f"[Image = {t}]\nStagePosition = 0 0\n\n" for t in listed)
        (folder / f"{name}.idoc").write_text(idoc, encoding="utf-8")
        for t, size in tiles.items():
            (folder / t).write_bytes(b"\0" * size)
        if meta is not None:
            if meta_format == "json":
                (folder / f"{name}.json").write_text(json.dumps(meta), encoding="utf-8")
            else:
                (folder / f"{name}.txt").write_text("".join(f"{k}: {v}\n" for k, v in meta.items()), encoding="utf-8")
        return folder

    def outbox(self) -> list[dict[str, Any]]:
        out = self.store.outbox_dir
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(out.glob("*.json"))] if out.is_dir() else []

    def rec(self, cid: str) -> dict[str, Any]:
        rec = self.store.load_capture(cid)
        assert rec is not None
        return rec

    def volume_data(self, vdir: Path, sections: list[int]) -> None:
        vdir.mkdir(parents=True, exist_ok=True)
        body = "".join(f'  <Section Name="{n:04d}" Number="{n}" Path="{n:04d}"/>\n' for n in sections)
        (vdir / "VolumeData.xml").write_text(
            f'<?xml version="1.0"?>\n<Volume xmlns="urn:nornir" Name="v">\n{body}</Volume>\n', encoding="utf-8"
        )

    def authorize(self, *users: str) -> None:
        (self.config.state_path / "authorized.json").parent.mkdir(parents=True, exist_ok=True)
        (self.config.state_path / "authorized.json").write_text(json.dumps(list(users)), encoding="utf-8")

    def result(self, cid: str, code: int) -> None:
        path = self.store.job_result_path(cid)
        path.write_text(json.dumps({"exit": code, "log": f"/logs/{cid}.log", "started": "s", "finished": "f"}))


@pytest.fixture
def env(tmp_path: Path) -> Env:
    """A fresh world whose first run is already done (so new captures are imported)."""
    drop = tmp_path / "drop"
    drop.mkdir()
    storage_pattern = (tmp_path / "storage{N}").as_posix()
    cfg = Config(
        drop_roots=[str(drop)],
        state_dir=str(tmp_path / "state"),
        staging_dir=str(tmp_path / "work" / "capture-staging"),
        storage_mount_pattern=storage_pattern,
        storage_url_pattern=URL_PATTERN,
    )
    e = Env(tmp_path, drop, cfg, FakeIdentity(), FakeClock())
    e.store.mark_first_run_done("2026-12-01T00:00:00+00:00")
    return e


@pytest.fixture
def needs_symlinks(tmp_path: Path) -> None:
    if not symlinks_work(tmp_path):
        pytest.skip("this OS user cannot create symlinks")
