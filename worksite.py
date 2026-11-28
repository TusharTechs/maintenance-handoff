"""Worksite configuration and OpenID Connect authentication."""

from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from authlib.integrations.base_client.errors import OAuthError
from authlib.integrations.starlette_client import OAuth
from joserfc.errors import JoseError
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse

import store

WORK_ORDER_PATTERN = r"[A-Za-z0-9][A-Za-z0-9._-]{0,47}"
SESSION_SECONDS = 8 * 60 * 60


def valid_reference(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(WORK_ORDER_PATTERN, value) is not None


def file_setting(name: str) -> str:
    path = os.environ.get(name)
    if not path:
        raise RuntimeError(f"Missing required setting {name}.")
    try:
        value = Path(path).read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise RuntimeError(f"Could not read the file configured in {name}.") from exc
    if not value:
        raise RuntimeError(f"The file configured in {name} is empty.")
    return value


def https_address(value: str, name: str, *, origin: bool = False) -> str:
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
        or parsed.query or parsed.fragment or (origin and parsed.path not in ("", "/"))
    ):
        raise RuntimeError(f"{name} must be a valid HTTPS {'origin' if origin else 'URL'}.")
    return value.rstrip("/")


@dataclass(frozen=True)
class Member:
    name: str
    roles: frozenset[str]

    @property
    def planner(self) -> bool:
        return "planner" in self.roles

    @property
    def supervisor(self) -> bool:
        return "supervisor" in self.roles


@dataclass(frozen=True)
class Site:
    origin: str
    issuer: str
    client_id: str
    client_secret: str
    session_key: str
    name: str
    members: dict[str, Member]
    work_orders: frozenset[str]

    @classmethod
    def load(cls) -> Site | None:
        profile = os.environ.get("HANDOFF_PROFILE", "demo")
        if profile == "demo":
            return None
        if profile != "pilot":
            raise RuntimeError("HANDOFF_PROFILE must be demo or pilot.")
        required = ("HANDOFF_DB", "MODEL_BASE_URL", "AGNTID_MCP_URL", "AGNTID_AUDIT_URL")
        if not all(os.environ.get(name) for name in required):
            raise RuntimeError("Configure the pilot database, model endpoint, and AgntID MCP and audit endpoints.")
        file_setting("AGNTID_ACCESS_TOKEN_FILE")
        return cls.from_config(
            origin=os.environ.get("PUBLIC_ORIGIN", ""),
            issuer=os.environ.get("OIDC_ISSUER", ""),
            client_id=os.environ.get("OIDC_CLIENT_ID", ""),
            client_secret=file_setting("OIDC_CLIENT_SECRET_FILE"),
            session_key=file_setting("SESSION_KEY_FILE"),
            config=json.loads(file_setting("WORKSITE_CONFIG_FILE")),
        )

    @classmethod
    def from_config(cls, *, origin: str, issuer: str, client_id: str, client_secret: str, session_key: str, config: dict) -> Site:
        origin = https_address(origin, "PUBLIC_ORIGIN", origin=True)
        issuer = https_address(issuer, "OIDC_ISSUER")
        if not client_id or not client_secret or len(session_key) < 32:
            raise RuntimeError("Configure the OIDC client and a session key of at least 32 characters.")
        if not isinstance(config, dict):
            raise RuntimeError("Worksite configuration must be a JSON object.")
        name = config.get("name")
        work_orders = config.get("work_orders")
        roster = config.get("members")
        if (not isinstance(name, str) or not name.strip() or len(name) > 100 or
                not isinstance(work_orders, list) or not work_orders or not all(map(valid_reference, work_orders)) or
                not isinstance(roster, dict) or not roster):
            raise RuntimeError("Provide a worksite name, work-order allowlist, and member roster.")
        members = {}
        for subject, entry in roster.items():
            if not isinstance(subject, str) or not 1 <= len(subject) <= 255 or not isinstance(entry, dict):
                raise RuntimeError("Invalid OIDC member configuration.")
            label, roles = entry.get("name"), entry.get("roles")
            if (not isinstance(label, str) or not label.strip() or len(label) > 100 or not isinstance(roles, list)
                    or not roles or not all(role in ("planner", "supervisor") for role in roles)):
                raise RuntimeError("Each OIDC member needs a name and supported worksite roles.")
            members[subject] = Member(label.strip(), frozenset(roles))
        return cls(origin, issuer, client_id, client_secret, session_key, name.strip(), members, frozenset(work_orders))

    def actor_id(self, subject: str) -> str:
        digest = hmac.digest(self.session_key.encode(), ("agntid:" + subject).encode(), "sha256")
        return f"supervisor-{digest.hex()[:24]}"


def create_oauth(site: Site, **client_options):
    oauth = OAuth()
    oauth.register(
        "worksite",
        client_id=site.client_id,
        client_secret=site.client_secret,
        server_metadata_url=f"{site.issuer}/.well-known/openid-configuration",
        client_kwargs={"scope": "openid", "code_challenge_method": "S256", **client_options},
    )
    return oauth.create_client("worksite")


async def check_provider(client, site: Site) -> None:
    metadata = await client.load_server_metadata()
    if metadata.get("issuer") != site.issuer:
        raise ValueError("The configured provider returned a different issuer.")
    for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        https_address(metadata.get(key, ""), key)


def start_session(request: Request, subject: str) -> None:
    drop_session(request)
    current_time = int(time.time())
    token = secrets.token_urlsafe(32)
    store.save_session(token, subject, current_time + SESSION_SECONDS, current_time)
    request.session.update(session_id=token, csrf=secrets.token_urlsafe(32))


def drop_session(request: Request) -> None:
    token = request.session.get("session_id")
    if isinstance(token, str):
        store.end_session(token)
    request.session.clear()


def active_member(request: Request, site: Site) -> tuple[str, Member] | None:
    token = request.session.get("session_id")
    subject = store.session_subject(token, int(time.time())) if isinstance(token, str) else None
    if subject in site.members:
        return subject, site.members[subject]
    return None


def require_member(request: Request) -> tuple[str, Member]:
    member = request.state.member
    if member is None:
        raise HTTPException(401, "Sign in to the worksite.")
    return member


async def login(request: Request):
    site = request.app.state.site
    client = request.app.state.oauth
    if not site:
        return RedirectResponse("/", status_code=303)
    try:
        await check_provider(client, site)
        return await client.authorize_redirect(request, f"{site.origin}/auth/callback")
    except (RuntimeError, ValueError, OAuthError, httpx.HTTPError):
        return HTMLResponse("The worksite identity provider is unavailable.", status_code=503)


async def callback(request: Request):
    site = request.app.state.site
    client = request.app.state.oauth
    if not site:
        raise HTTPException(404)
    try:
        await check_provider(client, site)
        token = await client.authorize_access_token(request)
        claims = token.get("userinfo") or {}
    except (RuntimeError, ValueError, OAuthError, JoseError, httpx.HTTPError):
        return HTMLResponse("Sign-in could not be verified. Restart from the worksite.", status_code=401)
    subject = claims.get("sub")
    if claims.get("iss") != site.issuer or not isinstance(subject, str) or subject not in site.members:
        drop_session(request)
        return HTMLResponse("This identity is outside the worksite roster.", status_code=403)
    start_session(request, subject)
    return RedirectResponse("/", status_code=303)
