# Lean path — Alpine + hydroxide on Oracle micro (1 GB)

> ⚠️ NOT the chosen route. The decided deployment is **`PROVISION-debian-hydroxide.md`** (Debian genericcloud + hydroxide) — Alpine is blocked on a clean OCI image (no generic/NoCloud qcow2 currently published; aws/azure variants won't take the SSH key on OCI's metadata service). Kept here only as the theoretical leanest option if a proper NoCloud Alpine image is built later.

The minimal-overhead stack for a 1 GB box: **Alpine Linux** (~30 MB idle) + **hydroxide** (static Go binary, tens of MB) instead of Ubuntu + official Bridge. Only use this if you've committed to hydroxide for mail — Alpine is musl libc, so official Proton Bridge's glibc `.deb` will NOT run here.

Target shape: `VM.Standard.E2.1.Micro` (AMD, x86_64, 1 OCPU/8 / 1 GB) — usually available without the A1 capacity lottery. Domain: `proton-mcp.example.com` (Porkbun A record → instance public IP).

> Note: Oracle has **no stock Alpine image** — you import one as a custom image (Steps 1–3). If that's more friction than you want, fall back to `Canonical Ubuntu Minimal` and skip to Step 4; OS overhead is then ~150 MB but no import needed.

## 1. Get the Alpine cloud image (on your PC)
Use the **cloud + cloud-init + UEFI** variant for x86_64 (cloud-init lets Oracle inject your SSH key). From `https://dl-cdn.alpinelinux.org/alpine/<latest 3.x>/releases/cloud/` grab the file like:
`generic_alpine-<ver>-x86_64-uefi-cloudinit-r0.qcow2`
(Verify the current 3.x version and exact filename — the `cloudinit` UEFI generic image is the one to use.)

## 2. Upload to OCI Object Storage
OCI Console → Storage → Buckets → create a bucket (e.g. `images`) → Upload the `.qcow2`.

## 3. Import as a Custom Image
Console → Compute → Custom Images → **Import image**:
- Compartment: `<your-compartment> (root)`
- Name: `alpine-cloud`
- Source: Object Storage → select the bucket + the `.qcow2`
- Image type: **QCOW2**
- Launch mode: **Paravirtualized**
Wait for it to finish importing (state = Available).

## 4. Launch the instance
Console → Compute → Instances → Create:
- Image: **your `alpine-cloud` custom image** (or Ubuntu Minimal if you skipped 1–3)
- Shape: **VM.Standard.E2.1.Micro**
- Networking: existing VCN `proton-mcp-vcn` → public subnet `mcp-public-subnet` → **assign public IPv4**
- SSH key: paste your existing public key
Copy the public IP. (CLI alternative: `oci compute instance launch --compartment-id <COMP> --availability-domain <AD> --shape VM.Standard.E2.1.Micro --subnet-id <SUBNET> --image-id <alpine custom image OCID> --assign-public-ip true --metadata file:///path/to/metadata.json` — note E2.1.Micro takes no `--shape-config`.)

## 5. First login
Default Alpine cloud user is usually `alpine` (sudo via `doas`). If login as `alpine` fails, try `root`.
```
ssh alpine@<PUBLIC_IP>
```

## 6. Base setup (on the box)
```sh
doas apk update && doas apk upgrade
doas apk add ca-certificates caddy curl bash
# --- swap (essential on 1 GB) ---
doas dd if=/dev/zero of=/swapfile bs=1M count=2048
doas chmod 600 /swapfile
doas mkswap /swapfile
doas swapon /swapfile
echo '/swapfile swap swap defaults 0 0' | doas tee -a /etc/fstab
# --- config dir for hydroxide ---
mkdir -p ~/.config/hydroxide
```
Open ports 22/80/443 are handled by your existing VCN security list; Alpine has no host firewall by default (add `awall`/`iptables` later if you want belt-and-suspenders).

## 7. Get the hydroxide binary (cross-compile on your PC — don't build on the box)
On your Windows PC, in the `hydroxide` repo (confirm the main package path with `ls cmd`):
```powershell
$env:GOOS="linux"; $env:GOARCH="amd64"; $env:CGO_ENABLED="0"
go build -o hydroxide ./cmd/hydroxide
```
Copy it over and make it executable:
```powershell
scp .\hydroxide alpine@<PUBLIC_IP>:/tmp/hydroxide
```
```sh
doas mv /tmp/hydroxide /usr/local/bin/hydroxide && doas chmod +x /usr/local/bin/hydroxide
```
(Static, CGO-off Go binary runs on musl with no extra libs.)

## 8. Authenticate hydroxide (one-time, interactive — you do this)
```sh
hydroxide auth your@proton.me
```
Enter your Proton password + 2FA. It prints a **bridge password** — save it; that's what the MCP uses as `PROTON_BRIDGE_PASSWORD`. Credentials are stored encrypted under `~/.config/hydroxide`.

## 9. Run hydroxide as an OpenRC service (Alpine has no systemd)
Create `/etc/init.d/hydroxide`:
```sh
#!/sbin/openrc-run
name="hydroxide"
description="hydroxide ProtonMail bridge (IMAP+SMTP)"
command="/usr/local/bin/hydroxide"
command_args="serve"
command_background=true
command_user="alpine"
pidfile="/run/hydroxide.pid"
output_log="/var/log/hydroxide.log"
error_log="/var/log/hydroxide.log"
depend() { need net; after firewall; }
```
```sh
doas chmod +x /etc/init.d/hydroxide
doas rc-update add hydroxide default
doas rc-service hydroxide start
doas rc-service hydroxide status
```
`hydroxide serve` runs IMAP (127.0.0.1:1143), SMTP (127.0.0.1:1025), CardDAV. Those ports match the MCP's `bridge.json` exactly — no MCP change needed. (If you only want mail, swap `serve` for two services running `imap` and `smtp`.)

## 10. Idle-reclamation guard (E2.1.Micro only)
Oracle reclaims idle Always-Free **AMD micro** instances. Add a tiny keepalive so it never looks idle:
```sh
echo '*/5 * * * * ping -c1 1.1.1.1 >/dev/null 2>&1; cat /proc/loadavg >/dev/null' | doas tee /etc/periodic/15min/keepalive >/dev/null
```
(Or rely on hydroxide's event polling, which generates periodic network traffic — but the explicit ping is safer.)

## 11. MCP + Caddy
- The proton-mcp Python server, its OAuth layer, and Caddy install the same as the main `README.md` (steps 4–6) — but as **OpenRC services**, not systemd. Translate the `proton-mcp.service` unit into an `/etc/init.d/` script mirroring Step 9. Caddyfile is unchanged (`deploy/Caddyfile`, swap the domain).
- Point the MCP at hydroxide via `~/.proton-mcp/bridge.json`: `imap_host 127.0.0.1`, `imap_port 1143`, `smtp_port 1025`, and `PROTON_BRIDGE_PASSWORD` = the bridge password from Step 8.

## What changes vs the main plan
- **OS:** Alpine (apk, OpenRC, doas, musl) instead of Ubuntu (apt, systemd, sudo, glibc).
- **Mail backend:** hydroxide static binary instead of Proton Bridge in Docker. No Docker needed at all → big RAM/disk save.
- **Services:** OpenRC init scripts instead of systemd units.
- **Everything else** (MCP code, OAuth design, Caddy, connector URL, phone test) is the same.
