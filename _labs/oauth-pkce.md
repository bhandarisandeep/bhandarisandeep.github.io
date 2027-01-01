---
title: "OAuth PKCE: watch a stolen code die"
image: /assets/img/pkce-lab-keycloak-start.png
tags: [oauth, pkce, keycloak, burp]
difficulty: Beginner
summary: "Spin up a real OAuth server (Keycloak) in one command and watch PKCE turn a stolen authorization code into junk. Includes the demo script, the request-by-request flow, and a tamper test that triggers invalid_grant."
---

Reading about PKCE is one thing; watching a stolen authorization code bounce off
the token endpoint is what makes it stick. This is a self-contained lab against a
real OAuth server (Keycloak) — no cloud account needed. For the *why* behind it,
see the concept post:
[OAuth, OIDC, Federation & SAML](/posts/2026/12/07/oauth-oidc-federation-saml-security-guide/).

### 1. Run Keycloak in Docker (one command, fully set up)

Grab the realm file [`lab-realm.json`](/assets/labs/lab-realm.json) into the
current directory, then:

```bash
docker run -p 8080:8080 \
  -e KC_BOOTSTRAP_ADMIN_USERNAME=admin \
  -e KC_BOOTSTRAP_ADMIN_PASSWORD=admin \
  -v "$(pwd)/lab-realm.json:/opt/keycloak/data/import/lab-realm.json" \
  quay.io/keycloak/keycloak:26.0 start-dev --import-realm
```

`--import-realm` builds everything on startup: the `lab` realm, the public client
`pkce-demo` (PKCE **S256**, redirect `http://localhost:8765/callback`), and a user
`tester` / `password`. No clicking. Admin console is at `http://localhost:8080`
(`admin` / `admin`) if you want to look around — switch the realm dropdown (top
left) from `master` to `lab` to see the imported client and user.

![Keycloak starting up with the lab realm imported via --import-realm](/assets/img/pkce-lab-keycloak-start.png)

Look for `Realm 'lab' imported` and `Import finished successfully` in the log.
Leave this terminal running — the server lives here.

### 2. (Optional) build it by hand instead

If you'd rather set it up manually to see each setting:

- **Realm:** top-left dropdown → *Create realm* → name it `lab`.
- **Client:** *Clients* → *Create client* → Client ID `pkce-demo`, type *OpenID
  Connect*.
  - *Capability config*: **Client authentication OFF** (public client — like a
    SPA or mobile app, the exact case PKCE is built for), *Standard flow* ON.
  - *Valid redirect URIs*: `http://localhost:8765/callback`
  - Save, then under *Advanced → Proof Key for Code Exchange Code Challenge
    Method*, set **S256**.
- **User:** *Users* → *Create user* (`tester`), then *Credentials* → set a
  password, turn *Temporary* OFF.

### 3. Run the flow

Grab the script: [`pkce_demo.py`](/assets/labs/pkce_demo.py) (stdlib only).

```bash
python3 pkce_demo.py
```

It prints the `code_verifier` and `code_challenge`, opens the browser to
`/authorize`, you log in as `tester` / `password`, it catches the redirect and
exchanges the code for tokens. Watch the console: the **challenge** goes out at
`/authorize`, the **verifier** only at `/token`.

> _Screenshot placeholder: add after running — console output showing the
> `code_verifier` and `code_challenge` values._

### 4. Request-by-request walkthrough

Three parties, all local: **Keycloak** is the authorization server, the **script**
is the public client (the app), and the **browser** is you (the user). Every
request, in order, and what it carries:

**Request 1 — `GET /authorize`** (browser → Keycloak). The client starts login:

```
response_type=code
client_id=pkce-demo
redirect_uri=http://localhost:8765/callback
scope=openid
state=<random>                     # CSRF defence (separate from PKCE)
code_challenge=<BASE64URL(SHA256(verifier))>
code_challenge_method=S256         # only the HASH leaves the client here
```

Keycloak stores the challenge against this login and shows its login page.

**Request 2 — the redirect back** (Keycloak → browser → your local catcher):

```
GET http://localhost:8765/callback?code=<authorization_code>&state=<same random>
```

This is the moment a code can leak (referer, history, an open redirect, a
malicious app on the same URI). Note: **no verifier is anywhere in this hop.**

**Request 3 — `POST /token`** (script → Keycloak, back channel, no browser):

```
grant_type=authorization_code
client_id=pkce-demo
redirect_uri=http://localhost:8765/callback
code=<authorization_code>
code_verifier=<the original random secret>   # the real secret, first time it travels
```

Keycloak computes `SHA256(code_verifier)`, compares it to the `code_challenge` it
stored in Request 1, and only if they match returns the tokens. So the secret
(`code_verifier`) and the thing that leaks (`code`) are never in the same request.
That is the whole mechanism.

### 5. Watch it on the wire (Burp)

Point the script's traffic through Burp (or read Keycloak's access log) and line
up the two requests:

| Request | Carries | Why |
|---|---|---|
| `GET /authorize` | `code_challenge` + `code_challenge_method=S256` | the hash, sent at the start |
| `POST /token` | `code` + `code_verifier` | the real secret, sent only now, back-channel |

The verifier never travels during the browser redirect — so anything that can
steal the code still never sees the verifier.

> _Screenshot placeholder: add after running — Burp showing (a) the `GET
> /authorize` request with `code_challenge` + `code_challenge_method=S256`, and
> (b) the `POST /token` request with `code_verifier`._

### 6. Prove it: play the code thief

```bash
python3 pkce_demo.py --tamper
```

This completes the browser step normally (so you "have" a valid code), then sends
a **wrong** verifier at `/token` — exactly what an attacker holding a stolen code
has. Keycloak replies:

```json
{ "error": "invalid_grant", "error_description": "..." }
```

That `invalid_grant` is the whole point: the code is worthless without the
verifier that only the real client holds. Swap `S256` for `plain` and see why
S256 matters — with `plain` the challenge *is* the verifier, so anyone who sees
the first request can replay it.

> _Screenshot placeholder: add after running — the `--tamper` console output and
> the `POST /token` response showing `invalid_grant`._

### What to try next

- Drop `code_challenge` entirely and confirm Keycloak refuses (PKCE required).
- Send a `code_challenge_method` of `plain` vs `S256` and compare.
- Tamper with `state` and watch the client (not the server) reject the mismatch —
  that is the *other* defence, against login CSRF, not code theft.
