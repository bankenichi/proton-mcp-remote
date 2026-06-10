# AS-BUILT — proton-mcp remote (what actually shipped)

This file records the **deployed reality**. `README.md` is the step-by-step deploy guide; this is the reference for what's actually running and why. Read the README to deploy, this to understand/operate.

## Final stack

```
Phone / claude.ai
   │  HTTPS (OAuth 2.1 bearer)
   ▼
Caddy :443  (Let's Encrypt, reverse proxy, Host-rewrite)   proton-mcp.<domain>
   ▼  127.0.0.1:8000
proton-mcp (FastMCP, streamable-http)
   ├─ OAuth 2.1 AS (single-user, permanent persistent tokens)
   └─ 15 mail__ tools  ──IMAP/SMTP 127.0.0.1:1143/1025──►  hydroxide (fork)  ──►  Proton
hydroxide-keepalive (holds 1 persistent IMAP conn so the session never tears down)
```

- **Host:** Oracle Cloud Always-Free **E2.1.Micro** (1 GB AMD), **Debian 12** (custom QCOW2 import). ~300–400 MB RAM in use.
- **Mail backend:** the **hydroxide fork** (`../hydroxide`), not Proton Bridge. Bridge was too heavy for 1 GB and hits the same captcha.
- **Total cost:** $0 (free tier) + the domain.

## systemd services (all `Restart=always`, `Wants=hydroxide` — NOT `Requires`, so restarting hydroxide doesn't cascade-kill the others)

| Service | Role | Key config |
| --- | --- | --- |
| `hydroxide.service` | `hydroxide serve` — IMAP/SMTP/CardDAV on localhost | `EnvironmentFile=/etc/hydroxide.env` (`HYDROXIDE_BRIDGE_PASS`) |
| `hydroxide-keepalive.service` | persistent IMAP conn, keeps session warm | `/opt/proton-mcp/hydroxide-keepalive.py`, `PROTON_BRIDGE_PASSWORD` |
| `proton-mcp.service` | the MCP over streamable-http + OAuth | `/opt/proton-mcp/serve_http.py`, env below |
| `caddy.service` | TLS edge + reverse proxy | `/etc/caddy/Caddyfile` |

## Config locations (on the VM)
- `/etc/hydroxide.env` (root, 600) — `HYDROXIDE_BRIDGE_PASS`, `PROTON_BRIDGE_PASSWORD`, `MCP_OAUTH_ENABLE=1`, `MCP_PUBLIC_URL`, `MCP_OAUTH_USERNAME`, `MCP_OAUTH_PASSWORD`, `MCP_TOOL_PREFIXES=mail__`.
- `~/.proton-mcp/bridge.json` (600) — `username` (main account, login identity), `from` (the **assistant** sending address), ports. **No password** (comes from env).
- `~/.config/hydroxide/auth.json` (600) — hydroxide's encrypted Proton session (transplanted from a residential-IP login; see Auth below).
- `~/.proton-mcp/oauth_state.json` (600) — persisted OAuth clients + tokens (survives restarts).
- `~/.proton-mcp/html_signature.txt` — outgoing signature.

## The auth solution (the hard part — full writeup in `../hydroxide/AUTH-MODERNIZATION.md`)
Upstream hydroxide can't log into modern Proton. The fork adds, in order of necessity:
1. **v4 endpoints** (`/auth/v4/info`, `/auth/v4`, `/auth/v4/2fa`, `/auth/v4/refresh`).
2. **App version** — pass `-app-version "web-mail@<ver>"` (default `Other` triggers captcha).
3. **Cookie jar** on the HTTP client.
4. **Browser-assisted captcha** — Proton requires human verification for a fresh login (image-slider + PoW, bot-protected, can't be scripted from a datacenter). The fork prints the HV token and reads a solved token from stdin; **`deploy/hv_solver.py`** (Playwright) solves the slider in a real browser and returns the **COMPOUND** token (`<HVtoken>:<pageToken><captchaToken>`), which the fork sends as `x-pm-human-verification-token` to retry `/auth/v4`.

**Key fact:** the captcha is only needed for a *fresh login*. The refresh token in `auth.json` is **not** captcha-gated, so the VM runs indefinitely off it. The login was done once on a **residential IP** (PC) and `auth.json` transplanted to the VM.

### Re-auth procedure (only if the session is ever fully invalidated)
1. On a residential machine: `go run ./cmd/hydroxide -app-version "web-mail@<ver>" -debug auth <user>`
2. In another terminal: `python hv_solver.py "<HV token>"`, solve the slider **fast**, paste the `COMPOUND` value back.
3. `scp` the resulting `auth.json` to `~/.config/hydroxide/` on the VM, `systemctl restart hydroxide`.

## OAuth (proton-mcp)
- Single-user OAuth 2.1 AS built into the MCP (`proton-mcp/auth_provider.py`, adapted from the MCP SDK `simple-auth` legacy example). Credential gate = `MCP_OAUTH_USERNAME`/`MCP_OAUTH_PASSWORD` (**not** the Proton password).
- **Permanent tokens** (`expires_at=None`), **persisted** to `oauth_state.json` → survives restarts, no re-login. Tune with `MCP_OAUTH_TOKEN_TTL` (0 = permanent).
- Claude connects via Dynamic Client Registration → login page → token.

## Fork fixes beyond auth (`hydroxide/imap/`)
- **In-Reply-To / References** headers emitted → `mail__get_thread` works.
- **Flag replace semantics** for `STORE FLAGS` → `mail__mark_message` works.
- **SEARCH over metadata** (subject/sender/recipients) → `mail__search_messages` works. **Body-text search is NOT possible** (bodies are E2E-encrypted, not in the local cache) — same limitation as Proton's own default search.

## Known limitations / future work
- **Mail only.** `drive__`/`pass__`/`vpn__` tools are hidden (`MCP_TOOL_PREFIXES=mail__`) because rclone/pass-cli aren't installed and `vpn__status` is inherently VM-bound. Enabling Drive/Pass = install those backends (each needs its own Proton auth, likely another captcha).
- **No body-text search** without a future local indexer.
- **No OAuth refresh tokens** — mitigated by permanent access tokens.
- **Residual risk:** Proton creds + decrypted keys live on a cloud VM (no full-disk encryption on Oracle boot volumes); mitigated by firewall (22/80/443 only), fail2ban, key-only SSH, scoped revocable Bridge app password.

## Two-MCP setup
The operator also runs the full upstream `.mcpb` locally in Claude Desktop. Both coexist (tools are namespaced per connector). Preference: full local on PC, this remote on phone. Custom connectors are account-wide (can't be disabled per-device) — manage via per-conversation connector toggles.

## Future: hosting more MCP servers on the same VM
The box can be a multi-MCP hub. Pattern: each server on its own localhost port (`:8000`, `:8001`, …) as its own `*.service` (all `Wants=`, not `Requires=`), fronted by Caddy via **subdomain-per-server** (one A record + auto-cert each) or path-per-server. Stand the OAuth issuer up once and have each server validate against it (the `auth_provider.py` module is reusable). Memory is the ceiling on the 1 GB box (~1–1.5 GB headroom free); lightweight MCPs are tens of MB each.
