---
layout: post
title: "OAuth 2.0, OIDC, Federation and SAML: How They Differ and Where They Break"
date: 2026-12-07 10:00:00 +0530
tags: [oauth, oidc, saml, federation, identity, appsec, security]
image: /assets/img/card-oauth-oidc-saml.svg
excerpt: "One reference for the identity stack: what OAuth 2.0, OpenID Connect, federation and SAML each do, how the flows actually work, and the security bugs that show up in each, with code for the checks that prevent them."
---

Identity protocols come up in almost every security review and every AppSec
interview, and they are easy to blur together. This is my working reference:
what each piece is for, how the flows actually move data, and where each one
breaks in practice, with code for the checks that matter.

![Federation is the concept; SAML and OIDC implement it; OIDC is built on OAuth 2.0](/assets/img/identity-landscape.svg)

## The One-Minute Version

| | Answers the question | Main artifact | Typical use |
|---|---|---|---|
| **OAuth 2.0** | *What may this app access?* (authorization) | Access token | App calling an API on the user's behalf |
| **OIDC** | *Who is this user?* (authentication) | ID token (a signed JWT) | "Sign in with Google", modern web/mobile login |
| **SAML 2.0** | *Who is this user?* (authentication + attributes) | Signed XML assertion | Enterprise SSO |
| **Federation** | *Which identity provider do we trust?* | A trust relationship | One IdP for many apps |

The line to remember: **OAuth is not a login protocol.** It tells an app what
it may access, not who the user is. Login needs OIDC (or SAML).

## OAuth 2.0

### Why it exists

Before OAuth, an app that wanted your photos asked for your Google password.
That gave it your entire account, you could not revoke just that app, and a
breach of the app leaked your password. OAuth replaces the password with a
**limited, time-bound token** scoped to exactly what you approved.

### The four roles

| Role | Example |
|---|---|
| **Resource Owner** | You, the user |
| **Client** | A photo-printing app |
| **Authorization Server** | Google's login/consent service; issues tokens |
| **Resource Server** | The Google Photos API that holds the data |

### Authorization Code flow with PKCE

This is the flow every new integration should use.

![OAuth 2.0 authorization code flow with PKCE](/assets/img/oauth-code-flow.svg)

1. The app generates a random `state`, a random `code_verifier`, and
   `code_challenge = SHA256(code_verifier)`. It keeps `state` and the
   verifier in the user's session and redirects the browser to the
   authorization server with `client_id`, `redirect_uri`, `scope`, `state` and
   the **hash only**.
2. The user logs in and consents.
3. The authorization server redirects the browser back to `redirect_uri` with
   a short-lived, single-use `code` and the same `state`. The app checks that
   `state` matches its session.
4. The app's backend exchanges `code` + `code_verifier` (+ `client_secret` for
   confidential clients) for an access token. This is **server to server**;
   it never touches the browser URL.
5. The app calls the API with `Authorization: Bearer <access_token>`.

**Why a code and then a token?** The code travels through the browser URL,
where it can leak into history, logs and the `Referer` header. So it is
short-lived, single-use and useless on its own. The real token is issued on
the back channel.

### The three parameters that carry the security

**`state`: binds the callback to the session that started it.**

```python
# Start of the flow
state = secrets.token_urlsafe(32)
session["oauth_state"] = state

# Callback
if not hmac.compare_digest(request.args["state"], session.pop("oauth_state", "")):
    abort(400, "state mismatch")  # possible login CSRF
```

**PKCE: proves the party redeeming the code is the one that started the flow.**

```python
import base64, hashlib, secrets

code_verifier = secrets.token_urlsafe(64)            # 43–128 chars, kept secret
code_challenge = base64.urlsafe_b64encode(
    hashlib.sha256(code_verifier.encode()).digest()
).rstrip(b"=").decode()

# /authorize gets:  code_challenge=<challenge>&code_challenge_method=S256
# /token gets:      code=<code>&code_verifier=<verifier>
```

The server hashes the verifier it receives and compares it with the challenge
it stored. A hash cannot be reversed, so seeing the challenge or stealing the
code does not help an attacker. Always use `S256`; the `plain` method sends
the verifier as the challenge and defeats the point.

PKCE matters most for **public clients**: mobile apps and single-page apps
with no backend. They cannot keep a `client_secret` (an APK can be
decompiled), so the verifier is the only proof that the code belongs to them.
OAuth 2.1 recommends PKCE for every client.

**`redirect_uri`: exact string match against the registered value.**

```python
REGISTERED = {"https://printapp.com/callback"}

def valid_redirect(uri: str) -> bool:
    return uri in REGISTERED          # exact match only

# Broken variants seen in the wild:
#   uri.startswith("https://printapp.com")   -> https://printapp.com.evil.com
#   "printapp.com" in uri                    -> https://evil.com/?printapp.com
```

### state vs PKCE: opposite directions

![Missing state pushes the attacker's code in; missing PKCE pulls the victim's code out](/assets/img/oauth-state-vs-pkce.svg)

- **No `state` → login CSRF.** The attacker starts a login with *their own*
  account, stops before the callback, and gets the victim to open that callback
  URL. The victim is silently logged into the attacker's account, and anything
  they upload (photos, cards, addresses) lands where the attacker can read it.
  On a **"Link your Google account"** feature, where the victim is already
  logged in, the attacker's Google identity gets linked to the *victim's*
  account, and the attacker can then sign in as the victim. That is a full
  account takeover.
- **No PKCE → code theft.** On mobile, a malicious app registers the same
  custom URL scheme (`printapp://callback`), receives the code, and redeems it.
  With PKCE it has the code but not the verifier, so the token request fails.

A common follow-up question: *can't the attacker just intercept the token
request on the phone?* That request goes over HTTPS straight to the
authorization server; reading it means breaking TLS on the victim's device.
PKCE targets a different, easier path, the OS-level redirect that delivers the
code to the app. If the device itself is compromised (root, malware), no OAuth
mechanism can help.

### Tokens

| Token | Purpose | Lifetime |
|---|---|---|
| **Access token** | Sent to APIs. A *bearer* token: whoever holds it can use it | Short (minutes to an hour) |
| **Refresh token** | Gets new access tokens without re-login | Long, so more sensitive |

Protect refresh tokens with **rotation**: every use returns a new refresh
token and invalidates the old one. If an old one is ever presented again,
assume theft and revoke the whole token family.

### Deprecated flows

- **Implicit flow**: the access token came back in the URL fragment, so it
  leaked through history, logs and `Referer`, and it could be used directly with
  no secret or verifier. Replaced by Authorization Code + PKCE.
- **Resource Owner Password grant**: the app collects the user's password,
  which is the exact problem OAuth was created to remove.

### OAuth security issues checklist

| Issue | Impact | Fix |
|---|---|---|
| Loose `redirect_uri` matching, or an open redirect on the client | Code/token sent to the attacker | Exact match; no open redirects |
| Missing or unchecked `state` | Login CSRF; account takeover on account linking | Random per-flow `state`, verified on callback |
| Missing PKCE | Stolen code redeemed | PKCE `S256` for all clients |
| Tokens in URLs | Leakage via history, logs, `Referer` | Code flow; tokens only on the back channel |
| Over-broad scopes / scopes not enforced by the API | Excess access | Least-privilege scopes; API checks scope per call |
| Refresh token theft | Long-lived access | Rotation, reuse detection, revocation |
| `client_secret` shipped in a SPA or mobile app | Secret is public | Treat as a public client; rely on PKCE |
| Token accepted without checking who it was issued for | Token from another app works | Validate audience (`aud`) |

## OpenID Connect (OIDC)

OIDC is a **protocol built on top of OAuth 2.0**. Same flow; add
`openid` to `scope` and the token response also includes an **ID token**, plus
a `/userinfo` endpoint that returns profile data for an access token.

You now hold **two different tokens** with different jobs:

- **ID token**: for the *app*, to learn who the user is. Always a JWT.
- **Access token**: for the *API*. May be a JWT or an opaque string; the
  authorization server decides.

They are not interchangeable. Never send the ID token to APIs, and never treat
an access token as proof of login.

### Inside an ID token

A JWT is `header.payload.signature`. The decoded payload:

```json
{
  "iss": "https://accounts.google.com",
  "sub": "110169484474386276334",
  "aud": "printapp-client-id.apps.googleusercontent.com",
  "exp": 1765112400,
  "iat": 1765108800,
  "nonce": "n-0S6_WzA2Mj",
  "email": "user@gmail.com",
  "email_verified": true,
  "name": "Example User"
}
```

- **Required:** `iss` (who issued it), `sub` (stable unique user ID), `aud`
  (which app it was issued to), `exp`, `iat`, and `nonce` if the app sent one.
- **Optional:** `email`, `email_verified`, `name`, `picture`, returned when the
  app asks for the `email` / `profile` scopes.

A user's identity is the pair **(`iss`, `sub`)**, not the email address.

**`aud` vs `scope`:** `aud` says *which application* the token is for;
`scope` says *what it may do*. Think of a train ticket: `aud` is the passenger
name, `scope` is the coach and route.

### Validating an ID token

```python
import jwt                                    # PyJWT
from jwt import PyJWKClient

jwks = PyJWKClient("https://www.googleapis.com/oauth2/v3/certs")
key = jwks.get_signing_key_from_jwt(id_token).key

claims = jwt.decode(
    id_token,
    key,
    algorithms=["RS256"],                     # pin it; never accept "none"
    audience=CLIENT_ID,                       # aud must be THIS app
    issuer="https://accounts.google.com",     # iss must be the expected IdP
    options={"require": ["exp", "iat", "sub", "aud", "iss"]},
)
if claims.get("nonce") != session.pop("oidc_nonce", None):
    raise ValueError("nonce mismatch")       # replay protection
user_key = (claims["iss"], claims["sub"])     # identify by iss+sub, not email
```

### OIDC security issues

1. **No `aud` check.** An attacker runs their own app with "Sign in with
   Google". A user logs into it, and the attacker now holds a perfectly valid,
   Google-signed ID token for that user, with `aud` = the attacker's app. If
   your app doesn't check `aud`, the attacker replays it and logs in as that user.
2. **No signature check / algorithm confusion.** Edit `sub` or `email` and log
   in as anyone. All JWT attacks apply: `alg: none`, RS256→HS256 confusion,
   `kid` / `jku` injection.
3. **No `iss` check.** In multi-provider apps, an attacker stands up their own
   OIDC provider and mints any identity.
4. **No `nonce`.** An old or stolen ID token can be replayed into a new login.
5. **Identifying users by email.** Emails change, and some providers return
   unverified emails. An attacker registers the victim's email at a lax
   provider and lands in the victim's account. Check `email_verified` and key
   on `iss` + `sub`.
6. **Access token used as login proof.** Any app holding a user's access token
   can log in as them (token substitution).

Every OAuth issue above applies too, because OIDC runs on the same flow.

## Federation

Federation is a **concept, not a protocol**: many applications (service
providers, SPs) trust one identity provider (IdP), such as Okta, Microsoft
Entra ID or Google. The apps never see passwords; they accept what the IdP
signs. SAML and OIDC are two ways to implement it, the way UPI and bank
transfer are two ways to send money.

### How company SSO actually works

1. You log in to the IdP once. The IdP sets a session cookie **in your
   browser, for the IdP's domain** (for example `corp.okta.com`).
2. You open Confluence. Confluence redirects you to the IdP.
3. The browser automatically sends the IdP's cookie to the IdP. The app never
   sees that cookie.
4. The IdP sees an active session, skips the password, and issues a **new
   assertion or token just for Confluence**, with Confluence as the audience.
5. Zoom gets its own, separate token. A leaked Confluence token does not work
   in Zoom; that is the audience check doing its job.

The IdP does the work; federation is the trust relationship.

CLI tools usually log in with the **device code flow** and cache a token on
disk (for example `~/.aws/sso/cache`). Putting such tokens in shell profiles or
environment variables is a finding in itself: any process can read them, and
they end up in backups and dotfile repos.

### Workload identity federation

Machines federate too. A GitHub Actions job gets an OIDC token from GitHub and
exchanges it with AWS (`AssumeRoleWithWebIdentity`) for short-lived
credentials, so the pipeline holds no static keys.

The classic bug is a trust policy that checks the issuer but not the subject.
Then **any repository on GitHub** can assume your role:

```json
{
  "Effect": "Allow",
  "Principal": {
    "Federated": "arn:aws:iam::123456789012:oidc-provider/token.actions.githubusercontent.com"
  },
  "Action": "sts:AssumeRoleWithWebIdentity",
  "Condition": {
    "StringEquals": {
      "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
      "token.actions.githubusercontent.com:sub": "repo:my-org/my-repo:ref:refs/heads/main"
    }
  }
}
```

Pin `sub` to the exact repository and branch (or environment). Avoid
wildcards like `repo:*` or `repo:my-org/*` on roles with real permissions.

## SAML 2.0

SAML is the older, XML-based way to do federated SSO, and it is still everywhere
in enterprises.

![SAML SP-initiated single sign-on flow](/assets/img/saml-sp-flow.svg)

0. **One-time setup:** the SP and IdP exchange metadata. The SP gets the IdP's
   **public signing certificate**; the IdP gets the SP's entity ID and **ACS
   URL** (Assertion Consumer Service, where assertions are posted).
1. The user opens the app; there is no session.
2. The app creates an `AuthnRequest` (ID `req_123`) and redirects the browser
   to the IdP.
3. The IdP reuses its session cookie, or asks for password + MFA.
4. The IdP builds an **assertion** (who the user is, which app it's for, when
   it expires, which request it answers) and **signs it with its private key**.
5. The browser POSTs the assertion to the app's ACS URL via an auto-submitting
   HTML form.
6. The app verifies the signature with the IdP's certificate, plus audience,
   time window, `InResponseTo`, and that the assertion ID was never used before.
7. The app creates its own session cookie.

A trimmed assertion:

```xml
<samlp:Response ID="resp_789" InResponseTo="req_123">
  <saml:Assertion ID="assert_456">
    <ds:Signature>…IdP signature…</ds:Signature>
    <saml:Subject><saml:NameID>user@corp.com</saml:NameID></saml:Subject>
    <saml:Conditions NotOnOrAfter="2026-12-07T10:05:00Z">
      <saml:AudienceRestriction>
        <saml:Audience>https://confluence.corp.com</saml:Audience>
      </saml:AudienceRestriction>
    </saml:Conditions>
    <saml:AttributeStatement>role=engineer, group=security</saml:AttributeStatement>
  </saml:Assertion>
</samlp:Response>
```

**The key fact:** the assertion travels *through the browser*, so the user (or
an attacker) can read and modify it. All of SAML's security rests on correct
signature validation.

### Authentication vs authorization in SAML

SAML authenticates. Authorization is the app's decision, usually made by
mapping assertion attributes (groups synced from LDAP / Active Directory) to
its own RBAC roles, e.g. `group=security` → `admin`. Unlike OIDC, SAML gives no
access token for calling *other* APIs on the user's behalf; that is OAuth's job.

If the app trusts assertion groups completely, any signature-validation flaw
becomes "add `group=admin` to my assertion". Validate signatures properly, and
add a server-side check for high-privilege roles.

### IdP-initiated SSO

When the user clicks the app tile in the IdP portal, there is no
`AuthnRequest`, so there is no `InResponseTo` to check. The SP cannot tell
whether it asked for this login, which opens the door to replay and login CSRF.
Disable it unless needed, and keep assertion lifetimes short.

### SAML security issues

1. **Signature not checked**, or a response accepted with the signature removed.
2. **XML Signature Wrapping (XSW).** The attacker keeps the genuinely signed
   element and injects a forged assertion elsewhere in the document. The
   signature check validates the original; the login code reads the forged one.
3. **Audience / time not validated**: assertions for another SP, or expired ones, accepted.
4. **Replay**: the same assertion posted twice. Track assertion IDs until expiry.
5. **XXE**: SAML is XML; a parser with external entities enabled can read
   server files.
6. **Comment injection**: `admin@corp.com<!---->.evil.com`. Some libraries
   read only the text before the comment when extracting `NameID`.

```python
# Defensive checklist for an SP, in order
assert signature_valid(response, idp_cert)          # on the element you will READ
assert audience == OUR_ENTITY_ID
assert not_before <= now < not_on_or_after          # small clock skew only
assert in_response_to == session.pop("saml_req_id") # skip for IdP-initiated only if required
assert not seen_before(assertion_id); remember(assertion_id, until=not_on_or_after)
# parser: external entities and DTDs disabled
```

Use a maintained SAML library rather than hand-rolled XML handling, and keep
it patched; most real-world SAML bypasses were library bugs.

## SAML vs OIDC at a Glance

| | SAML | OIDC |
|---|---|---|
| Format | XML assertion | JWT ID token |
| Delivery | Browser HTTP POST | Code redirect + back-channel token exchange |
| "Which app is it for" | `Audience` | `aud` |
| Expiry | `NotOnOrAfter` | `exp` |
| Request binding / replay | `InResponseTo` + assertion ID | `nonce` |
| API access token | No | Yes (OAuth access token) |
| Typical home | Enterprise SSO | Consumer login, mobile, modern web |

## Hands-on: see PKCE stop code theft yourself

Reading about PKCE is one thing; watching a stolen authorization code bounce off
the token endpoint is what makes it stick. Here is a self-contained lab against a
real OAuth server (Keycloak), no cloud account needed.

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
(`admin` / `admin`) if you want to look around.

![Keycloak starting up with the lab realm imported via --import-realm](/assets/img/pkce-lab-keycloak-start.png)

The `UPDATE SUMMARY` at the end of the boot log means the realm import ran and the
schema is initialised. Leave this terminal running — the server lives here.

### 2. (Optional) build it by hand instead

If you'd rather set it up manually to see each setting:

- **Realm:** top-left dropdown → *Create realm* → name it `lab`.
- **Client:** *Clients* → *Create client* → Client ID `pkce-demo`, type *OpenID
  Connect*.
  - *Capability config*: **Client authentication OFF** (public client — like a
    SPA or mobile app, the exact case PKCE is built for), *Standard flow* ON.
  - *Valid redirect URIs*: `http://localhost:8765/callback`
  - Save, then under *Advanced → Proof Key for Code Exchange Code Challenge
    Method*, set **S256**. (Recent Keycloak requires PKCE for public clients by
    default; setting S256 makes it explicit.)
- **User:** *Users* → *Create user* (`tester`), then *Credentials* → set a
  password, turn *Temporary* OFF.

### 3. Run the flow

Grab the script: [`pkce_demo.py`](/assets/labs/pkce_demo.py) (stdlib only).

```bash
python3 pkce_demo.py
```

It prints the `code_verifier` and `code_challenge`, opens the browser to
`/authorize`, catches the redirect, and exchanges the code for tokens. Watch the
console: the **challenge** goes out at `/authorize`, the **verifier** only at
`/token`.

### Request-by-request walkthrough

Three parties, all local: **Keycloak** is the authorization server, the **script**
is the public client (the app), and the **browser** is you (the user). Here is
every request, in order, and what it carries.

**Request 1 — `GET /authorize`** (browser → Keycloak). The client starts login.
Query string carries:

```
response_type=code
client_id=pkce-demo
redirect_uri=http://localhost:8765/callback
scope=openid
state=<random>                     # CSRF defence (separate from PKCE)
code_challenge=<BASE64URL(SHA256(verifier))>
code_challenge_method=S256         # only the HASH leaves the client here
```

Keycloak stores the challenge against this login and shows its login page. You log
in as `tester`.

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
stored in Request 1, and only if they match returns:

```
{ "access_token": "...", "id_token": "...", "refresh_token": "...", ... }
```

So the secret (`code_verifier`) and the thing that leaks (`code`) are never in the
same request. That is the whole mechanism.

> _Screenshot placeholder: add after running — console output showing the
> `code_verifier` and `code_challenge` values._

### 4. Watch it on the wire (Burp)

Point the script's traffic through Burp (or just read Keycloak's access log) and
line up the two requests:

| Request | Carries | Why |
|---|---|---|
| `GET /authorize` | `code_challenge` + `code_challenge_method=S256` | the hash, sent at the start |
| `POST /token` | `code` + `code_verifier` | the real secret, sent only now, back-channel |

The verifier never travels during the browser redirect — so anything that can
steal the code (referer leak, open redirect, a malicious app on the same URI)
still never sees the verifier.

> _Screenshot placeholder: add after running — Burp showing (a) the `GET
> /authorize` request with `code_challenge` + `code_challenge_method=S256`, and
> (b) the `POST /token` request with `code_verifier`._

### 5. Prove it: play the code thief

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
verifier that only the real client holds. Swap `S256` for `plain` in Keycloak to
see why S256 matters — with `plain` the challenge *is* the verifier, so anyone who
sees the first request can replay it.

> _Screenshot placeholder: add after running — the `--tamper` console output and
> the `POST /token` response showing `invalid_grant`._

### What to try next

- Drop `code_challenge` entirely and confirm Keycloak refuses (PKCE required).
- Send a `code_challenge_method` of `plain` vs `S256` and compare.
- Tamper with `state` and watch the client (not the server) reject the mismatch —
  that is the *other* defence, against login CSRF, not code theft.

## Interview Cheat Sheet

- **OAuth** = authorization (*what the app may access*). **OIDC** = OAuth +
  ID token = authentication (*who the user is*). **SAML** = XML-based
  authentication for SSO. **Federation** = the trust model behind SSO.
- **`state`** stops login CSRF (attacker pushes their code *in*).
  **PKCE** stops code theft (attacker pulls the victim's code *out*).
  **Exact `redirect_uri`** stops codes being sent elsewhere.
- **Validate every token**: signature, `iss`, `aud`, `exp`, `nonce`; identify
  users by `iss` + `sub`, never by email alone.
- **Never** use an access token as login proof, or an ID token to call APIs.
- **Workload federation**: pin the `sub` claim to a repo and branch.
- **SAML**: everything depends on signature validation of the element you
  actually read. Know XSW, replay and XXE.
