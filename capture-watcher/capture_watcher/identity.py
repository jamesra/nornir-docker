"""Identity server client: client-credentials token, organization list, volume and organization creation.

Endpoint paths and JSON field names are the constants below, so a rename on the Identity side is one edit here.
The client secret and the access token are never logged or returned in error text.
"""

import logging
import time
from dataclasses import dataclass
from typing import Any, Protocol

import requests

log = logging.getLogger(__name__)

# --- Identity API contract (plan: "Identity (watcher -> Identity, client credentials)") ---
SCOPES = "identity.volumes.create identity.organizations.create"
ORG_UNITS_PATH = "/api/organizationalUnits"
VOLUMES_PATH = "/api/volumes"

F_ORG_ID = "organizationalUnitId"
F_ORG_NAME = "name"
F_ORG_ALLOWED = "allowed"
F_ORG_VOLUMES = "volumes"
F_ORG_OWNER_EMAIL = "ownerEmail"
F_ORG_OWNER = "owner"  # "granted" | "invited" in a 201 answer
F_VOL_ID = "volumeId"
F_VOL_NAME = "name"
F_VOL_URL = "vikingXmlUrl"
F_VOL_DESCRIPTION = "description"
F_APPROVED_BY = "approvedBySlackUserId"
F_CREATED = "created"
F_ERROR = "error"  # 422 body field holding e.g. "unknown_owner"
UNKNOWN_OWNER = "unknown_owner"  # before invites (Identity f663966de); kept for an older Identity
INVALID_OWNER_EMAIL = (
    "invalid_owner_email"  # with invites: an unknown email is invited, only a malformed one is refused
)

# Seconds an Identity request may take before the poll gives up and retries next interval.
# PROVISIONAL: no recorded source; settle by timing Identity token and WebApi calls.
HTTP_TIMEOUT_S = 30.0
# Seconds before the token's expiry at which it is treated as expired, so a request never carries a stale token.
# PROVISIONAL: no recorded source; settle from the clock skew and request time seen against Identity.
TOKEN_MARGIN_S = 60.0


class IdentityUnavailable(RuntimeError):
    """Identity could not be reached or answered unexpectedly; the poll retries later."""


@dataclass
class ApiResult:
    """The status code and parsed JSON body (or ``None``) of an Identity call."""

    status: int
    body: Any


class IdentityApi(Protocol):
    """What the watcher needs from Identity; tests pass a fake."""

    def list_org_units(self) -> list[dict[str, Any]]: ...

    def create_org_unit(self, name: str, owner_email: str, approved_by: str) -> ApiResult: ...

    def create_volume(
        self, org_id: Any, name: str, description: str, viking_xml_url: str, approved_by: str
    ) -> ApiResult: ...

    def url_answers_200(self, url: str) -> bool: ...


def error_text(body: Any, limit: int = 300) -> str:
    """A short reason from an error body: ``error``, ``detail``, ``title`` or ``message``, else the body itself."""
    if isinstance(body, dict):
        parts = [str(body[k]) for k in (F_ERROR, "detail", "title", "message") if body.get(k)]
        text = "; ".join(dict.fromkeys(parts)) if parts else str(body)
    else:
        text = "" if body is None else str(body)
    return text[:limit]


def _body(resp: requests.Response) -> Any:
    """The parsed JSON body, else the body text (so error reasons survive), else ``None``."""
    try:
        return resp.json()
    except ValueError:
        return getattr(resp, "text", None) or None


class IdentityClient:
    """HTTP client for the Identity WebApi with a cached client-credentials token."""

    token_url: str
    base_url: str
    client_id: str
    scope: str
    _secret_reader: Any
    _session: requests.Session
    _token: str | None
    _token_expires: float

    def __init__(
        self,
        token_url: str,
        base_url: str,
        client_id: str,
        secret_reader: Any,
        session: requests.Session | None = None,
        scope: str = SCOPES,
    ) -> None:
        """``secret_reader`` is a callable returning the client secret; it is called only when a token is needed."""
        self.token_url = token_url
        self.base_url = base_url.rstrip("/")
        self.client_id = client_id
        self.scope = scope
        self._secret_reader = secret_reader
        self._session = session or requests.Session()
        self._token = None
        self._token_expires = 0.0

    def _get_token(self) -> str:
        """Return a cached token, fetching a new one when it is missing or near expiry."""
        if self._token and time.monotonic() < self._token_expires:
            return self._token
        if not self.token_url:
            raise IdentityUnavailable("VIKING_IDENTITY_URL is not set")
        try:
            secret = self._secret_reader()
        except (OSError, ValueError) as e:
            raise IdentityUnavailable(f"no client secret: {e}") from None
        data = {
            "grant_type": "client_credentials",
            "client_id": self.client_id,
            "client_secret": secret,
            "scope": self.scope,
        }
        try:
            resp = self._session.post(self.token_url, data=data, timeout=HTTP_TIMEOUT_S)
        except requests.RequestException as e:
            raise IdentityUnavailable(f"token request failed: {type(e).__name__}") from None
        if resp.status_code != 200:
            raise IdentityUnavailable(f"token request answered {resp.status_code} {error_text(_body(resp), 100)}")
        body = _body(resp)
        token = body.get("access_token") if isinstance(body, dict) else None
        if not token:
            raise IdentityUnavailable("token answer had no access_token")
        expires_in = float(body.get("expires_in", 300))
        self._token = str(token)
        self._token_expires = time.monotonic() + max(0.0, expires_in - TOKEN_MARGIN_S)
        return self._token

    def _call(self, method: str, path: str, **kwargs: Any) -> ApiResult:
        """Call the WebApi with the bearer token; a 401 drops the cached token and retries once."""
        if not self.base_url:
            raise IdentityUnavailable("VIKING_IDENTITY_API_URL is not set")
        for attempt in range(2):
            headers = {"Authorization": f"Bearer {self._get_token()}"}
            try:
                resp = self._session.request(
                    method, self.base_url + path, headers=headers, timeout=HTTP_TIMEOUT_S, **kwargs
                )
            except requests.RequestException as e:
                raise IdentityUnavailable(f"{method} {path} failed: {type(e).__name__}") from None
            if resp.status_code == 401 and attempt == 0:
                self._token = None
                continue
            return ApiResult(resp.status_code, _body(resp))
        raise IdentityUnavailable(f"{method} {path}: unauthorized")  # pragma: no cover

    def list_org_units(self) -> list[dict[str, Any]]:
        """GET the organization list (``volumes`` is filled only for allowed units)."""
        result = self._call("GET", ORG_UNITS_PATH)
        if result.status != 200 or not isinstance(result.body, list):
            raise IdentityUnavailable(f"GET {ORG_UNITS_PATH} answered {result.status}")
        return result.body

    def create_org_unit(self, name: str, owner_email: str, approved_by: str) -> ApiResult:
        """POST a new organization with its owner; 201 created, 200 exists, 409 collision, 422 unknown owner."""
        payload = {F_ORG_NAME: name, F_ORG_OWNER_EMAIL: owner_email, F_APPROVED_BY: approved_by}
        return self._call("POST", ORG_UNITS_PATH, json=payload)

    def create_volume(
        self, org_id: Any, name: str, description: str, viking_xml_url: str, approved_by: str
    ) -> ApiResult:
        """POST a volume; 201 created, 200 already registered under that unit, 409/403/422 refusals."""
        payload = {
            F_ORG_ID: org_id,
            F_VOL_NAME: name,
            F_VOL_DESCRIPTION: description,
            F_VOL_URL: viking_xml_url,
            F_APPROVED_BY: approved_by,
        }
        return self._call("POST", VOLUMES_PATH, json=payload)

    def get_volume(self, viking_xml_url: str) -> dict[str, Any] | None:
        """GET the volume registered at a VikingXML URL, or ``None`` on 404."""
        result = self._call("GET", VOLUMES_PATH, params={F_VOL_URL: viking_xml_url})
        if result.status == 404:
            return None
        if result.status != 200:
            raise IdentityUnavailable(f"GET {VOLUMES_PATH} answered {result.status}")
        return result.body

    def url_answers_200(self, url: str) -> bool:
        """True when a plain (unauthenticated) GET of ``url`` answers 200."""
        try:
            resp = requests.get(url, timeout=HTTP_TIMEOUT_S, stream=True)
            resp.close()
        except requests.RequestException:
            return False
        return resp.status_code == 200
