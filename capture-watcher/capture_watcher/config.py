"""Watcher configuration: built-in defaults, an optional JSON file, then the deploy's environment variables."""

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from capture_watcher.identity import SCOPES

CONFIG_ENV = "CAPTURE_WATCHER_CONFIG"
SECRET_ENV = "VIKING_CAPTURE_WATCHER_CLIENT_SECRET"
TOKEN_PATH = "connect/token"
DEFAULT_SCOPE = SCOPES

# Config field -> environment variable (set by the deploy's compose file; env wins over the JSON file).
ENV_NAMES: dict[str, str] = {
    "state_dir": "CAPTURE_WATCHER_STATE",
    "staging_dir": "CAPTURE_WATCHER_STAGING",
    "drop_roots": "CAPTURE_WATCHER_DROP_FOLDERS",
    "poll_interval": "CAPTURE_WATCHER_POLL_SECONDS",
    "default_storage": "CAPTURE_WATCHER_DEFAULT_STORAGE",
    "mqtt_host": "NORNIR_MQTT_HOST",
    "mqtt_port": "NORNIR_MQTT_PORT",
    "identity_url": "VIKING_IDENTITY_URL",
    "identity_api_url": "VIKING_IDENTITY_API_URL",
    "client_id": "VIKING_CAPTURE_WATCHER_CLIENT_ID",
    "scope": "VIKING_CAPTURE_WATCHER_SCOPE",
}


def _default_drop_roots() -> list[str]:
    return ["/dropbox/TEMXcopy"]


@dataclass
class Config:
    """Every setting the watcher reads. Field names are the JSON keys; :data:`ENV_NAMES` gives the env names.

    The client secret is not a setting: it is read from ``$VIKING_CAPTURE_WATCHER_CLIENT_SECRET`` only when a token
    is requested, and is never logged.
    """

    drop_roots: list[str] = field(default_factory=_default_drop_roots)
    state_dir: str = "/srv/docker/Data/capture-watcher"
    staging_dir: str = "/srv/docker/Work/capture-staging"
    storage_mount_pattern: str = "/storage{N}"
    storage_url_pattern: str = "https://storage{N}.connectomes.pitt.edu"
    default_storage: int = 2
    poll_interval: float = 300.0
    identity_url: str = ""
    identity_api_url: str = ""
    client_id: str = "capture-watcher"
    scope: str = DEFAULT_SCOPE
    mqtt_host: str = ""
    mqtt_port: int = 1883

    @property
    def state_path(self) -> Path:
        return Path(self.state_dir)

    @property
    def staging_root(self) -> Path:
        """``<work>/capture-staging``: staging folders are ``<staging_root>/<id>/<N>/``."""
        return Path(self.staging_dir)

    @property
    def token_url(self) -> str:
        """The client-credentials endpoint: ``identity_url`` itself if it ends in ``/connect/token``, else under it."""
        base = self.identity_url.rstrip("/")
        if not base or base.endswith("/" + TOKEN_PATH):
            return base
        return f"{base}/{TOKEN_PATH}"


def _coerce(value: Any, current: Any) -> Any:
    """Convert an env string or JSON value to the type of the field's default."""
    if isinstance(current, list):
        if isinstance(value, list):
            return [str(v) for v in value]
        return [p for p in str(value).split(":") if p]
    if isinstance(current, int):
        return int(value)
    if isinstance(current, float):
        return float(value)
    return str(value)


def load_config(path: str | os.PathLike[str] | None = None, env: dict[str, str] | None = None) -> Config:
    """Load the JSON file (argument, else ``$CAPTURE_WATCHER_CONFIG``, else none), then apply env overrides.

    ``CAPTURE_WATCHER_DROP_FOLDERS`` is colon-separated. Empty env values are ignored.
    """
    env = dict(os.environ) if env is None else env
    cfg = Config()
    path = path or env.get(CONFIG_ENV) or None
    if path:
        with open(path, encoding="utf-8") as f:
            data: dict[str, Any] = json.load(f)
        unknown = set(data) - {f.name for f in fields(Config)}
        if unknown:
            raise ValueError(f"unknown config keys: {sorted(unknown)}")
        for key, value in data.items():
            setattr(cfg, key, _coerce(value, getattr(cfg, key)))
    for name, env_name in ENV_NAMES.items():
        if env.get(env_name):
            setattr(cfg, name, _coerce(env[env_name], getattr(cfg, name)))
    return cfg


def read_secret(env: Mapping[str, str] | None = None) -> str:
    """Return the client secret from the environment at call time; never log the result."""
    source: Mapping[str, str] = os.environ if env is None else env
    secret = source.get(SECRET_ENV, "")
    if not secret:
        raise ValueError(f"{SECRET_ENV} is not set")
    return secret
