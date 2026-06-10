#!/usr/bin/env bash
# setup-host.sh — base provisioning for the Oracle Debian 12 VM.
# Idempotent: safe to re-run. Run as the `debian` sudo user: bash setup-host.sh
# Covers README step 2 (host packages + firewall + hardening). It does NOT
# install hydroxide or the app — those are later steps. The mail backend is
# hydroxide (a static Go binary), so NO Docker is needed.
set -euo pipefail

echo "[1/5] apt update + base packages"
sudo apt-get update -y
sudo apt-get install -y \
  git python3 python3-pip python3-venv \
  curl jq \
  ufw fail2ban unattended-upgrades \
  ca-certificates

echo "[2/5] Caddy"
if ! command -v caddy >/dev/null 2>&1; then
  sudo apt-get install -y debian-keyring debian-archive-keyring apt-transport-https
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' \
    | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' \
    | sudo tee /etc/apt/sources.list.d/caddy-stable.list >/dev/null
  sudo apt-get update -y
  sudo apt-get install -y caddy
fi

echo "[3/5] Firewall (default deny inbound; allow 22/80/443)"
sudo ufw --force reset
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow 22/tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw --force enable

echo "[4/5] fail2ban + automatic security updates"
sudo systemctl enable --now fail2ban
sudo dpkg-reconfigure -f noninteractive unattended-upgrades || true

echo "[5/5] config dirs"
mkdir -p "$HOME/.proton-mcp"
chmod 700 "$HOME/.proton-mcp"
sudo mkdir -p /var/log/caddy

echo "DONE. Verify: sudo ufw status; systemctl is-active fail2ban; caddy version"
