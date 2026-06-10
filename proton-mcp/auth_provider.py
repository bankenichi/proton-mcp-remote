"""Single-user OAuth 2.1 provider for the proton-mcp server.

Adapted from the MCP Python SDK example
(examples/servers/simple-auth/mcp_simple_auth/simple_auth_provider.py +
legacy_as_server.py). The MCP server acts as its own Authorization Server
(legacy combined mode): it serves OAuth discovery + DCR + authorize/token and
validates its own tokens locally. A single credential pair (env-configured)
gates the login form.

Enable by setting these env vars (see proton-mcp.service):
    MCP_OAUTH_ENABLE=1
    MCP_PUBLIC_URL=https://proton-mcp.example.com
    MCP_OAUTH_USERNAME=<you pick>
    MCP_OAUTH_PASSWORD=<you pick, strong>
"""
from __future__ import annotations

import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

from pydantic import AnyHttpUrl
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from mcp.server.fastmcp import FastMCP
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

MCP_SCOPE = "user"

# Access-token lifetime in seconds. 0 (default) = permanent / never expires —
# fine for a single-user server. Override with MCP_OAUTH_TOKEN_TTL.
TOKEN_TTL = int(os.environ.get("MCP_OAUTH_TOKEN_TTL", "0"))
# What to advertise as expires_in when permanent (clients want a positive int).
_PERMANENT_EXPIRES_IN = 100 * 365 * 24 * 3600


class SimpleOAuthProvider(OAuthAuthorizationServerProvider):
    """Credential-gated OAuth provider; tokens validated locally (in-memory)."""

    def __init__(self, username: str, password: str, server_url: str, state_path: str | None = None):
        self._username = username
        self._password = password
        self.server_url = server_url.rstrip("/")
        self.auth_callback_url = f"{self.server_url}/login"
        self.clients: dict[str, OAuthClientInformationFull] = {}
        self.auth_codes: dict[str, AuthorizationCode] = {}
        self.tokens: dict[str, AccessToken] = {}
        self.state_mapping: dict[str, dict[str, str | None]] = {}
        # Persist clients + tokens so a server restart doesn't drop the
        # connection (auth codes and login state are transient, not persisted).
        self._state_path = Path(
            state_path
            or os.environ.get("MCP_OAUTH_STATE")
            or (Path.home() / ".proton-mcp" / "oauth_state.json")
        )
        self._load_state()

    def _load_state(self) -> None:
        try:
            if not self._state_path.exists():
                return
            data = json.loads(self._state_path.read_text())
            for c in data.get("clients", []):
                obj = OAuthClientInformationFull.model_validate(c)
                self.clients[obj.client_id] = obj
            now = time.time()
            for t in data.get("tokens", []):
                obj = AccessToken.model_validate(t)
                if not obj.expires_at or obj.expires_at > now:
                    self.tokens[obj.token] = obj
            print(f"oauth: loaded {len(self.clients)} clients, {len(self.tokens)} tokens")
        except Exception as e:  # pragma: no cover - defensive
            print(f"oauth: failed to load state ({e}); starting fresh")

    def _save_state(self) -> None:
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "clients": [c.model_dump(mode="json") for c in self.clients.values()],
                "tokens": [t.model_dump(mode="json") for t in self.tokens.values()],
            }
            tmp = self._state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload))
            os.chmod(tmp, 0o600)
            tmp.replace(self._state_path)
        except Exception as e:  # pragma: no cover - defensive
            print(f"oauth: failed to save state ({e})")

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        return self.clients.get(client_id)

    async def register_client(self, client_info: OAuthClientInformationFull):
        if not client_info.client_id:
            raise ValueError("No client_id provided")
        self.clients[client_info.client_id] = client_info
        self._save_state()

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        state = params.state or secrets.token_hex(16)
        self.state_mapping[state] = {
            "redirect_uri": str(params.redirect_uri),
            "code_challenge": params.code_challenge,
            "redirect_uri_provided_explicitly": str(params.redirect_uri_provided_explicitly),
            "client_id": client.client_id,
            "resource": params.resource,
        }
        return f"{self.auth_callback_url}?state={state}&client_id={client.client_id}"

    async def get_login_page(self, state: str) -> HTMLResponse:
        if not state:
            raise HTTPException(400, "Missing state parameter")
        html = f"""<!DOCTYPE html>
<html><head><title>proton-mcp sign in</title>
<style>body{{font-family:Arial,sans-serif;max-width:420px;margin:40px auto;padding:20px}}
input{{width:100%;padding:9px;margin-top:5px;box-sizing:border-box}}
button{{margin-top:14px;background:#5b39c9;color:#fff;padding:10px 16px;border:0;cursor:pointer;width:100%}}</style>
</head><body>
<h2>proton-mcp</h2>
<p>Sign in to authorize this connector.</p>
<form action="{self.server_url}/login/callback" method="post">
  <input type="hidden" name="state" value="{state}">
  <div><label>Username</label><input type="text" name="username" required autofocus></div>
  <div><label>Password</label><input type="password" name="password" required></div>
  <button type="submit">Sign In</button>
</form></body></html>"""
        return HTMLResponse(content=html)

    async def handle_login_callback(self, request: Request) -> Response:
        form = await request.form()
        username = form.get("username")
        password = form.get("password")
        state = form.get("state")
        if not username or not password or not state:
            raise HTTPException(400, "Missing username, password, or state")
        if not isinstance(username, str) or not isinstance(password, str) or not isinstance(state, str):
            raise HTTPException(400, "Invalid parameter types")
        redirect_uri = await self._complete_login(username, password, state)
        return RedirectResponse(url=redirect_uri, status_code=302)

    async def _complete_login(self, username: str, password: str, state: str) -> str:
        state_data = self.state_mapping.get(state)
        if not state_data:
            raise HTTPException(400, "Invalid state parameter")
        redirect_uri = state_data["redirect_uri"]
        code_challenge = state_data["code_challenge"]
        redirect_uri_provided_explicitly = state_data["redirect_uri_provided_explicitly"] == "True"
        client_id = state_data["client_id"]
        resource = state_data.get("resource")
        assert redirect_uri is not None and code_challenge is not None and client_id is not None

        if not (secrets.compare_digest(username, self._username) and secrets.compare_digest(password, self._password)):
            raise HTTPException(401, "Invalid credentials")

        new_code = f"mcp_{secrets.token_hex(16)}"
        self.auth_codes[new_code] = AuthorizationCode(
            code=new_code,
            client_id=client_id,
            redirect_uri=AnyHttpUrl(redirect_uri),
            redirect_uri_provided_explicitly=redirect_uri_provided_explicitly,
            expires_at=time.time() + 300,
            scopes=[MCP_SCOPE],
            code_challenge=code_challenge,
            resource=resource,
            subject=username,
        )
        del self.state_mapping[state]
        return construct_redirect_uri(redirect_uri, code=new_code, state=state)

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        return self.auth_codes.get(authorization_code)

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        if authorization_code.code not in self.auth_codes:
            raise ValueError("Invalid authorization code")
        if not client.client_id:
            raise ValueError("No client_id provided")
        mcp_token = f"mcp_{secrets.token_hex(32)}"
        expires_at = None if TOKEN_TTL <= 0 else int(time.time()) + TOKEN_TTL
        self.tokens[mcp_token] = AccessToken(
            token=mcp_token,
            client_id=client.client_id,
            scopes=authorization_code.scopes,
            expires_at=expires_at,
            resource=authorization_code.resource,
            subject=authorization_code.subject,
        )
        del self.auth_codes[authorization_code.code]
        self._save_state()
        return OAuthToken(
            access_token=mcp_token,
            token_type="Bearer",
            expires_in=(TOKEN_TTL if TOKEN_TTL > 0 else _PERMANENT_EXPIRES_IN),
            scope=" ".join(authorization_code.scopes),
        )

    async def load_access_token(self, token: str) -> AccessToken | None:
        access_token = self.tokens.get(token)
        if not access_token:
            return None
        if access_token.expires_at and access_token.expires_at < time.time():
            del self.tokens[token]
            self._save_state()
            return None
        return access_token

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        return None

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        raise NotImplementedError("Refresh tokens not supported")

    async def revoke_token(self, token: str, token_type_hint: str | None = None) -> None:  # type: ignore[override]
        if self.tokens.pop(token, None) is not None:
            self._save_state()


def build_authed_server() -> FastMCP:
    """Construct a FastMCP server with single-user OAuth enabled."""
    public_url = os.environ["MCP_PUBLIC_URL"].rstrip("/")
    username = os.environ.get("MCP_OAUTH_USERNAME", "admin")
    password = os.environ["MCP_OAUTH_PASSWORD"]

    provider = SimpleOAuthProvider(username, password, public_url)
    auth_settings = AuthSettings(
        issuer_url=AnyHttpUrl(public_url),
        client_registration_options=ClientRegistrationOptions(
            enabled=True,
            valid_scopes=[MCP_SCOPE],
            default_scopes=[MCP_SCOPE],
        ),
        required_scopes=[MCP_SCOPE],
        resource_server_url=None,
    )

    server = FastMCP(name="proton-mcp", auth_server_provider=provider, auth=auth_settings)

    @server.custom_route("/login", methods=["GET"])
    async def _login_page(request: Request) -> Response:
        state = request.query_params.get("state")
        if not state:
            raise HTTPException(400, "Missing state parameter")
        return await provider.get_login_page(state)

    @server.custom_route("/login/callback", methods=["POST"])
    async def _login_callback(request: Request) -> Response:
        return await provider.handle_login_callback(request)

    return server
