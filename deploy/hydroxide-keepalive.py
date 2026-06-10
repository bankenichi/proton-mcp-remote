#!/usr/bin/env python3
"""hydroxide-keepalive.py — keep hydroxide's user session warm.

Holds ONE persistent IMAP connection to hydroxide so its per-user session
(warm DB cache + 30s event poller) never tears down between proton-mcp tool
calls. Without this, every short-lived MCP connection that brings numClients
to 0 triggers a full mailbox resync on the next call.

Reads creds from ~/.proton-mcp/bridge.json (same file the MCP uses); the
Bridge/hydroxide app password may instead come from PROTON_BRIDGE_PASSWORD.
Idle footprint is negligible. Reconnects automatically on failure.
"""
import imaplib
import json
import os
import time

CFG = os.path.expanduser("~/.proton-mcp/bridge.json")
NOOP_EVERY = 240   # seconds between keepalive NOOPs
RETRY_AFTER = 10   # seconds to wait before reconnecting after an error


def load_config():
    with open(CFG) as f:
        c = json.load(f)
    host = c.get("imap_host", "127.0.0.1")
    port = int(c.get("imap_port", 1143))
    user = c["username"]
    pw = os.environ.get("PROTON_BRIDGE_PASSWORD") or c.get("password")
    if not pw:
        raise SystemExit("no password: set PROTON_BRIDGE_PASSWORD or 'password' in bridge.json")
    return host, port, user, pw


def main():
    host, port, user, pw = load_config()
    while True:
        m = None
        try:
            m = imaplib.IMAP4(host, port)  # plaintext: hydroxide IMAP is localhost-only
            m.login(user, pw)
            m.select("INBOX", readonly=True)
            print(f"keepalive: connected {host}:{port} as {user}", flush=True)
            while True:
                time.sleep(NOOP_EVERY)
                typ, _ = m.noop()
                if typ != "OK":
                    raise imaplib.IMAP4.error(f"NOOP returned {typ}")
        except Exception as e:
            print(f"keepalive: connection lost: {e}; retrying in {RETRY_AFTER}s", flush=True)
            if m is not None:
                try:
                    m.logout()
                except Exception:
                    pass
            time.sleep(RETRY_AFTER)


if __name__ == "__main__":
    main()
