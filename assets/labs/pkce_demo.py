#!/usr/bin/env python3
"""
PKCE authorization-code flow demo (OAuth 2.0, S256).

Runs the full flow against a local Keycloak:
  1. generate code_verifier + code_challenge (S256)
  2. open the browser to /authorize with ONLY the challenge
  3. catch the redirect, read the authorization code
  4. exchange code + verifier at /token
  5. print the tokens

Use --tamper to send a WRONG verifier at step 4 and watch the server
reject the stolen code with invalid_grant.

Only run this against a server you own (the Keycloak in the blog post).
Stdlib only: no pip installs.
"""

import argparse
import base64
import hashlib
import http.server
import json
import secrets
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

# ---- config: matches the Keycloak setup in the blog post ----
ISSUER = "http://localhost:8080/realms/lab"
CLIENT_ID = "pkce-demo"
REDIRECT_URI = "http://localhost:8765/callback"
SCOPE = "openid"
AUTH_ENDPOINT = f"{ISSUER}/protocol/openid-connect/auth"
TOKEN_ENDPOINT = f"{ISSUER}/protocol/openid-connect/token"

_received = {}


def b64url(raw: bytes) -> str:
    """base64url without padding, as the PKCE spec requires."""
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def make_pkce_pair():
    # code_verifier: 43-128 chars of unreserved characters
    verifier = b64url(secrets.token_bytes(32))
    # code_challenge = base64url(SHA256(verifier)), method S256
    challenge = b64url(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge


class CallbackHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/callback":
            self.send_response(404)
            self.end_headers()
            return
        params = urllib.parse.parse_qs(parsed.query)
        _received["code"] = params.get("code", [None])[0]
        _received["state"] = params.get("state", [None])[0]
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"Code received. You can close this tab and return to the terminal.")

    def log_message(self, *_):
        pass  # keep the terminal clean


def get_code(challenge: str, state: str) -> str:
    server = http.server.HTTPServer(("127.0.0.1", 8765), CallbackHandler)
    params = {
        "response_type": "code",
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "scope": SCOPE,
        "state": state,
        # the two PKCE params the browser sends at the START of login:
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    url = AUTH_ENDPOINT + "?" + urllib.parse.urlencode(params)
    print("\n[1] Opening the browser to /authorize")
    print("    Notice: only code_challenge is sent here, never the verifier.\n")
    print("   ", url, "\n")
    threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
    while "code" not in _received:
        server.handle_request()
    return _received["code"]


def exchange(code: str, verifier: str) -> dict:
    data = urllib.parse.urlencode({
        "grant_type": "authorization_code",
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "code": code,
        # the real secret, sent ONLY now, over the back channel:
        "code_verifier": verifier,
    }).encode()
    req = urllib.request.Request(TOKEN_ENDPOINT, data=data,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        return {"_http_status": e.code, **json.load(e)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tamper", action="store_true",
                    help="send a WRONG code_verifier, as a code thief would")
    args = ap.parse_args()

    verifier, challenge = make_pkce_pair()
    state = secrets.token_urlsafe(16)
    print(f"code_verifier (secret, stays local): {verifier}")
    print(f"code_challenge (sent first, = S256 hash): {challenge}")

    code = get_code(challenge, state)
    print(f"[2] Got authorization code: {code[:12]}...")

    sent = secrets.token_urlsafe(32) if args.tamper else verifier
    if args.tamper:
        print("\n[!] --tamper: sending a verifier that does NOT match the challenge")
        print("    (this is what an attacker with a stolen code would have)\n")

    print("[3] Exchanging code + verifier at /token ...")
    result = exchange(code, sent)

    if "access_token" in result:
        print("\n[OK] Token exchange succeeded. Keys returned:",
              ", ".join(result.keys()))
        print("     id_token present:", "id_token" in result)
    else:
        print("\n[REJECTED] Server refused the exchange:")
        print("   ", json.dumps(result, indent=2))
        print("\n    invalid_grant => a stolen code is useless without the verifier.")


if __name__ == "__main__":
    main()
