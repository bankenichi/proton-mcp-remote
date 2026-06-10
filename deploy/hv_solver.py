#!/usr/bin/env python3
"""hv_solver.py — browser-assisted Proton human-verification (captcha) solver.

Opens Proton's captcha in a real Chromium window; you solve the slider; it
captures the verification token the ForceWebMessaging page emits to its native
parent and prints it. Paste that into the waiting `hydroxide auth` prompt.

Setup (once):
    pip install playwright
    playwright install chromium

Usage:
    python3 hv_solver.py "<HV_TOKEN printed by hydroxide>"
"""
import re
import sys
import time
import json
import urllib.parse

from playwright.sync_api import sync_playwright

CAPTCHA_URL = "https://account-api.proton.me/core/v4/captcha?Token={token}&ForceWebMessaging=1"

# Capture BOTH directions: messages this page receives, and messages it sends to
# its parent/top (the native-app channel) — the latter carries the final token.
CAPTURE_SCRIPT = r"""
window.__hv = [];
window.addEventListener('message', function (e) {
  try { window.__hv.push({dir:'in', data:e.data}); } catch (x) {}
});
(function () {
  function wrap(target, label) {
    try {
      var orig = target.postMessage.bind(target);
      target.postMessage = function (msg, origin, transfer) {
        try { window.__hv.push({dir: label, data: msg}); } catch (x) {}
        return orig(msg, origin, transfer);
      };
    } catch (x) {}
  }
  wrap(window.parent, 'out-parent');
  if (window.top && window.top !== window.parent) wrap(window.top, 'out-top');
})();
"""

# sendToken('part1'+'part2') on the ForceWebMessaging page.
SENDTOKEN_RE = re.compile(r"sendToken\('([^']*)'\+'([^']*)'")


def looks_token(v):
    return isinstance(v, str) and len(v) > 20


def find_captcha_token(messages):
    for m in messages:
        d = m.get("data")
        if isinstance(d, dict) and d.get("protoncaptcha") and looks_token(d.get("token")):
            return d["token"]
    return None


def find_outgoing_token(messages):
    """Any string-y token in a message the page SENT to its parent/top."""
    for m in messages:
        if m.get("dir", "").startswith("out"):
            d = m.get("data")
            if looks_token(d):
                return d
            if isinstance(d, dict):
                for v in d.values():
                    if looks_token(v):
                        return v
    return None


def main():
    if len(sys.argv) < 2:
        print("usage: python3 hv_solver.py <HV_TOKEN>", file=sys.stderr)
        sys.exit(2)

    hv_token = sys.argv[1]
    url = CAPTCHA_URL.format(token=urllib.parse.quote(hv_token, safe=""))

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        page = browser.new_context().new_page()
        page.add_init_script(CAPTURE_SCRIPT)

        def on_response(resp):
            u = resp.url
            if any(k in u for k in ("/captcha/v1/api/", "/core/v4/captcha")):
                body = ""
                try:
                    if "finalize" in u or "validate" in u:
                        body = resp.text()[:400]
                except Exception:
                    pass
                print(f"[net] {resp.status} {u} {body}", file=sys.stderr)

        page.on("response", on_response)

        print(f"[*] opening: {url}", file=sys.stderr)
        page.goto(url, wait_until="domcontentloaded")

        # Pull the page's sendToken parts so we can build the compound token.
        tkn = ""
        try:
            html = page.content()
            mm = SENDTOKEN_RE.search(html)
            if mm:
                tkn = mm.group(1) + mm.group(2)
                print(f"[*] page sendToken parts captured (len {len(tkn)})", file=sys.stderr)
        except Exception:
            pass

        print("[*] Solve the slider. Capturing for 20s after solve...", file=sys.stderr)

        seen = 0
        captcha_tok = None
        deadline = time.time() + 300
        settle_until = None
        while time.time() < deadline:
            try:
                msgs = page.evaluate("window.__hv || []")
            except Exception:
                msgs = []
            for m in msgs[seen:]:
                print(f"[msg] {json.dumps(m)[:600]}", file=sys.stderr)
            seen = len(msgs)

            if captcha_tok is None:
                captcha_tok = find_captcha_token(msgs)
                if captcha_tok is not None:
                    # keep listening 20s more to catch the outgoing parent message
                    settle_until = time.time() + 20
            if settle_until and time.time() > settle_until:
                msgs_final = page.evaluate("window.__hv || []")
                outgoing = find_outgoing_token(msgs_final)
                print("\n===== CANDIDATES (try these in order in hydroxide) =====")
                if outgoing:
                    print(f"OUTGOING: {outgoing}")
                if tkn and captcha_tok:
                    print(f"COMPOUND: {hv_token}:{tkn}{captcha_tok}")
                print(f"CAPTCHA:  {captcha_tok}")
                break
            time.sleep(0.5)

        if captcha_tok is None:
            print("[!] no captcha token captured; share the [msg]/[net] lines above.",
                  file=sys.stderr)
            sys.exit(1)
        browser.close()


if __name__ == "__main__":
    main()
