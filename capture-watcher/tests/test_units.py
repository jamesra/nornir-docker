"""Unit tests: idoc and metadata parsing, config, volume paths, Identity client token handling, the lock."""

import json
from pathlib import Path
from typing import Any

import pytest

from capture_watcher import volumes as vol
from capture_watcher.config import load_config, read_secret
from capture_watcher.fileio import InstanceLock, LockedError, write_json_atomic
from capture_watcher.identity import SCOPES, IdentityClient, IdentityUnavailable
from capture_watcher.idoc import parse_image_names
from capture_watcher.metadata import investigator, parse_txt, read_metadata

URL = "https://storage{N}.example.org"


def test_idoc_image_names() -> None:
    text = "PixelSpacing = 2\n[ZValue = 0]\n[Image = a.tif]\nX = 1\n[ Image = sub\\b.tif ]\n[Image = a.tif]\n"
    assert parse_image_names(text) == ["a.tif", "sub/b.tif"]


def test_txt_metadata_and_investigator(tmp_path: Path) -> None:
    assert parse_txt("Investigator: Marc Lab\nNotes: a: b\nno colon\n") == {"Investigator": "Marc Lab", "Notes": "a: b"}
    (tmp_path / "c.txt").write_text("investigator:  Jones \nGrid: 4\n", encoding="utf-8")
    fields, source = read_metadata(tmp_path, "c")
    assert source == "c.txt" and investigator(fields) == "Jones" and fields["Grid"] == "4"


def test_json_metadata_preferred_over_txt(tmp_path: Path) -> None:
    (tmp_path / "c.json").write_text(json.dumps({"Investigator": "Marc", "Block": "7"}), encoding="utf-8")
    (tmp_path / "c.txt").write_text("Investigator: Other\n", encoding="utf-8")
    fields, source = read_metadata(tmp_path, "c")
    assert source == "c.json" and fields == {"Investigator": "Marc", "Block": "7"}


def test_bad_json_falls_back_to_txt(tmp_path: Path) -> None:
    (tmp_path / "c.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "c.txt").write_text("Investigator: Other\n", encoding="utf-8")
    assert investigator(read_metadata(tmp_path, "c")[0]) == "Other"


def test_config_env_overrides_file(tmp_path: Path) -> None:
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"state_dir": "/from/file", "poll_interval": 10}), encoding="utf-8")
    env = {
        "CAPTURE_WATCHER_STATE": "/s",
        "CAPTURE_WATCHER_STAGING": "/w/capture-staging",
        "CAPTURE_WATCHER_DROP_FOLDERS": "/a:/b",
        "CAPTURE_WATCHER_DEFAULT_STORAGE": "3",
        "NORNIR_MQTT_PORT": "1884",
        "VIKING_IDENTITY_URL": "https://id.example.org/",
        "VIKING_IDENTITY_API_URL": "https://id.example.org/webapi/",
    }
    cfg = load_config(cfg_file, env)
    assert cfg.state_dir == "/s" and cfg.poll_interval == 10.0 and cfg.drop_roots == ["/a", "/b"]
    assert cfg.default_storage == 3 and cfg.mqtt_port == 1884
    assert cfg.token_url == "https://id.example.org/connect/token"
    assert cfg.scope == SCOPES == "identity.volumes.create identity.organizations.create"
    assert load_config(None, {"VIKING_CAPTURE_WATCHER_SCOPE": "a b"}).scope == "a b"
    assert load_config(None, {"VIKING_IDENTITY_URL": "https://i:5001/connect/token"}).token_url == (
        "https://i:5001/connect/token"
    )
    assert load_config(None, {}).token_url == ""  # no built-in Identity host
    assert cfg.staging_root == Path("/w/capture-staging")
    assert load_config(None, {}).drop_roots == ["/dropbox/TEMXcopy"]


def test_config_rejects_unknown_keys(tmp_path: Path) -> None:
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"nope": 1}), encoding="utf-8")
    with pytest.raises(ValueError):
        load_config(cfg_file, {})


def test_read_secret_from_env() -> None:
    assert read_secret({"VIKING_CAPTURE_WATCHER_CLIENT_SECRET": "s3"}) == "s3"
    with pytest.raises(ValueError):
        read_secret({})


def test_volume_dir_from_url() -> None:
    url = "https://storage2.example.org/Marc%20Lab/RC9/Mosaic.VikingXML"
    assert vol.dir_from_url(url, URL, "/storage{N}") == "/storage2/Marc Lab/RC9/"
    assert vol.dir_from_url("https://other.example.org/x/Mosaic.VikingXML", URL, "/storage{N}") is None
    assert vol.dir_from_url("https://storage2.example.org/Mosaic.VikingXML", URL, "/storage{N}") is None


def test_new_volume_paths_and_names() -> None:
    assert vol.new_volume_paths("Marc", 2, URL, "/storage{N}") == (
        "/storage2/Marc/",
        "https://storage2.example.org/Marc/Mosaic.VikingXML",
    )
    assert vol.lab_folder_name("  Jones Lab ") == "Jones"
    assert vol.safe_folder_name("a/b c") == "a_b_c"
    assert vol.safe_folder_name("..") == ""
    assert vol.normalize_org_name("Marc  LAB") == vol.normalize_org_name("marc")


def test_default_storage_prefers_existing_volumes() -> None:
    vols = [{"u": "https://storage3.example.org/a/M.VikingXML"}, {"u": "https://storage3.example.org/b/M.VikingXML"}]
    assert vol.default_storage(vols, URL, "u", 2) == 3
    assert vol.default_storage([], URL, "u", 2) == 2


def test_atomic_write_leaves_no_tmp(tmp_path: Path) -> None:
    write_json_atomic(tmp_path / "a" / "x.json", {"k": 1})
    assert [p.name for p in (tmp_path / "a").iterdir()] == ["x.json"]


def test_lock_excludes_second_instance(tmp_path: Path) -> None:
    with InstanceLock(tmp_path / "watcher.lock"), pytest.raises(LockedError):
        InstanceLock(tmp_path / "watcher.lock").acquire()
    with InstanceLock(tmp_path / "watcher.lock"):
        pass


class _Resp:
    status_code: int
    _body: Any

    def __init__(self, status: int, body: Any) -> None:
        self.status_code = status
        self._body = body

    def json(self) -> Any:
        return self._body


class _Session:
    """Stub requests.Session: a token endpoint and a WebApi that answers 401 once."""

    posts: list[dict[str, Any]]
    requests_seen: list[tuple[str, str, dict[str, str]]]
    unauthorized_once: bool

    def __init__(self) -> None:
        self.posts = []
        self.requests_seen = []
        self.unauthorized_once = False

    def post(self, url: str, data: dict[str, Any], timeout: float) -> _Resp:
        self.posts.append(data)
        return _Resp(200, {"access_token": f"tok{len(self.posts)}", "expires_in": 3600})

    def request(self, method: str, url: str, headers: dict[str, str], timeout: float, **kw: Any) -> _Resp:
        self.requests_seen.append((method, url, headers))
        if self.unauthorized_once:
            self.unauthorized_once = False
            return _Resp(401, None)
        if method == "GET":
            return _Resp(200, [{"organizationalUnitId": 1, "name": "Marc", "allowed": True, "volumes": []}])
        return _Resp(201, {"volumeId": 3, "created": True, "echo": kw.get("json")})


def test_identity_token_cached_and_refreshed_on_401() -> None:
    session = _Session()
    client = IdentityClient("https://id/connect/token", "https://id/webapi/", "cw", lambda: "secret", session)
    assert client.list_org_units()[0]["name"] == "Marc"
    client.list_org_units()
    assert len(session.posts) == 1  # cached
    assert session.posts[0]["scope"] == SCOPES and session.posts[0]["grant_type"] == "client_credentials"
    assert session.requests_seen[0][1] == "https://id/webapi/api/organizationalUnits"
    session.unauthorized_once = True
    result = client.create_volume(1, "Marc", "d", "https://s/x/M.VikingXML", "U1")
    assert result.status == 201 and len(session.posts) == 2
    assert result.body["echo"]["approvedBySlackUserId"] == "U1"


def test_identity_error_text_has_no_secret() -> None:
    def no_secret() -> str:
        raise ValueError("VIKING_CAPTURE_WATCHER_CLIENT_SECRET is not set")

    client = IdentityClient("https://id/connect/token", "https://id/webapi", "cw", no_secret, _Session())
    with pytest.raises(IdentityUnavailable):
        client.list_org_units()
