# CHOSEN ROUTE — Debian 12 + hydroxide (Oracle E2.1.Micro, 1 GB)

This is the decided deployment. Stack:

- **OS:** Debian 12 genericcloud (custom-imported QCOW2) — glibc, systemd, ~120 MB idle.
- **Mail backend:** **hydroxide** (this fork, with the IMAP threading + flag fixes) as a static Go binary — not Proton Bridge.
- **Warm session:** `hydroxide-keepalive.py` sidecar holds one persistent IMAP connection 24/7 so the user session never tears down (no per-call resync). hydroxide's built-in 30 s event poller handles freshness — left at stock 30 s (email is async; sub-minute is plenty).
- **MCP:** proton-mcp Python server over streamable-HTTP, talking to hydroxide on `127.0.0.1:1143/1025`.
- **Edge:** Caddy (TLS + OAuth) → `proton-mcp.example.com`.

Total RAM ≈ 300–390 MB → comfortable on 1 GB with ~600 MB headroom. Swap added anyway.

Placeholders: `$VM` = instance public IP, `$USER` = `debian`.

---

## Phase A — Create the VM (human; image already imported)
- [ ] A.1 Console → Compute → Instances → Create: Image = custom **`debian12-cloud`**; Shape = **VM.Standard.E2.1.Micro**; Networking = VCN `proton-mcp-vcn` → subnet `mcp-public-subnet` → **Assign public IPv4 ON**; paste your SSH public key. Create.
  PASS: instance Running; note `$VM`.
- [ ] A.2 `ssh debian@$VM` succeeds.
- [ ] A.3 DNS: Porkbun A record `proton-mcp` → `$VM`. PASS: `dig +short proton-mcp.example.com` = `$VM`.

## Phase B — Base setup (on the box)
- [ ] B.1 Packages + hardening:
  ```sh
  sudo apt-get update && sudo apt-get -y upgrade
  sudo apt-get install -y caddy python3 python3-venv python3-pip git ca-certificates curl ufw fail2ban unattended-upgrades
  sudo ufw default deny incoming; sudo ufw default allow outgoing
  sudo ufw allow 22/tcp; sudo ufw allow 80/tcp; sudo ufw allow 443/tcp; sudo ufw --force enable
  sudo systemctl enable --now fail2ban
  ```
  (If `caddy` isn't in Debian's repo, add Caddy's apt repo per `setup-host.sh`.)
  PASS: `ufw status` shows 22/80/443; `caddy version` prints.
- [ ] B.2 Swap (cheap insurance even though we have headroom):
  ```sh
  sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
  echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
  ```
  PASS: `free -m` shows 2048 swap.
- [ ] B.3 Config dir: `mkdir -p ~/.proton-mcp && chmod 700 ~/.proton-mcp`
- [ ] B.4 Idle-reclamation guard (E2.1.Micro gets reclaimed if idle):
  ```sh
  ( crontab -l 2>/dev/null; echo '*/10 * * * * ping -c1 1.1.1.1 >/dev/null 2>&1' ) | crontab -
  ```
  (The always-on hydroxide poller + keepalive already generate steady traffic, but this is belt-and-suspenders.)

## Phase C — hydroxide binary (cross-compile on your PC, don't build on the box)
- [ ] C.1 In the `hydroxide` repo on your PC:
  ```powershell
  $env:GOOS="linux"; $env:GOARCH="amd64"; $env:CGO_ENABLED="0"
  go build -o hydroxide ./cmd/hydroxide
  ```
- [ ] C.2 Copy + install:
  ```powershell
  scp .\hydroxide debian@${VM}:/tmp/hydroxide
  ```
  ```sh
  sudo mv /tmp/hydroxide /usr/local/bin/hydroxide && sudo chmod +x /usr/local/bin/hydroxide
  ```
  PASS: `hydroxide --help` runs (static binary, no extra libs).

## Phase D — Authenticate hydroxide (one-time, interactive — human)
- [ ] D.1 `hydroxide auth your@proton.me` → enter Proton password + 2FA.
  PASS: it prints a **bridge password** — save it. Creds stored encrypted in `~/.config/hydroxide`.

## Phase E — Run hydroxide as a service
- [ ] E.1 `/etc/systemd/system/hydroxide.service`:
  ```ini
  [Unit]
  Description=hydroxide ProtonMail bridge (IMAP+SMTP)
  After=network-online.target
  Wants=network-online.target
  [Service]
  ExecStart=/usr/local/bin/hydroxide serve
  Restart=always
  RestartSec=10
  User=debian
  [Install]
  WantedBy=multi-user.target
  ```
  ```sh
  sudo systemctl daemon-reload && sudo systemctl enable --now hydroxide
  ```
  PASS: `systemctl is-active hydroxide` = active; `ss -ltn` shows `127.0.0.1:1143` and `127.0.0.1:1025`.
- [ ] E.2 IMAP smoke test with the bridge password (`$BPW`):
  ```sh
  python3 - <<PY
  import imaplib; m=imaplib.IMAP4("127.0.0.1",1143); m.login("your@proton.me","$BPW"); print(m.list()[0]); m.logout()
  PY
  ```
  PASS: prints `OK` + mailbox list.

## Phase F — Wire config + keepalive sidecar
- [ ] F.1 `~/.proton-mcp/bridge.json` (perms 600); password comes via env or here:
  ```json
  { "username":"your@proton.me", "imap_host":"127.0.0.1", "imap_port":1143, "smtp_host":"127.0.0.1", "smtp_port":1025, "from":"your@proton.me" }
  ```
  Store `$BPW` in `/etc/hydroxide.env` as `PROTON_BRIDGE_PASSWORD=...` (and `HYDROXIDE_BRIDGE_PASS=...`), root-only `chmod 600` — do not commit it.
- [ ] F.2 Copy `deploy/hydroxide-keepalive.py` → `/opt/proton-mcp/hydroxide-keepalive.py`.
- [ ] F.3 `/etc/systemd/system/hydroxide-keepalive.service`:
  ```ini
  [Unit]
  Description=hydroxide keepalive (warm session)
  After=hydroxide.service
  Wants=hydroxide.service
  [Service]
  ExecStart=/usr/bin/python3 /opt/proton-mcp/hydroxide-keepalive.py
  Environment=PROTON_BRIDGE_PASSWORD=...
  Restart=always
  RestartSec=10
  User=debian
  [Install]
  WantedBy=multi-user.target
  ```
  ```sh
  sudo systemctl daemon-reload && sudo systemctl enable --now hydroxide-keepalive
  ```
  PASS: log shows `keepalive: connected 127.0.0.1:1143`; hydroxide stays warm across MCP connects (no "Synchronizing mailbox" spam in `journalctl -u hydroxide` between calls).

## Phase G — proton-mcp server
- [ ] G.1 Deploy the Python MCP to `/opt/proton-mcp` (`proton_mcp.py`, `auth_provider.py`, `requirements.txt`, `serve_http.py`) and `~/.proton-mcp/html_signature.txt`; make a venv, install deps. (README step 4.)
- [ ] G.2 `proton-mcp.service` = `deploy/systemd/proton-mcp.service` (`User=debian`, `EnvironmentFile=/etc/hydroxide.env`, runs `serve_http.py` on `127.0.0.1:8000`, **`Wants=hydroxide.service`** not Requires). PASS: `curl -s -o /dev/null -w "%{http_code}" -X POST 127.0.0.1:8000/mcp` returns an HTTP status.

## Phase H — OAuth + Caddy + Claude
- [ ] H.1 OAuth + Caddy: set the `MCP_OAUTH_*` env in `/etc/hydroxide.env` (README step 5) — the single-user OAuth server is `proton-mcp/auth_provider.py`, enabled via `MCP_OAUTH_ENABLE=1`. Caddyfile reverse-proxies `proton-mcp.example.com` → `127.0.0.1:8000` with `header_up Host {upstream_hostport}` (README step 6).
- [ ] H.2 Reboot test: `sudo reboot`; after, all of `hydroxide`, `hydroxide-keepalive`, `proton-mcp`, `caddy` come back (`systemctl is-enabled` all = enabled) and `https://proton-mcp.example.com/mcp` answers (401 unauth).
- [ ] H.3 Add custom connector on claude.ai → `https://proton-mcp.example.com/mcp` → OAuth login → **15 mail tools** (filtered via `MCP_TOOL_PREFIXES=mail__`). Test `mail__get_unread`, `mail__list_folders`, `mail__get_thread` (validates header fix), `mail__mark_message` (validates flag fix), `mail__search_messages`, from web then **phone with PC off**.

## Service summary (all `Restart=always`, enabled)
`hydroxide` → `hydroxide-keepalive` (needs hydroxide) → `proton-mcp` (needs hydroxide) → `caddy`. A reboot brings the whole stack back unattended.

## Notes
- This fork's IMAP fixes (In-Reply-To/References + flag replace + metadata search) are required for `get_thread`, flag, and search tools — make sure C.1 builds **this** repo, not upstream.
- The captcha login (Phase D) only works from a **residential IP** — see `README.md` step 3 (and `AS-BUILT.md`) for the full login dance + `auth.json` transplant.
