# deploy/ — ready-made artifacts

Deterministic files you copy onto the VM. Do not improvise replacements for
these; adapt only the marked placeholders. The full step-by-step deploy guide is
the top-level `../README.md`; these are the files it references.

| File | Goes to (on VM) | Adapt |
| --- | --- | --- |
| `setup-host.sh` | run once as `debian` | none |
| `serve_http.py` | `/opt/proton-mcp/serve_http.py` | none |
| `hydroxide-keepalive.py` | `/opt/proton-mcp/hydroxide-keepalive.py` | none |
| `systemd/proton-mcp.service` | `/etc/systemd/system/` | `User=` if not `debian` |
| `Caddyfile` | `/etc/caddy/Caddyfile` | replace `proton-mcp.example.com` |
| `hv_solver.py` | run on a **residential-IP** machine (login only) | none |

The `hydroxide.service` and `hydroxide-keepalive.service` units are inlined in
`PROVISION-debian-hydroxide.md` (Phases E and F).

Placeholders to replace everywhere: `proton-mcp.example.com` → real subdomain;
`debian` → actual VM user if different; `your@proton.me` → real Proton address.

The OAuth layer is **not** a separate file here — it lives in the vendored MCP at
`../proton-mcp/auth_provider.py` and is enabled via `MCP_OAUTH_ENABLE=1` in
`/etc/hydroxide.env`. See `../README.md` step 5.
