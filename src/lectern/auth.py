"""Single-user OAuth 2.1 authorization server for the remote (streamable-HTTP) mode.

Dynamic client registration is enabled (claude.ai relies on it), so any
client can register itself. The passphrase gate at /login is the entire
security perimeter: everything else (PKCE, redirect_uri pinning, one-time
codes, token expiry) is enforced by mcp.server.auth's handlers, this class
only supplies the storage and the login form they call into.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from dataclasses import dataclass, field

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

ACCESS_TOKEN_TTL_SECONDS = 3600
REFRESH_TOKEN_TTL_SECONDS = 30 * 24 * 3600
AUTH_CODE_TTL_SECONDS = 300
PENDING_AUTHORIZATION_TTL_SECONDS = 600
LOGIN_ATTEMPT_WINDOW_SECONDS = 60
LOGIN_MAX_ATTEMPTS = 5

_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**14, 8, 1


def hash_passphrase(passphrase: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(passphrase.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
    return f"{salt.hex()}${digest.hex()}"


def verify_passphrase(passphrase: str, stored: str) -> bool:
    try:
        salt_hex, digest_hex = stored.split("$", 1)
        salt, expected = bytes.fromhex(salt_hex), bytes.fromhex(digest_hex)
    except ValueError:
        return False
    candidate = hashlib.scrypt(
        passphrase.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=len(expected)
    )
    return hmac.compare_digest(candidate, expected)


@dataclass
class _PendingAuthorization:
    client_id: str
    params: AuthorizationParams
    created_at: float = field(default_factory=time.time)


class LecternAuthProvider(OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]):
    """In-memory AS: state does not survive a restart, by design — a restart
    just forces the one user to log in again, which is an acceptable
    tradeoff against writing session state to disk on a shared box."""

    def __init__(self) -> None:
        self._clients: dict[str, OAuthClientInformationFull] = {}
        self._pending: dict[str, _PendingAuthorization] = {}
        self._auth_codes: dict[str, AuthorizationCode] = {}
        self._access_tokens: dict[str, AccessToken] = {}
        self._refresh_tokens: dict[str, RefreshToken] = {}
        self._login_failures: dict[str, list[float]] = {}

    # --- dynamic client registration ---

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        return self._clients.get(client_id)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        assert client_info.client_id is not None
        self._clients[client_info.client_id] = client_info

    # --- authorization: hand off to our own /login form ---

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        assert client.client_id is not None
        self._expire_pending()
        request_id = secrets.token_urlsafe(24)
        self._pending[request_id] = _PendingAuthorization(client_id=client.client_id, params=params)
        return f"/login?req={request_id}"

    def _expire_pending(self) -> None:
        now = time.time()
        expired = [
            rid for rid, p in self._pending.items() if now - p.created_at > PENDING_AUTHORIZATION_TTL_SECONDS
        ]
        for rid in expired:
            del self._pending[rid]

    def _rate_limit_key(self, request: Request) -> str:
        return request.client.host if request.client else "unknown"

    def _is_rate_limited(self, key: str) -> bool:
        now = time.time()
        recent = [t for t in self._login_failures.get(key, []) if now - t < LOGIN_ATTEMPT_WINDOW_SECONDS]
        self._login_failures[key] = recent
        return len(recent) >= LOGIN_MAX_ATTEMPTS

    def _record_login_failure(self, key: str) -> None:
        self._login_failures.setdefault(key, []).append(time.time())

    @staticmethod
    def _login_page(request_id: str, error: str | None = None) -> HTMLResponse:
        error_html = f'<p style="color:#b00020">{error}</p>' if error else ""
        return HTMLResponse(f"""\
<!doctype html>
<html><head><meta name="viewport" content="width=device-width, initial-scale=1"><title>lectern</title></head>
<body style="font-family: system-ui, sans-serif; max-width: 22rem; margin: 4rem auto; padding: 0 1rem;">
  <h1>lectern</h1>
  {error_html}
  <form method="post" action="/login">
    <input type="hidden" name="req" value="{request_id}">
    <label>Passphrase<br>
      <input type="password" name="passphrase" autofocus required style="width:100%; box-sizing:border-box; padding:.5rem; margin-top:.25rem;">
    </label>
    <button type="submit" style="margin-top:1rem; padding:.5rem 1rem;">Continue</button>
  </form>
</body></html>
""")

    async def handle_login(self, request: Request) -> Response:
        self._expire_pending()

        if request.method == "GET":
            request_id = request.query_params.get("req", "")
            if request_id not in self._pending:
                return HTMLResponse("Authorization request expired or unknown.", status_code=400)
            return self._login_page(request_id)

        form = await request.form()
        request_id = str(form.get("req", ""))
        passphrase = str(form.get("passphrase", ""))
        pending = self._pending.get(request_id)
        if pending is None:
            return HTMLResponse("Authorization request expired or unknown.", status_code=400)

        rate_key = self._rate_limit_key(request)
        if self._is_rate_limited(rate_key):
            return self._login_page(request_id, error="Too many attempts. Wait a minute and try again.")

        stored_hash = os.environ.get("LECTERN_PASS_HASH", "")
        if not stored_hash or not verify_passphrase(passphrase, stored_hash):
            self._record_login_failure(rate_key)
            return self._login_page(request_id, error="Incorrect passphrase.")

        del self._pending[request_id]
        client = self._clients.get(pending.client_id)
        if client is None:
            return HTMLResponse("Unknown client.", status_code=400)

        code = secrets.token_urlsafe(32)
        self._auth_codes[code] = AuthorizationCode(
            code=code,
            scopes=pending.params.scopes or [],
            expires_at=time.time() + AUTH_CODE_TTL_SECONDS,
            client_id=pending.client_id,
            code_challenge=pending.params.code_challenge,
            redirect_uri=pending.params.redirect_uri,
            redirect_uri_provided_explicitly=pending.params.redirect_uri_provided_explicitly,
            resource=pending.params.resource,
        )
        redirect_url = construct_redirect_uri(
            str(pending.params.redirect_uri), code=code, state=pending.params.state
        )
        return RedirectResponse(url=redirect_url, status_code=302)

    # --- codes / tokens ---

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        return self._auth_codes.get(authorization_code)

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        # one-time use: pop it now so a replayed code fails load_authorization_code
        self._auth_codes.pop(authorization_code.code, None)
        assert client.client_id is not None
        return self._issue_tokens(client.client_id, authorization_code.scopes)

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        token = self._refresh_tokens.get(refresh_token)
        if token is None or token.client_id != client.client_id:
            return None
        return token

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: RefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        # rotate: old refresh token is single-use
        self._refresh_tokens.pop(refresh_token.token, None)
        assert client.client_id is not None
        return self._issue_tokens(client.client_id, scopes)

    async def load_access_token(self, token: str) -> AccessToken | None:
        access_token = self._access_tokens.get(token)
        if access_token is None:
            return None
        if access_token.expires_at and access_token.expires_at < time.time():
            del self._access_tokens[token]
            return None
        return access_token

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        if isinstance(token, AccessToken):
            self._access_tokens.pop(token.token, None)
        else:
            self._refresh_tokens.pop(token.token, None)

    def _issue_tokens(self, client_id: str, scopes: list[str]) -> OAuthToken:
        access_token = secrets.token_urlsafe(32)
        refresh_token = secrets.token_urlsafe(32)
        now = time.time()
        self._access_tokens[access_token] = AccessToken(
            token=access_token,
            client_id=client_id,
            scopes=scopes,
            expires_at=int(now + ACCESS_TOKEN_TTL_SECONDS),
        )
        self._refresh_tokens[refresh_token] = RefreshToken(
            token=refresh_token,
            client_id=client_id,
            scopes=scopes,
            expires_at=int(now + REFRESH_TOKEN_TTL_SECONDS),
        )
        return OAuthToken(
            access_token=access_token,
            token_type="Bearer",
            expires_in=ACCESS_TOKEN_TTL_SECONDS,
            refresh_token=refresh_token,
            scope=" ".join(scopes) if scopes else None,
        )
