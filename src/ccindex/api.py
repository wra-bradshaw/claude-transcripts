"""Thin client for the Claude Code sessions API.

Endpoints used (all authenticated with the local Claude Code OAuth token):

    GET    /v1/sessions                              list sessions (paginated)
    GET    /v1/code/sessions/{id}/teleport-events    transcript events (paginated)
    GET    /v1/code/sessions/{id}/share              current share state
    POST   /v1/code/sessions/{id}/share              create a share link
    DELETE /v1/code/sessions/{id}/share              revoke the share link
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
from dataclasses import dataclass
from pathlib import Path

import httpx

API_BASE_URL = "https://api.anthropic.com/v1"
ANTHROPIC_VERSION = "2023-06-01"
BETA_HEADER = "ccr-byoc-2025-07-29"

# The web app builds the shareable link as `new URL("/code/" + session_id, origin)`.
# The link only resolves for other people once a share exists on the session.
WEB_BASE_URL = "https://claude.ai"


class CredentialsError(Exception):
    pass


def access_token_from_keychain() -> str | None:
    """Read the Claude Code OAuth access token out of the macOS keychain."""
    if platform.system() != "Darwin":
        return None
    try:
        result = subprocess.run(
            [
                "security",
                "find-generic-password",
                "-a",
                os.environ.get("USER", ""),
                "-s",
                "Claude Code-credentials",
                "-w",
            ],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            return None
        creds = json.loads(result.stdout.strip())
        return creds.get("claudeAiOauth", {}).get("accessToken")
    except (json.JSONDecodeError, subprocess.SubprocessError):
        return None


def org_uuid_from_config() -> str | None:
    """Read the organization UUID out of ~/.claude.json."""
    config_path = Path.home() / ".claude.json"
    if not config_path.exists():
        return None
    try:
        with open(config_path) as f:
            config = json.load(f)
        return config.get("oauthAccount", {}).get("organizationUuid")
    except (json.JSONDecodeError, OSError):
        return None


def resolve_credentials(token: str | None, org_uuid: str | None) -> tuple[str, str]:
    """Fill in whichever of token/org_uuid was not passed explicitly."""
    token = token or os.environ.get("CCINDEX_TOKEN") or access_token_from_keychain()
    if not token:
        raise CredentialsError(
            "No access token. On macOS, log in with Claude Code so the token lands in "
            "the keychain. Otherwise pass --token or set CCINDEX_TOKEN."
        )
    org_uuid = org_uuid or os.environ.get("CCINDEX_ORG_UUID") or org_uuid_from_config()
    if not org_uuid:
        raise CredentialsError(
            "No organization UUID. Expected it at ~/.claude.json under "
            "oauthAccount.organizationUuid. Pass --org-uuid or set CCINDEX_ORG_UUID."
        )
    return token, org_uuid


@dataclass
class ShareState:
    """Result of reading or writing a session's share."""

    visibility: str  # "private" | "sign_in_shared" | "org_shared" | ...
    share_id: str | None = None

    @property
    def is_shared(self) -> bool:
        return self.visibility != "private" and self.share_id is not None


class SessionsClient:
    def __init__(self, token: str, org_uuid: str, timeout: float = 30.0):
        self._client = httpx.Client(
            base_url=API_BASE_URL,
            timeout=timeout,
            headers={
                "Authorization": f"Bearer {token}",
                "anthropic-version": ANTHROPIC_VERSION,
                "anthropic-beta": BETA_HEADER,
                "Content-Type": "application/json",
                "x-organization-uuid": org_uuid,
            },
        )

    def __enter__(self) -> SessionsClient:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    # -- sessions -----------------------------------------------------------

    def list_sessions(self, limit: int | None = None) -> list[dict]:
        """Page through /v1/sessions. `limit` caps the total returned, newest first."""
        sessions: list[dict] = []
        after_id: str | None = None
        page_size = 100  # server maximum

        while True:
            params: dict[str, object] = {"limit": page_size}
            if after_id:
                params["after_id"] = after_id
            response = self._client.get("/sessions", params=params)
            response.raise_for_status()
            payload = response.json()

            sessions.extend(payload.get("data", []))
            if limit is not None and len(sessions) >= limit:
                return sessions[:limit]
            if not payload.get("has_more"):
                return sessions
            after_id = payload.get("last_id")
            if not after_id:
                return sessions

    def fetch_events(self, session_id: str, max_pages: int = 100) -> list[dict]:
        """Page through a session's teleport events. Returns raw event dicts."""
        events: list[dict] = []
        cursor: str | None = None

        for page in range(max_pages):
            params: dict[str, object] = {"limit": 1000}
            if cursor:
                params["cursor"] = cursor
            response = self._client.get(
                f"/code/sessions/{session_id}/teleport-events", params=params
            )
            if response.status_code == 404:
                # Session has no retained transcript (expired or never stored).
                return events
            response.raise_for_status()
            payload = response.json()

            events.extend(payload.get("data", []))
            cursor = payload.get("next_cursor")
            if not cursor:
                break

        return events

    # -- sharing ------------------------------------------------------------

    def get_share(self, session_id: str) -> ShareState:
        response = self._client.get(f"/code/sessions/{session_id}/share")
        response.raise_for_status()
        payload = response.json()
        share = payload.get("share") or {}
        share_id = share.get("share_id") if share.get("status") == "active" else None
        return ShareState(
            visibility=payload.get("effective_visibility", "private"),
            share_id=share_id,
        )

    def create_share(self, session_id: str) -> ShareState:
        """Create a share link.

        The server ignores any request body and always issues a `sign_in_only`
        share (or `org_only` when org policy requires it) - there is no
        anonymous-public option in this API.
        """
        response = self._client.post(f"/code/sessions/{session_id}/share", json={})
        response.raise_for_status()
        return self.get_share(session_id)

    def revoke_share(self, session_id: str) -> None:
        response = self._client.delete(f"/code/sessions/{session_id}/share")
        response.raise_for_status()


def session_url(session_id: str) -> str:
    return f"{WEB_BASE_URL}/code/{session_id}"
