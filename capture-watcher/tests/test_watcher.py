"""Watcher poll tests over temp folders with a fake Identity and a fake clock."""

import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import pytest

from capture_watcher import volumes as vol
from capture_watcher import watcher as watcher_mod
from capture_watcher.cli import build_parser

if TYPE_CHECKING:
    from conftest import Env

MARC = {"Investigator": "Marc", "Block": "B1", "Notes": "first"}


def vol_entry(n: int, folder: str, vid: int = 1, name: str | None = None) -> dict[str, Any]:
    return {
        "volumeId": vid,
        "name": name or folder,
        "vikingXmlUrl": f"https://storage{n}.example.org/{quote(folder)}/Mosaic.VikingXML",
    }


def poll(env: Env, times: int = 1) -> None:
    for _ in range(times):
        env.watcher().poll_once()


def answer(env: Env, cid: str, *argv: str, by: str = "U1") -> None:
    """Write an answer through the real CLI parser and validation (as the bot does)."""
    from capture_watcher.cli import cmd_answer

    args = build_parser().parse_args(["answer", cid, "--by", by, *argv])
    assert cmd_answer(env.config, args) == 0


def types(env: Env) -> list[str]:
    return [e["type"] for e in env.outbox()]


# ---------------------------------------------------------------- first run
def test_first_run_ignores_existing_captures(env: Env) -> None:
    (env.config.state_path / "first_run").unlink()
    env.capture("Marc/old1", meta=MARC)
    env.capture("Marc/a/b/old2", meta=MARC)
    poll(env, 3)
    assert env.rec("Marc__old1")["status"] == "ignored"
    assert env.rec("Marc__a__b__old2")["status"] == "ignored"
    assert env.outbox() == [] and env.identity.list_calls == 0
    env.capture("Marc/new", meta=MARC)
    poll(env)
    assert env.rec("Marc__new")["status"] == "copying"
    assert env.rec("Marc__old1")["status"] == "ignored"


def test_first_run_with_no_state_dir(env: Env) -> None:
    import shutil

    shutil.rmtree(env.config.state_path)
    env.capture("Marc/old", meta=MARC)
    poll(env)
    assert env.rec("Marc__old")["status"] == "ignored"


def test_depth_limit(env: Env) -> None:
    env.capture("Marc/a/b/c/too_deep", meta=MARC)
    env.capture("Marc/a/b/c", meta=MARC)
    poll(env)
    assert env.store.load_capture("Marc__a__b__c") is not None
    assert env.store.load_capture("Marc__a__b__c__too_deep") is None


# -------------------------------------------------------------- completeness
def test_complete_needs_stable_sizes(env: Env) -> None:
    folder = env.capture("Marc/c1", meta=MARC)
    poll(env)
    rec = env.rec("Marc__c1")
    assert rec["status"] == "copying" and rec["tiles_listed"] == 2 and rec["tiles_present"] == 2
    (folder / "002.tif").write_bytes(b"\0" * 20)  # still growing
    poll(env)
    assert env.rec("Marc__c1")["status"] == "copying"
    poll(env)
    assert env.rec("Marc__c1")["status"] != "copying"
    assert types(env)[0] == "arrived"
    assert env.outbox()[0]["summary"] == "New capture, Marc c1, 2 tiles."  # James's wording, 2026-12-10


def test_missing_tile_holds_copying(env: Env) -> None:
    folder = env.capture("Marc/c1", tiles={"001.tif": 5}, listed=["001.tif", "002.tif"], meta=MARC)
    poll(env, 3)
    rec = env.rec("Marc__c1")
    assert rec["status"] == "copying" and rec["tiles_present"] == 1 and rec["tiles_listed"] == 2
    (folder / "002.tif").write_bytes(b"\0" * 5)
    poll(env)
    assert env.rec("Marc__c1")["status"] == "copying"  # first poll that sees it complete
    poll(env)
    assert env.rec("Marc__c1")["status"] != "copying"


# ---------------------------------------------------------------- metadata
@pytest.mark.parametrize("fmt", ["json", "txt"])
def test_metadata_formats(env: Env, fmt: str) -> None:
    env.identity.add_org(1, "Marc Lab", volumes=[vol_entry(2, "MarcVol"), vol_entry(2, "Other", 2)])
    env.capture("Marc/c1", meta=MARC, meta_format=fmt)
    poll(env, 2)
    rec = env.rec("Marc__c1")
    assert rec["metadata"] == MARC and rec["lab"] == "Marc"
    assert rec["org"]["id"] == 1  # exact match "Marc" ~ "Marc Lab"


# ------------------------------------------------------------------ lab map
def test_exact_match_adds_map_entry(env: Env, needs_symlinks: None) -> None:
    env.identity.add_org(1, "Marc Lab", volumes=[vol_entry(2, "MarcVol")])
    env.capture("Marc/c1", meta=MARC)
    poll(env, 2)
    assert env.store.load_lab_map()["Marc"]["by"] == "exact-match"
    assert env.rec("Marc__c1")["status"] == "queued"
    assert types(env) == ["arrived", "queued"]


def test_map_hit_runs_without_hold(env: Env, needs_symlinks: None) -> None:
    env.identity.add_org(5, "Smith Lab", volumes=[vol_entry(2, "SmithVol")])
    env.store.save_lab_map({"Dr. Smith": {"org_id": 5, "org_name": "Smith Lab", "by": "U1", "at": "x"}})
    env.capture("Smith/c1", meta={"Investigator": "dr. smith "})
    poll(env, 2)
    assert env.rec("Smith__c1")["status"] == "queued"


def test_volume_named_like_folder_is_confirmed(env: Env, needs_symlinks: None) -> None:
    """James 2026-12-10: "Does this go in volume Dominic?" even when it is the lab's only volume."""
    env.identity.add_org(1, "Marc Lab", volumes=[vol_entry(2, "Dominic")])
    env.capture("Dominic/2616567", meta=MARC)
    poll(env, 2)
    rec = env.rec("Dominic__2616567")
    assert rec["status"] == "needs_volume"
    ev = env.outbox()[-1]
    assert ev["summary"] == "Does this go in volume Dominic?" and ev["suggested"] == "Dominic"
    assert [c["label"] for c in ev["choices"]] == ["Dominic", "New volume"]
    answer(env, "Dominic__2616567", *json.loads(ev["choices"][0]["value"]))
    poll(env)
    assert env.rec("Dominic__2616567")["status"] == "queued"


def test_suggested_volume_listed_first(env: Env, needs_symlinks: None) -> None:
    env.identity.add_org(1, "Marc Lab", volumes=[vol_entry(2, "Alpha", 1), vol_entry(2, "zeta_set", 2)])
    env.capture("Zeta Set/c1", meta=MARC)
    poll(env, 2)
    ev = env.outbox()[-1]
    assert ev["suggested"] == "zeta_set" and [c["label"] for c in ev["choices"]] == ["zeta_set", "Alpha", "New volume"]


def test_lab_miss_asks_then_org_answer(env: Env, needs_symlinks: None) -> None:
    env.identity.add_org(1, "Marc Lab", volumes=[vol_entry(2, "MarcVol")])
    env.identity.add_org(2, "Test Lab", allowed=False)
    env.capture("Core/c1", meta={"Investigator": "Bryan"})
    poll(env, 2)
    rec = env.rec("Core__c1")
    assert rec["status"] == "needs_org"
    ev = env.outbox()[-1]
    assert ev["type"] == "needs_org" and ev["capture"] == "Core__c1"
    assert ev["summary"] == "I don't recognize this lab. Is it a new one, or does it belong to a lab I already know?"
    assert [c["label"] for c in ev["choices"]] == ["Marc Lab", "New lab"]
    assert [json.loads(c["value"]) for c in ev["choices"]] == [["--org", "1"], ["--new-lab"]]
    poll(env)  # held: no repeat
    assert types(env).count("needs_org") == 1
    answer(env, "Core__c1", *json.loads(ev["choices"][0]["value"]))
    poll(env)
    assert env.rec("Core__c1")["status"] == "queued"
    entry = env.store.load_lab_map()["Bryan"]
    assert entry["org_id"] == 1 and entry["by"] == "U1"


def test_lab_correction_answer_maps_original(env: Env, needs_symlinks: None) -> None:
    env.identity.add_org(1, "Marc Lab", volumes=[vol_entry(2, "MarcVol")])
    env.capture("Core/c1", meta={"Investigator": "Mrac"})
    poll(env, 2)
    answer(env, "Core__c1", "--lab", "Marc")
    poll(env)
    rec = env.rec("Core__c1")
    assert rec["status"] == "queued" and rec["lab"] == "Marc" and rec["metadata"]["Investigator"] == "Mrac"
    assert env.store.load_lab_map()["Mrac"]["by"] == "U1"


def test_no_investigator_asks(env: Env) -> None:
    env.identity.add_org(1, "Marc Lab")
    env.capture("Core/c1")
    poll(env, 2)
    assert env.rec("Core__c1")["status"] == "needs_org"


# ------------------------------------------------------------------ new lab
def test_new_lab_creates_org_and_volume(env: Env, needs_symlinks: None) -> None:
    env.identity.org_body = {"owner": "invited"}
    env.capture("Core/c1", meta={"Investigator": "Zed"})
    poll(env, 2)
    answer(env, "Core__c1", "--new-lab", "Zed Lab", "--owner-email", "zed@example.org", "--storage", "3")
    poll(env)
    rec = env.rec("Core__c1")
    assert rec["status"] == "queued" and rec["org"]["owner"] == "invited"
    assert env.identity.calls[0] == (
        "org",
        {"name": "Zed Lab", "ownerEmail": "zed@example.org", "approvedBySlackUserId": "U1"},
    )
    assert rec["volume"]["new"] and rec["volume"]["dir"] == env.storage(3).as_posix() + "/Zed/"
    assert env.store.load_lab_map()["Zed"]["by"] == "U1"
    env.result("Core__c1", 0)
    env.identity.served.add(rec["volume"]["url"])
    poll(env)
    assert env.rec("Core__c1")["status"] == "done"
    assert env.identity.calls[1][1]["approvedBySlackUserId"] == "U1"
    assert "emailed an invitation to register" in env.outbox()[-1]["summary"]
    for p in [*env.store.outbox_dir.glob("*.json"), *env.store.captures_dir.glob("*.json")]:
        if p.parent.name == "outbox":
            assert "zed@example.org" not in p.read_text(encoding="utf-8")
    assert not list(env.store.answers_dir.glob("*.json"))  # the applied answer (with the email) is gone


def test_new_lab_invalid_owner_email_asks_again(env: Env) -> None:
    """With invites (Identity, 2026-12-10), only a malformed email is refused; the bot asks for another."""
    env.identity.org_status = 422
    env.identity.org_body = {"error": "invalid_owner_email"}
    env.capture("Core/c1", meta={"Investigator": "Zed"})
    poll(env, 2)
    answer(env, "Core__c1", "--new-lab", "Zed", "--owner-email", "zed@example")
    poll(env)
    rec = env.rec("Core__c1")
    assert rec["status"] == "needs_org" and "owner_email" not in rec["override"]
    last = env.outbox()[-1]
    assert "isn't a valid address" in last["summary"] and "zed@example" not in json.dumps(env.outbox())


def test_new_lab_invite_email_failure_waits(env: Env) -> None:
    env.capture("Core/c1", meta={"Investigator": "Zed"})
    poll(env, 2)
    env.identity.org_status = 502
    env.identity.org_body = {"error": "invite_email_failed"}
    answer(env, "Core__c1", "--new-lab", "Zed", "--owner-email", "zed@example.org")
    poll(env)
    rec = env.rec("Core__c1")
    assert rec["status"] != "failed" and rec["override"].get("owner_email")  # kept: the same POST is retried
    assert "waiting" in rec["history"][-1]["note"]


def test_new_lab_unknown_owner_asks_again(env: Env) -> None:
    env.identity.org_status = 422
    env.identity.org_body = {"error": "unknown_owner"}
    env.capture("Core/c1", meta={"Investigator": "Zed"})
    poll(env, 2)
    answer(env, "Core__c1", "--new-lab", "Zed", "--owner-email", "nobody@example.org")
    poll(env)
    rec = env.rec("Core__c1")
    assert rec["status"] == "needs_org" and "owner_email" not in rec["override"]
    last = env.outbox()[-1]
    assert last["type"] == "needs_org" and "no Identity account" in last["summary"]
    assert "nobody@example.org" not in json.dumps(env.outbox())
    poll(env)
    assert len(env.identity.calls) == 1  # not retried without a new answer


def test_new_lab_conflict_fails(env: Env) -> None:
    env.identity.org_status = 409
    env.capture("Core/c1", meta={"Investigator": "Zed"})
    poll(env, 2)
    answer(env, "Core__c1", "--new-lab", "Zed", "--owner-email", "z@example.org")
    poll(env)
    assert env.rec("Core__c1")["status"] == "failed"
    assert env.outbox()[-1]["type"] == "failed"


def test_new_lab_created_by_hand_is_used(env: Env, needs_symlinks: None) -> None:
    env.identity.add_org(4, "Zed Lab")
    env.capture("Core/c1", meta={"Investigator": "Z."})
    poll(env, 2)
    answer(env, "Core__c1", "--new-lab", "Zed", "--owner-email", "z@example.org")
    poll(env)
    assert env.rec("Core__c1")["org"]["id"] == 4 and env.identity.calls == []


# ------------------------------------------------------------------- volumes
def test_one_volume(env: Env, needs_symlinks: None) -> None:
    env.identity.add_org(1, "Marc", volumes=[vol_entry(2, "Marc Lab/RC9", name="RC9")])
    env.capture("Marc/c1", meta=MARC)
    poll(env, 2)
    v = env.rec("Marc__c1")["volume"]
    assert v == {
        "name": "RC9",
        "dir": env.storage(2).as_posix() + "/Marc Lab/RC9/",
        "url": "https://storage2.example.org/Marc%20Lab/RC9/Mosaic.VikingXML",
        "new": False,
    }


def test_zero_volumes_makes_new_volume_on_default_storage(env: Env, needs_symlinks: None) -> None:
    env.identity.add_org(1, "Marc Lab")
    env.capture("Marc/c1", meta=MARC)
    poll(env, 2)
    rec = env.rec("Marc__c1")
    assert rec["volume"]["new"] and rec["volume"]["dir"] == env.storage(2).as_posix() + "/Marc/"
    assert rec["volume"]["url"] == "https://storage2.example.org/Marc/Mosaic.VikingXML"
    assert rec["section"] == 1


def test_many_volumes_asks_then_remembers_the_folder(env: Env, needs_symlinks: None) -> None:
    env.identity.add_org(1, "Marc", volumes=[vol_entry(3, "A", 1), vol_entry(3, "B", 2)])
    env.volume_data(env.storage(3) / "B", [1, 2, 40])
    env.capture("Marc/c1", meta=MARC)
    poll(env, 2)
    assert env.rec("Marc__c1")["status"] == "needs_volume"
    ev = env.outbox()[-1]
    assert [json.loads(c["value"]) for c in ev["choices"]] == [
        ["--volume", "A", "--section", "1"],
        ["--volume", "B", "--section", "41"],
        ["--new-volume", "Marc_20261210", "--storage", "3"],
    ]
    answer(env, "Marc__c1", *json.loads(ev["choices"][1]["value"]))
    poll(env)
    rec = env.rec("Marc__c1")
    assert rec["status"] == "queued" and rec["volume"]["name"] == "B" and rec["section"] == 41
    assert env.store.load_folder_map()["Marc"]["volume"]["name"] == "B"
    # a later capture in the same folder goes to the remembered volume (James, 2026-12-10), next free section
    env.capture("Marc/c2", meta=MARC)
    poll(env, 2)
    rec2 = env.rec("Marc__c2")
    assert rec2["status"] == "queued" and rec2["volume"]["name"] == "B" and rec2["section"] == 42  # c1 holds 41
    # another folder of the same lab still asks
    env.capture("Other/c3", meta=MARC)
    poll(env, 2)
    assert env.rec("Other__c3")["status"] == "needs_volume"


def test_folder_answer_maps_org_and_new_volume(env: Env, needs_symlinks: None) -> None:
    env.identity.add_org(1, "Marc Lab", volumes=[vol_entry(3, "A", 1), vol_entry(3, "B", 2)])
    env.capture("Dominic/2616567", meta={"Investigator": "Dominic"})
    poll(env, 2)
    assert env.rec("Dominic__2616567")["status"] == "needs_org"
    answer(env, "Dominic__2616567", "--org", "1")
    poll(env)
    answer(env, "Dominic__2616567", "--new-volume", "Dominic")
    poll(env)
    assert env.rec("Dominic__2616567")["status"] == "queued"
    # the next capture in the folder: same organization and the not yet registered new volume, no question
    env.capture("Dominic/2616568", meta={"Investigator": "Someone Else"})
    poll(env, 2)
    rec = env.rec("Dominic__2616568")
    assert rec["status"] == "queued" and rec["org"]["id"] == 1
    assert rec["volume"]["name"] == "Dominic" and rec["volume"]["new"] and rec["section"] == 2


def test_new_volume_answer(env: Env, needs_symlinks: None) -> None:
    env.identity.add_org(1, "Marc", volumes=[vol_entry(3, "A", 1), vol_entry(3, "B", 2)])
    env.capture("Marc/c1", meta=MARC)
    poll(env, 2)
    answer(env, "Marc__c1", "--new-volume", "Marc 2027")
    poll(env)
    v = env.rec("Marc__c1")["volume"]
    assert v["new"] and v["name"] == "Marc_2027" and v["dir"] == env.storage(3).as_posix() + "/Marc_2027/"


def test_taken_section_answer_asks_again(env: Env) -> None:
    env.identity.add_org(1, "Marc", volumes=[vol_entry(3, "A", 1), vol_entry(3, "B", 2)])
    env.volume_data(env.storage(3) / "A", [1, 2])
    env.capture("Marc/c1", meta=MARC)
    poll(env, 2)
    answer(env, "Marc__c1", "--volume", "A", "--section", "2")
    poll(env)
    assert env.rec("Marc__c1")["status"] == "needs_volume"
    assert "Section 2 is already used" in env.outbox()[-1]["summary"]


# ------------------------------------------------------------ section numbers
def test_section_numbering_with_reservations(env: Env, needs_symlinks: None) -> None:
    env.identity.add_org(1, "Marc", volumes=[vol_entry(2, "MarcVol")])
    env.volume_data(env.storage(2) / "MarcVol", [1, 5, 3])
    env.capture("Marc/c1", meta=MARC)
    env.capture("Marc/c2", meta=MARC)
    poll(env, 2)
    assert sorted([env.rec("Marc__c1")["section"], env.rec("Marc__c2")["section"]]) == [6, 7]
    env.capture("Marc/c3", meta=MARC)
    poll(env, 2)
    assert env.rec("Marc__c3")["section"] == 8


def _block_volume(vdir: Path, sections: list[int]) -> None:
    """A volume laid out as nornir writes it: the root names block TEM, whose VolumeData.xml links the sections."""
    (vdir / "TEM").mkdir(parents=True, exist_ok=True)
    (vdir / "VolumeData.xml").write_text(
        '<?xml version="1.0"?>\n<Volume Name="v">\n  <Block_Link Name="TEM" Path="TEM"/>\n</Volume>\n', encoding="utf-8"
    )
    links = "".join(f'  <Section_Link Name="{n}" Number="{n}" Path="{n}"/>\n' for n in sections)
    (vdir / "TEM" / "VolumeData.xml").write_text(
        f'<?xml version="1.0"?>\n<Block Name="TEM">\n{links}</Block>\n', encoding="utf-8"
    )


def test_used_sections_read_the_block_file(tmp_path: Path) -> None:
    _block_volume(tmp_path / "v", [261656, 2616562])
    assert vol.used_sections_in_volume(str(tmp_path / "v")) == {261656, 2616562}


def test_section_is_the_block_number(env: Env, needs_symlinks: None) -> None:
    """James (2026-12-11): section = block number; Dominic__2616568 had been given section 1."""
    env.identity.add_org(1, "Marc", volumes=[vol_entry(2, "MarcVol")])
    _block_volume(env.storage(2) / "MarcVol", [261656, 2616567])
    env.capture("Marc/2616568", meta={**MARC, "Block": "2616568"})
    poll(env, 2)
    assert env.rec("Marc__2616568")["section"] == 2616568


def test_no_block_number_takes_the_next_free_after_block_sections(env: Env, needs_symlinks: None) -> None:
    env.identity.add_org(1, "Marc", volumes=[vol_entry(2, "MarcVol")])
    _block_volume(env.storage(2) / "MarcVol", [3, 7])
    env.capture("Marc/c1", meta=MARC)
    poll(env, 2)
    assert env.rec("Marc__c1")["section"] == 8


def test_block_number_already_in_the_volume_asks(env: Env) -> None:
    env.identity.add_org(1, "Marc", volumes=[vol_entry(2, "MarcVol")])
    _block_volume(env.storage(2) / "MarcVol", [2616567])
    env.capture("Marc/2616567", meta={**MARC, "Block": "2616567"})
    poll(env, 2)
    rec = env.rec("Marc__2616567")
    assert rec["status"] == "needs_volume" and "Section 2616567" in env.outbox()[-1]["summary"]
    assert not env.store.job_request_path("Marc__2616567").exists()


# ------------------------------------------------------------------ exclude
def test_exclude_list(env: Env) -> None:
    env.identity.add_org(1, "Marc", volumes=[vol_entry(2, "MarcVol")])
    poll(env)  # creates exclude.json, empty
    assert json.loads((env.config.state_path / "exclude.json").read_text()) == []
    (env.config.state_path / "exclude.json").write_text(json.dumps(["marcvol"]))
    env.capture("Marc/c1", meta=MARC)
    poll(env, 3)
    assert env.rec("Marc__c1")["status"] == "excluded"
    assert not env.store.job_request_path("Marc__c1").exists()


def test_answer_reopens_an_excluded_capture(env: Env, needs_symlinks: None) -> None:
    env.identity.add_org(1, "Marc", volumes=[vol_entry(2, "MarcVol")])
    poll(env)
    (env.config.state_path / "exclude.json").write_text(json.dumps(["marcvol"]))
    env.capture("Marc/c1", meta=MARC)
    poll(env, 3)
    assert env.rec("Marc__c1")["status"] == "excluded"
    (env.config.state_path / "exclude.json").write_text(json.dumps([]))
    answer(env, "Marc__c1", "--volume", "MarcVol", "--section", "4")
    poll(env, 2)
    rec = env.rec("Marc__c1")
    assert rec["status"] == "queued" and rec["section"] == 4


def test_answer_on_a_still_excluded_volume_stays_excluded(env: Env) -> None:
    env.identity.add_org(1, "Marc", volumes=[vol_entry(2, "MarcVol")])
    poll(env)
    (env.config.state_path / "exclude.json").write_text(json.dumps(["marcvol"]))
    env.capture("Marc/c1", meta=MARC)
    poll(env, 3)
    answer(env, "Marc__c1", "--volume", "MarcVol")
    poll(env, 2)
    assert env.rec("Marc__c1")["status"] == "excluded"
    assert not env.store.job_request_path("Marc__c1").exists()


# ------------------------------------------------------------------ staging
def test_staging_symlinks_and_job_request(env: Env, needs_symlinks: None) -> None:
    env.identity.add_org(1, "Marc", volumes=[vol_entry(2, "MarcVol")])
    folder = env.capture("Marc/c1", meta=MARC)
    poll(env, 2)
    stage_parent = env.config.staging_root / "Marc__c1"
    stage = stage_parent / "1"
    names = sorted(p.name for p in stage.iterdir())
    assert names == sorted(p.name for p in folder.iterdir())
    for p in stage.iterdir():
        assert p.is_symlink() and Path(os.readlink(p)).name == p.name
    req = json.loads(env.store.job_request_path("Marc__c1").read_text())
    vdir = env.storage(2).as_posix() + "/MarcVol/"
    assert req == {
        "capture": "Marc__c1",
        "volume_dir": vdir,
        "staging_dir": str(stage_parent),
        "section": 1,
        "command": ["TEMBuild-import", vdir, str(stage_parent), "-Sections", "1"],
    }
    assert list(folder.iterdir()) and all(not p.is_symlink() for p in folder.iterdir())  # drop folder untouched


# ------------------------------------------------------------------- results
def test_job_success_existing_volume(env: Env, needs_symlinks: None) -> None:
    env.identity.add_org(1, "Marc", volumes=[vol_entry(2, "MarcVol")])
    env.capture("Marc/c1", meta=MARC)
    poll(env, 2)
    (env.config.state_path / "runner").mkdir()
    (env.config.state_path / "runner" / "Marc__c1.started").write_text("x")
    poll(env)
    assert env.rec("Marc__c1")["status"] == "importing"
    env.result("Marc__c1", 0)
    poll(env)
    rec = env.rec("Marc__c1")
    assert rec["status"] == "done" and rec["job"]["result"]["exit"] == 0
    assert env.identity.calls == []  # existing volume: no Identity write
    assert types(env) == ["arrived", "queued", "done"]


def test_a_built_section_gets_a_warp_check_job(env: Env, needs_symlinks: None) -> None:
    """James (2026-12-12): the warp spot check is its own pipeline, run as a job the watcher queues."""
    env.identity.add_org(1, "Marc", volumes=[vol_entry(2, "MarcVol")])
    env.capture("Marc/c1", meta=MARC)
    poll(env, 2)
    store = env.store
    job_id = "Marc__c1" + watcher_mod.WARP_CHECK_JOB_SUFFIX
    assert not store.job_request_path(job_id).exists()  # not before the import succeeds
    env.result("Marc__c1", 0)
    poll(env)
    rec = env.rec("Marc__c1")
    request = json.loads(store.job_request_path(job_id).read_text(encoding="utf-8"))
    assert request["command"] == [
        "nornir-build", rec["volume"]["dir"], *watcher_mod.WARP_CHECK_ARGS, "-Sections", str(rec["section"])
    ]
    assert types(env)[-1] == "done"  # done does not wait for the check


def test_capture_warning_with_image_before_done(env: Env, needs_symlinks: None) -> None:
    """James (2026-12-11): tissue warping in a new capture is reported to Slack, with the image."""
    env.identity.add_org(1, "Marc", volumes=[vol_entry(2, "MarcVol")])
    env.capture("Marc/c1", meta=MARC)
    poll(env, 2)
    rec = env.rec("Marc__c1")
    chan = Path(rec["volume"]["dir"]) / "TEM" / f"{rec['section']:04d}" / "TEM"
    chan.mkdir(parents=True)
    (chan / "Translated_Prune_WarpCheck.png").write_bytes(b"png")
    (chan / "Translated_Prune_WarpCheck.json").write_text(
        json.dumps(
            {
                "version": 1,
                "capture_warnings": ["Tissue warping: 3 of 40 checked overlap(s)"],
                "warp_image": "Translated_Prune_WarpCheck.png",
            }
        ),
        encoding="utf-8",
    )
    env.result("Marc__c1", 0)
    poll(env)
    assert types(env)[-2:] == ["capture_warning", "done"]
    warn = env.outbox()[-2]
    assert "Tissue warping" in warn["summary"]
    assert warn["image"] == rec["volume"]["url"].rsplit("/", 1)[0] + (
        f"/TEM/{rec['section']:04d}/TEM/Translated_Prune_WarpCheck.png"
    )


def test_a_rebuild_after_done_posts_its_new_warning_once(env: Env, needs_symlinks: None) -> None:
    """James (2026-12-11): "When these indicators show up the humans need to be told", also after a hand rebuild.

    Uses a TranslateReport, which carried the warnings before the WarpCheck pipeline (2026-12-12)."""
    env.identity.add_org(1, "Marc", volumes=[vol_entry(2, "MarcVol")])
    env.capture("Marc/c1", meta=MARC)
    poll(env, 2)
    env.result("Marc__c1", 0)
    poll(env)
    rec = env.rec("Marc__c1")
    assert types(env)[-1] == "done"
    chan = Path(rec["volume"]["dir"]) / "TEM" / f"{rec['section']:04d}" / "TEM"
    chan.mkdir(parents=True, exist_ok=True)
    report = chan / "Translated_Prune_TranslateReport.json"
    report.write_text(json.dumps({"version": 4, "capture_warnings": ["Tissue warping: 2 overlap(s)"]}), encoding="utf-8")
    poll(env, 2)  # the second poll (and a restart) finds the same warning: no repeat
    assert types(env)[-2:] == ["done", "capture_warning"]
    report.write_text(json.dumps({"version": 4, "capture_warnings": ["Tissue warping: 5 overlap(s)"]}), encoding="utf-8")
    poll(env)
    assert types(env)[-1] == "capture_warning" and "5 overlap" in env.outbox()[-1]["summary"]
    env.clock.advance(days=15)
    report.write_text(json.dumps({"version": 4, "capture_warnings": ["Tissue warping: 9 overlap(s)"]}), encoding="utf-8")
    poll(env)
    assert "9 overlap" not in env.outbox()[-1]["summary"]  # past WARNING_RECHECK


def test_job_failure(env: Env, needs_symlinks: None) -> None:
    env.identity.add_org(1, "Marc", volumes=[vol_entry(2, "MarcVol")])
    env.capture("Marc/c1", meta=MARC)
    poll(env, 2)
    env.result("Marc__c1", 3)
    poll(env)
    assert env.rec("Marc__c1")["status"] == "failed"
    last = env.outbox()[-1]
    assert last["type"] == "failed" and "/logs/Marc__c1.log" in last["summary"]


# -------------------------------------------------------------- registration
@pytest.mark.parametrize(
    ("status", "final"),
    [(201, "done"), (200, "done"), (409, "failed"), (422, "failed"), (403, "failed"), (400, "failed")],
)
def test_registration(env: Env, needs_symlinks: None, status: int, final: str) -> None:
    env.identity.add_org(1, "Marc Lab")
    env.identity.volume_status = status
    env.capture("Marc/c1", meta=MARC)
    poll(env, 2)
    env.result("Marc__c1", 0)
    poll(env)
    assert env.rec("Marc__c1")["status"] == "built"  # VikingXML not served yet: nothing registered
    assert env.identity.calls == []
    env.identity.served.add(env.rec("Marc__c1")["volume"]["url"])
    poll(env)
    rec = env.rec("Marc__c1")
    assert rec["status"] == final
    assert env.identity.calls[0][1]["approvedBySlackUserId"] == "capture-watcher:auto"
    assert env.outbox()[-1]["type"] == ("done" if final == "done" else "failed")
    if final == "done":
        assert [h["status"] for h in rec["history"]][-2:] == ["registered", "done"]
    else:
        assert f"refused-{status}" in env.outbox()[-1]["summary"]  # Identity's error text is surfaced


def test_identity_down_waits_with_reason(env: Env) -> None:
    from capture_watcher.identity import IdentityClient
    from capture_watcher.watcher import Watcher

    env.capture("Marc/c1", meta=MARC)
    client = IdentityClient("", "", "capture-watcher", lambda: "unused")
    for _ in range(3):
        Watcher(env.config, client, clock=env.clock).poll_once()
    rec = env.rec("Marc__c1")
    assert rec["status"] == "complete"
    notes = [h["note"] for h in rec["history"] if h["note"].startswith("waiting:")]
    assert notes == ["waiting: VIKING_IDENTITY_API_URL is not set"]


# --------------------------------------------------------------- reminders
def test_reminder_every_24h(env: Env) -> None:
    env.identity.add_org(1, "Marc Lab")
    env.capture("Core/c1", meta={"Investigator": "Nobody"})
    poll(env, 2)
    assert types(env).count("needs_org") == 1
    env.clock.advance(hours=23)
    poll(env)
    assert types(env).count("needs_org") == 1
    env.clock.advance(hours=1, minutes=1)
    poll(env)
    assert types(env).count("needs_org") == 2
    assert env.outbox()[-1]["summary"].startswith("Reminder: ")
    poll(env)
    assert types(env).count("needs_org") == 2


# ------------------------------------------------------------------ restart
def test_restart_repeats_nothing(env: Env, needs_symlinks: None) -> None:
    env.identity.add_org(1, "Marc", volumes=[vol_entry(2, "MarcVol")])
    env.identity.add_org(2, "Two", volumes=[vol_entry(2, "A", 2), vol_entry(2, "B", 3)])
    env.capture("Marc/c1", meta=MARC)
    env.capture("Two/c2", meta={"Investigator": "Two"})
    env.capture("Core/c3", meta={"Investigator": "Unknown"})
    poll(env, 2)
    events = env.outbox()
    req = env.store.job_request_path("Marc__c1")
    mtime = req.stat().st_mtime_ns
    statuses = {c: env.rec(c)["status"] for c in ("Marc__c1", "Two__c2", "Core__c3")}
    assert statuses == {"Marc__c1": "queued", "Two__c2": "needs_volume", "Core__c3": "needs_org"}
    poll(env, 3)  # each poll is a fresh Watcher reading state from disk
    assert env.outbox() == events
    assert req.stat().st_mtime_ns == mtime
    assert {c: env.rec(c)["status"] for c in statuses} == statuses


def test_answer_for_unheld_capture_is_ignored(env: Env, needs_symlinks: None) -> None:
    env.identity.add_org(1, "Marc", volumes=[vol_entry(2, "MarcVol")])
    env.capture("Marc/c1", meta=MARC)
    poll(env, 2)
    answer(env, "Marc__c1", "--org", "1")
    poll(env)
    rec = env.rec("Marc__c1")
    assert rec["status"] == "queued" and "answer ignored" in rec["history"][-1]["note"]
