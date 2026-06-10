# proton-mcp-remote

> ✅ **STATUS: DEPLOYED & WORKING.** Proton **mail** tools run on a free Oracle VM behind OAuth, reachable from the Claude phone app with your PC off. This README is the **full 0-to-live deployment guide**. For *why* it's built this way and the exact runtime layout, see [`AS-BUILT.md`](AS-BUILT.md).

This project (**[`proton-mcp-remote`](https://github.com/bankenichi/proton-mcp-remote)**) runs a heavily-modified Proton MCP as an **always-on remote MCP server** so the Claude mobile/desktop apps can use it — no PC required. Mail is fully working; Drive/Pass are documented but not enabled (see [Limitations](#limitations)). The MCP began as a fork of [jorgenclaw/proton-mcp](https://github.com/jorgenclaw/proton-mcp) but has diverged substantially (remote OAuth transport, tool filtering, hydroxide backend); the vendored copy under `proton-mcp/` is what actually ships here.

---

## What you'll end up with

```
Phone / claude.ai ──HTTPS+OAuth──► Caddy (TLS) ──► proton-mcp (FastMCP + OAuth) ──► hydroxide ──► Proton
                                   on a $0 Oracle free-tier VM (Debian, 1 GB), all systemd-managed
```

- **Cost:** $0 (Oracle Always-Free) + your domain.
- **Mail backend:** a **fork of [hydroxide](https://github.com/emersion/hydroxide)** (in `../hydroxide`) with auth + IMAP fixes — *not* Proton Bridge (too heavy for 1 GB, same captcha).
- **Auth:** single-user OAuth 2.1 with permanent, restart-surviving tokens.

---

## ⚙️ Placeholders — replace these everywhere

Every command below uses these. Set them once and substitute throughout. **None of these are committed to this repo** (configs live on the VM / in gitignored files).

| Placeholder | Meaning | Example |
| --- | --- | --- |
| `example.com` | A domain you own with editable DNS | `mydomain.net` |
| `proton-mcp.example.com` | Subdomain for the MCP endpoint (A record → VM IP) | `mcp.mydomain.net` |
| `<VM_PUBLIC_IP>` | The VM's public IPv4 | `203.0.113.10` |
| `<VM_USER>` | SSH login user on the VM | `debian` |
| `<SSH_KEY>` | Path to your VM private key | `~/.ssh/oci.key` |
| `<PROTON_LOGIN>` | Your **main** Proton address (login identity) | `you@example.com` |
| `<PROTON_SEND_ADDRESS>` | Address to send *as* — **must be a real address on your Proton account** | `assistant@example.com` |
| `<APP_VERSION>` | Current Proton web-mail version (grab from browser DevTools → any `mail.proton.me/api` request → `x-pm-appversion` header) | `web-mail@5.0.117.9` |
| `<BRIDGE_PASSWORD>` | Printed by `hydroxide auth` — the key that decrypts the stored session | (generated) |
| `<OAUTH_USERNAME>` / `<OAUTH_PASSWORD>` | Credentials **you choose** to gate the connector (NOT your Proton password) | `me` / a strong passphrase |

---

## Prerequisites
- A domain with DNS you control (this guide assumes **Porkbun**, any registrar works).
- A Proton Mail account on a **custom domain** (so you can add the `<PROTON_SEND_ADDRESS>` address). The `proton-mail-bridge`/IMAP feature requires a **paid** Proton plan.
- An **Oracle Cloud** account (free tier; a card is needed for signup but the VM is free).
- On your **PC** (used once for the login dance): **Go** (`winget install GoLang.Go`), **Python 3 + Playwright** (`pip install playwright && playwright install chromium`), and an SSH client.

---

## Deploy: 0 → live

### 1. Provision the VM (Oracle, free)
Follow **[`deploy/PROVISION-debian-hydroxide.md`](deploy/PROVISION-debian-hydroxide.md)** Phase A for the exact console clicks. Summary:
- Create a **`VM.Standard.E2.1.Micro`** (1 GB AMD, Always-Free) instance. **Use the AMD micro, not the A1/ARM shape** — A1 is perpetually "out of capacity"; the AMD micro provisions instantly.
- OS: import & use **Debian 12 `genericcloud`** QCOW2 (custom image; the import steps are in the doc). Ubuntu Minimal also works if you skip the import.
- Create a VCN + **public subnet** (`mcp-public-subnet`), **assign a public IPv4**, upload your SSH key. Open **22/80/443** in the security list.
- Point DNS: A record `proton-mcp` → `<VM_PUBLIC_IP>`.

### 2. Base setup (on the VM)
Copy the bootstrap script up and run it (installs packages, ufw 22/80/443, fail2ban, swap, Caddy), then create the config dir:
```sh
scp -i <SSH_KEY> deploy/setup-host.sh <VM_USER>@<VM_PUBLIC_IP>:/tmp/
ssh -i <SSH_KEY> <VM_USER>@<VM_PUBLIC_IP> 'bash /tmp/setup-host.sh && mkdir -p ~/.proton-mcp && chmod 700 ~/.proton-mcp'
```

### 3. hydroxide (mail backend) — build + the auth dance
hydroxide is the tricky part because Proton blocks fresh logins with a captcha **from datacenter IPs**. The trick: **log in once from your home/residential IP, then copy the session to the VM** (the refresh token isn't captcha-gated, so the VM runs off it forever).

> 📖 The full why/how of the auth flow (v4 endpoints, app-version, the COMPOUND token, troubleshooting) lives in the fork's own doc: **[`../hydroxide/AUTH-MODERNIZATION.md`](../hydroxide/AUTH-MODERNIZATION.md)**. The steps below are the condensed version.

1. **Cross-compile** the fork on your PC and copy it up:
   ```
   cd hydroxide
   GOOS=linux GOARCH=amd64 CGO_ENABLED=0 go build -o hydroxide ./cmd/hydroxide
   scp -i <SSH_KEY> ./hydroxide <VM_USER>@<VM_PUBLIC_IP>:/tmp/
   ssh -i <SSH_KEY> <VM_USER>@<VM_PUBLIC_IP> 'sudo mv /tmp/hydroxide /usr/local/bin/ && sudo chmod +x /usr/local/bin/hydroxide'
   ```
2. **Authenticate on your PC** (residential IP, VPN off) — two terminals:
   ```
   # terminal 1
   go run ./cmd/hydroxide -app-version "<APP_VERSION>" -debug auth <PROTON_LOGIN>
   #   → enter password; it prints an HV token and waits
   # terminal 2
   python deploy/hv_solver.py "<HV token from terminal 1>"
   #   → a browser opens; solve the slider FAST; copy the COMPOUND token it prints
   # paste COMPOUND back into terminal 1 → enter 2FA → it prints <BRIDGE_PASSWORD>
   ```
3. **Transplant the session** to the VM and run it as a service (full steps in `PROVISION-debian-hydroxide.md` Phases C–E):
   ```
   scp -i <SSH_KEY> "%APPDATA%\hydroxide\auth.json" <VM_USER>@<VM_PUBLIC_IP>:/tmp/auth.json   # path is ~/.config/hydroxide/auth.json on Linux
   # on VM: mkdir -p ~/.config/hydroxide && mv /tmp/auth.json ~/.config/hydroxide/ && chmod 600 ~/.config/hydroxide/auth.json
   ```
   Store the bridge password (on the VM) — it goes in **both** vars, root-only:
   ```sh
   sudo tee /etc/hydroxide.env >/dev/null <<'EOF'
   HYDROXIDE_BRIDGE_PASS=<BRIDGE_PASSWORD>
   PROTON_BRIDGE_PASSWORD=<BRIDGE_PASSWORD>
   EOF
   sudo chmod 600 /etc/hydroxide.env
   sudo nano /etc/hydroxide.env        # paste the real <BRIDGE_PASSWORD> in both lines
   ```
   Install and start hydroxide as a service:
   ```sh
   sudo tee /etc/systemd/system/hydroxide.service >/dev/null <<'EOF'
   [Unit]
   Description=hydroxide ProtonMail bridge (IMAP+SMTP)
   After=network-online.target
   Wants=network-online.target
   [Service]
   ExecStart=/usr/local/bin/hydroxide serve
   EnvironmentFile=/etc/hydroxide.env
   Restart=always
   RestartSec=10
   User=<VM_USER>
   [Install]
   WantedBy=multi-user.target
   EOF
   sudo systemctl daemon-reload && sudo systemctl enable --now hydroxide
   ```
   Verify it's up and IMAP is listening locally:
   ```sh
   systemctl is-active hydroxide       # -> active
   ss -ltn | grep -E '1143|1025'       # -> 127.0.0.1:1143 and 127.0.0.1:1025 listening
   ```

### 4. Warm-session sidecar + the MCP
Deploy the MCP code into `/opt/proton-mcp` and build its venv (run on the VM, from the repo checkout):
```sh
sudo mkdir -p /opt/proton-mcp && sudo chown <VM_USER> /opt/proton-mcp
cp proton-mcp/proton_mcp.py proton-mcp/auth_provider.py proton-mcp/requirements.txt \
   deploy/serve_http.py deploy/hydroxide-keepalive.py /opt/proton-mcp/
python3 -m venv /opt/proton-mcp/.venv
/opt/proton-mcp/.venv/bin/pip install -r /opt/proton-mcp/requirements.txt
```
Write `~/.proton-mcp/bridge.json` — note **no password** (it comes from `/etc/hydroxide.env`); `from` is the address you send *as*:
```sh
cat > ~/.proton-mcp/bridge.json <<'EOF'
{ "username": "<PROTON_LOGIN>", "from": "<PROTON_SEND_ADDRESS>",
  "imap_host": "127.0.0.1", "imap_port": 1143,
  "smtp_host": "127.0.0.1", "smtp_port": 1025 }
EOF
chmod 600 ~/.proton-mcp/bridge.json
nano ~/.proton-mcp/bridge.json      # fill in the two <...> addresses
```
Install the keepalive sidecar (holds one IMAP connection so hydroxide doesn't tear down the session between calls — see the inline unit in `PROVISION-debian-hydroxide.md` Phase F):
```sh
sudo systemctl enable --now hydroxide-keepalive
```

### 5. OAuth + env + tool filter
Append the MCP config to `/etc/hydroxide.env` (on the VM). Replace `proton-mcp.example.com` with your subdomain and pick your own `<OAUTH_USERNAME>`/`<OAUTH_PASSWORD>` — these gate the connector and are **not** your Proton password:
```sh
sudo tee -a /etc/hydroxide.env >/dev/null <<'EOF'
MCP_OAUTH_ENABLE=1
MCP_PUBLIC_URL=https://proton-mcp.example.com
MCP_OAUTH_USERNAME=<OAUTH_USERNAME>
MCP_OAUTH_PASSWORD=<OAUTH_PASSWORD>
MCP_TOOL_PREFIXES=mail__          # only expose the working mail tools
MCP_OAUTH_TOKEN_TTL=0            # 0 = permanent tokens (survive restarts)
EOF
sudo nano /etc/hydroxide.env        # fill in the <...> values you just pasted
```
Install the MCP service and start it (the unit ships in the repo):
```sh
sudo cp deploy/systemd/proton-mcp.service /etc/systemd/system/
sudo sed -i 's/^User=debian/User=<VM_USER>/' /etc/systemd/system/proton-mcp.service   # only if your VM user isn't 'debian'
sudo systemctl daemon-reload && sudo systemctl enable --now proton-mcp
systemctl is-active proton-mcp      # -> active
```
⚠️ The unit uses **`Wants=hydroxide.service`**, NOT `Requires=` — so restarting hydroxide doesn't cascade-kill the MCP. Don't change that.

### 6. Caddy (TLS edge)
Write the Caddyfile (swap in your subdomain), then reload:
```sh
sudo tee /etc/caddy/Caddyfile >/dev/null <<'EOF'
proton-mcp.example.com {
    encode gzip
    reverse_proxy 127.0.0.1:8000 {
        header_up Host {upstream_hostport}   # required: satisfies the MCP's DNS-rebinding host check
        flush_interval -1
    }
}
EOF
sudo sed -i 's/proton-mcp.example.com/<your subdomain>/' /etc/caddy/Caddyfile   # or just edit the file
sudo systemctl reload caddy
```
Verify (replace the host): `curl -s https://proton-mcp.example.com/.well-known/oauth-authorization-server` returns JSON, and `curl -s -o /dev/null -w "%{http_code}" -X POST https://proton-mcp.example.com/mcp` returns **401** without a token.

### 7. Connect Claude
On **claude.ai** → Settings → Connectors → **Add custom connector** → `https://proton-mcp.example.com/mcp`. It auto-registers, shows *your* login page → enter `<OAUTH_USERNAME>`/`<OAUTH_PASSWORD>` → done. The connector syncs to your **phone**. Test: "check my unread Proton mail."

---

## Lessons learned (the stuff that cost us hours)

1. **Oracle free ARM (A1) is a capacity lottery** — perpetually "out of host capacity." The **AMD `E2.1.Micro` (1 GB)** is available instantly and free. Don't pay for the PAYG upgrade (it puts a ~$100 hold).
2. **Proton has no public API and modern anti-bot auth.** Upstream hydroxide can't log in. The fork needs: **v4 endpoints**, a real **`x-pm-appversion`**, a **cookie jar**, and — the big one — a **browser-solved captcha** (image-slider + PoW; Proton blocks scripted solvers). The verification token is a **compound** (`<HVtoken>:<pageToken><captchaToken>`), not the raw captcha token.
3. **The captcha only gates *fresh login*.** The refresh token isn't captcha-gated → **log in once on a residential IP, transplant `auth.json`** to the VM. The datacenter IP can't pass the captcha but happily uses the refresh token forever.
4. **Bridge vs hydroxide:** official Bridge is ~400 MB (needs a 2 GB box) and hits the *same* captcha. hydroxide is tens of MB → fits 1 GB.
5. **Claude connectors are OAuth-only** — no bearer-token/custom-header option in the UI. So you must run an OAuth server; we adapted the MCP SDK's `simple-auth` example into a single-user provider.
6. **Make OAuth tokens permanent and persist them to disk.** In-memory tokens + the default 1 h expiry mean every restart/hour breaks the phone connection.
7. **systemd `Requires=` cascades stop** — restarting the mail backend killed the MCP and it didn't come back. Use **`Wants=`**.
8. **MCP DNS-rebinding protection returns 421** behind a proxy unless Caddy rewrites the Host (`header_up Host {upstream_hostport}`).
9. **Email search is metadata-only** (subject/sender/recipients). Bodies are E2E-encrypted, so neither Proton nor hydroxide can full-text-search them without a local index.
10. **A keepalive connection matters** — hydroxide tears down the user session when no client is connected, forcing a slow full resync on the next call. One persistent IMAP connection keeps it warm.

---

## Troubleshooting

| Symptom | Likely cause | Fix |
| ------- | ------------ | --- |
| Claude: *"Couldn't register with the sign-in service"* | `proton-mcp.service` is down — often because hydroxide was restarted and a `Requires=` cascade stopped it | `systemctl status proton-mcp`; ensure the unit uses **`Wants=hydroxide.service`** not `Requires=`; `systemctl start proton-mcp`. |
| Connection drops after ~1 h or after a reboot | OAuth tokens were in-memory / short-lived | Confirm `MCP_OAUTH_TOKEN_TTL=0` (permanent) and that `~/.proton-mcp/oauth_state.json` exists and is being written (persisted clients + tokens). |
| `421 Misdirected Request` from the MCP | MCP DNS-rebinding guard rejects the proxied Host | Caddy must send `header_up Host {upstream_hostport}` (see step 6). |
| Mail sends but **From** address is wrong | `bridge.json` `from` not set (envelope follows the From header) | Set `"from": "<PROTON_SEND_ADDRESS>"` in `~/.proton-mcp/bridge.json` (or `PROTON_BRIDGE_FROM`); restart the MCP. |
| `mail__search_messages` returns nothing for body terms | Bodies are E2E-encrypted; search is metadata-only | Search by subject/sender/recipient. Body-text search needs a future local index. |
| `mail__get_thread` returns only the seed message | hydroxide build is missing the threading-header fix | Rebuild **this fork** (not upstream); see `../hydroxide/IMAP-MCP-COMPLETION.md`. |
| Tools missing / too many tools showing | `MCP_TOOL_PREFIXES` filter | Set `MCP_TOOL_PREFIXES=mail__` to expose only the 15 mail tools. |
| hydroxide login fails with `[9001]`/`[12087]` captcha errors | App-version stale, or wrong/expired verification token | See the auth troubleshooting table in **[`../hydroxide/AUTH-MODERNIZATION.md`](../hydroxide/AUTH-MODERNIZATION.md)**. |
| Mail backend 401s after weeks of working | Proton session invalidated (password change, logout-all, inactivity) | Repeat the residential-IP login + `auth.json` transplant (step 3). |
| The phone connector can't be turned off on one device only | Custom connectors are account-wide | Manage per-conversation via connector toggles; there's no per-device disable. |

---

## Limitations
- **Mail only.** `drive__`/`pass__`/`vpn__` are hidden via `MCP_TOOL_PREFIXES` (rclone/pass-cli aren't installed; `vpn__status` is VM-bound). Enabling them = install those backends, each needing its own Proton auth.
- **No body-text search** (see lesson 9).
- **No OAuth refresh tokens** — mitigated by permanent access tokens.

## Repo layout
| Path | What |
| --- | --- |
| `AS-BUILT.md` | The deployed reality + config locations + re-auth procedure |
| `deploy/PROVISION-debian-hydroxide.md` | The chosen-route step-by-step (VM → live) |
| `deploy/PROVISION-alpine-oracle.md` | Leanest-OS alternative (Alpine + hydroxide) |
| `deploy/serve_http.py` | Streamable-HTTP entrypoint + tool allowlist |
| `deploy/hydroxide-keepalive.py` | Warm-session sidecar |
| `deploy/hv_solver.py` | Browser-assisted captcha solver (Playwright) |
| `deploy/systemd/proton-mcp.service` | systemd unit for the MCP |
| `deploy/setup-host.sh` | Host bootstrap (packages, firewall, hardening) |
| `proton-mcp/auth_provider.py` | Single-user OAuth 2.1 provider |
| `proton-mcp/` | Vendored MCP (`proton_mcp.py`, `requirements.txt`, `setup.py`, `skill/`, templates) |

**Other hosts:** any always-on Linux box works (a paid VPS like Hetzner ~€4.49/mo, or a home Pi/PC behind Cloudflare Tunnel). Only the provisioning differs — everything from the base-setup step onward in this README is host-agnostic.

The hydroxide fork (with the auth + IMAP work) lives in its own repo. Its docs: **[`AUTH-MODERNIZATION.md`](../hydroxide/AUTH-MODERNIZATION.md)** (login/captcha) and **[`IMAP-MCP-COMPLETION.md`](../hydroxide/IMAP-MCP-COMPLETION.md)** (threading/flags/search).
