---
layout: post
title: "SSRF Deep Dive: Cloud Metadata, IMDSv2, Blocklist Bypasses and DNS Rebinding"
date: 2026-12-14 10:00:00 +0530
tags: [ssrf, aws, imds, dns-rebinding, cloud-security, appsec, security]
image: /assets/img/card-ssrf.svg
excerpt: "What SSRF is, what attackers go after, how IMDSv1 and IMDSv2 differ and where v2 stops helping, why blocklists always lose, how DNS rebinding works, and the layered fix, with the points interviewers expect you to raise."
---

SSRF (Server-Side Request Forgery) turns up in code reviews, bug bounty reports
and almost every cloud security interview. This is the full picture: targets,
the IMDS story, bypasses, DNS rebinding and a fix that actually holds.

![SSRF: the attacker supplies a URL and the server fetches internal targets](/assets/img/ssrf-targets.svg)

## What SSRF is

The attacker makes **the server** send a request to a destination they choose,
usually one the attacker can't reach directly. The server sits inside the
network, so it can reach what the attacker can't.

Typical entry points: "import from URL", link previews, webhooks, PDF/HTML
renderers, image fetchers, XML parsers (via XXE) and any integration that takes
a URL.

```python
# Vulnerable: user-controlled URL fetched server-side
@app.post("/import")
def import_image(url: str):
    return requests.get(url, timeout=5).content
```

### SSRF vs open redirect

The one question that separates them: **who makes the request?**

| | Open redirect | SSRF |
|---|---|---|
| Who goes to the URL | The victim's **browser** | The **server** |
| Typical impact | Phishing, OAuth code/token theft | Internal access, cloud credentials, port scanning |

They also chain: if the server only allows `trusted.com`, an open redirect on
`trusted.com` sends the server on to an internal address.

## What attackers go after

1. **Cloud metadata**: `169.254.169.254` on AWS, with equivalents on Azure and
   GCP. It hands out the instance's IAM role credentials.
2. **Internal services**: admin panels, Redis, Elasticsearch, internal APIs,
   anything that trusts "requests from inside".
3. **Port scanning**: response time and error differences reveal open ports,
   even when the response body isn't returned (blind SSRF).
4. **Local files** via `file://`, if the HTTP client supports it.
5. **Protocol smuggling** via `gopher://`, sending raw bytes to services like
   Redis or SMTP.

## IMDSv1 vs IMDSv2

**IMDS (Instance Metadata Service)** runs on every EC2 instance at
`169.254.169.254`. The instance uses it to learn its instance ID and region and,
most importantly, to get **temporary credentials for its IAM role**.

![IMDSv1 returns credentials to a single GET; IMDSv2 requires a PUT with a header first](/assets/img/imdsv1-vs-v2.svg)

### IMDSv1

One unauthenticated GET:

```http
GET /latest/meta-data/iam/security-credentials/<role-name> HTTP/1.1
Host: 169.254.169.254
```

A URL-only SSRF is enough to steal the credentials. This is the pattern behind
the 2019 Capital One breach.

### IMDSv2

A session token is required first:

```bash
TOKEN=$(curl -s -X PUT "http://169.254.169.254/latest/api/token" \
  -H "X-aws-ec2-metadata-token-ttl-seconds: 21600")

curl -s -H "X-aws-ec2-metadata-token: $TOKEN" \
  http://169.254.169.254/latest/meta-data/iam/security-credentials/
```

Why this stops most SSRF:

1. **Method and header control.** Most SSRF bugs let the attacker control only
   the URL. The server sends a GET; the attacker can't turn it into a PUT or add
   the TTL header, so they never get a token.
2. **Hop limit.** The token *response* has an IP TTL (hop limit) of 1 by default,
   so it doesn't travel beyond the instance, e.g. through a forwarding proxy or
   to a container on a separate network hop. That's why some Docker-on-EC2 setups
   raise it to 2.
3. **`X-Forwarded-For` rejection.** A token PUT carrying `X-Forwarded-For` is
   refused, so a misconfigured reverse proxy on the instance (which typically
   adds that header) can't be used to obtain tokens.

Don't mix up the two TTLs: the **token TTL** (how long the token is valid, up to
6 hours, set in the PUT header) and the **hop limit** (a network TTL on the
response packet).

**Where v2 stops helping:** if the SSRF lets the attacker control the method and
headers (some proxies, webhook builders, SSRF via certain libraries), IMDSv2
falls too. It's one layer, not the fix.

**Impact is bounded by the role.** The attacker gets that IAM role's
permissions, no more and no less. An over-privileged role turns SSRF into full
account compromise; a least-privilege role limits the damage.

**Enforce v2:** set `HttpTokens=required` on instances and launch templates, and
use an SCP or account-level default so no one launches v1-only instances.

```bash
aws ec2 modify-instance-metadata-options \
  --instance-id i-0123456789abcdef0 \
  --http-tokens required --http-put-response-hop-limit 1
```

## Why blocklists always lose

Suppose the app blocks the strings `127.0.0.1` and `169.254.169.254`. All of
these still reach the same places:

| Technique | Examples |
|---|---|
| Hostnames | `localhost`, `localhost.localdomain` |
| IPv6 | `[::1]`, `[::ffff:127.0.0.1]` (IPv4-mapped) |
| Other number formats | `2130706433` (decimal), `0x7f000001` (hex), `0177.0.0.1` (octal), `127.1` (short form) |
| Unspecified address | `0.0.0.0` (reaches localhost on Linux) |
| DNS names pointing inside | `localtest.me`, `127.0.0.1.nip.io`, any domain the attacker sets to an internal IP |
| Redirects | an external URL that returns `302 → http://169.254.169.254/…` |
| Other schemes | `gopher://`, `file://`, `dict://` |
| Parser confusion | `http://allowed.com@127.0.0.1/`, `http://127.0.0.1#@allowed.com/`; validator and HTTP client parse the host differently |
| DNS rebinding | see below |

Every encoding a blocklist forgets is a bypass. Interviewers expect you to name
several of these and then say "so I'd use an allowlist and validate the
resolved IP".

## DNS rebinding

![DNS rebinding: the validation lookup returns a public IP, the fetch lookup returns an internal IP](/assets/img/dns-rebinding.svg)

A careful app resolves the hostname and checks that the IP isn't private.
DNS rebinding beats that check by exploiting the gap between **checking** and
**using** (TOCTOU):

1. The attacker controls DNS for `rebind.evil.com` and sets **TTL = 0**, so
   nothing is cached.
2. **Check:** the app resolves the name and gets a **public IP**, so validation passes.
3. **Use:** the HTTP client resolves the name **again** to connect. This time
   the attacker's DNS answers `169.254.169.254` or `127.0.0.1`.
4. The request goes to the internal target.

This isn't the same as a domain that always points at `127.0.0.1`; a correct
resolve-and-check catches that. Rebinding works because the answer changes
between the two lookups.

**Fix:** resolve once, validate that IP, and connect to **that exact IP**
(setting the `Host` header / SNI separately). Re-validate on every redirect hop.

## The layered fix

```python
import ipaddress, socket
from urllib.parse import urlparse
import requests

ALLOWED_HOSTS = {"images.partner.com", "cdn.partner.com"}

def safe_fetch(url: str) -> bytes:
    u = urlparse(url)
    if u.scheme not in ("http", "https") or u.hostname not in ALLOWED_HOSTS:
        raise ValueError("destination not allowed")

    ip = ipaddress.ip_address(socket.getaddrinfo(u.hostname, None)[0][4][0])
    if not ip.is_global:                       # private, loopback, link-local, reserved
        raise ValueError("internal address")

    # Connect to the validated IP, keep the original Host; no redirects.
    target = url.replace(u.hostname, str(ip), 1)
    r = requests.get(target, headers={"Host": u.hostname},
                     allow_redirects=False, timeout=5)
    return r.content
```

(For HTTPS, pin the IP at the connection layer rather than rewriting the URL,
so certificate validation still uses the hostname. Many teams simply route all
outbound fetches through an egress proxy that does this check for them.)

In layers:

1. **Application:** allowlist destinations; allow only `http`/`https`; resolve,
   validate and connect to the same IP; disable redirects or re-check each hop;
   don't return raw responses or detailed errors (limits blind SSRF probing).
2. **Network:** run fetchers in an isolated subnet with egress only through a
   filtering proxy; block `169.254.169.254` from workloads that don't need it.
3. **Cloud:** IMDSv2 required, hop limit 1; least-privilege IAM roles; on
   Kubernetes use IRSA / Workload Identity rather than node roles.
4. **Detection:** alert on outbound requests to metadata or internal ranges from
   app tiers, and on credentials for an instance role used from outside the
   instance (GuardDuty flags this).

## Interview caveats worth saying out loud

- **Name it correctly.** A server-side fetch of a user URL is SSRF, not an open
  redirect. Say "who makes the request?"
- **Lead with impact:** "On AWS, the first target is IMDS for the role's
  credentials; impact is bounded by that role's permissions."
- **IMDSv2 is a layer, not a cure.** Mention when it fails (method and header control).
- **Blocklists lose.** List three or four bypasses, then pivot to the allowlist
  and resolve-validate-connect fix.
- **Explain rebinding as TOCTOU,** not as "a domain pointing to an internal IP".
- **Blind SSRF still matters:** timing-based port scans, and pivoting to
  services that act on a request (Redis via `gopher://`, internal webhooks).
- **SSRF is a confused deputy:** a trusted service misusing its network
  position and credentials on an attacker's behalf.
- **Code review tell:** user input that becomes a URL, host or IP and reaches an
  HTTP client (`requests.get`, `URL.openConnection`, `HttpClient`, `fetch` on
  the server, headless browsers rendering user HTML).
