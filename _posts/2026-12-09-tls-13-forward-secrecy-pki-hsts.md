---
layout: post
title: "TLS 1.3, Forward Secrecy, PKI and HSTS: What Actually Happens on the Wire"
date: 2026-12-09 11:00:00 +0530
tags: [tls, pki, hsts, cryptography, network-security, appsec, security]
image: /assets/img/card-tls13-pki-hsts.svg
excerpt: "The TLS 1.3 handshake message by message, why forward secrecy matters and where it comes from, how PKI and digital signatures fit together, mTLS, and how HSTS stops SSL stripping."
---

"Explain the TLS handshake" is one of the most common security interview
questions, and one of the easiest to fumble by mixing in the TCP handshake or
saying the client "sends its public key". This is the version I wish I had
written down earlier.

## What TLS gives you

| Property | Meaning | Mechanism |
|---|---|---|
| Confidentiality | Nobody on the path can read it | Symmetric encryption (AES-GCM, ChaCha20-Poly1305) |
| Integrity | Nobody can modify it undetected | AEAD ciphers |
| Authentication | You're talking to the real server | Certificates + digital signatures |

Asymmetric cryptography is used **only during the handshake**, to agree on
keys and authenticate the server. Bulk data uses symmetric keys because they
are far faster.

## SSL vs TLS

| Version | Status |
|---|---|
| SSL 2.0, 3.0 | Broken (POODLE) |
| TLS 1.0, 1.1 | Deprecated (BEAST, weak ciphers) |
| TLS 1.2 | Acceptable with strong (ECDHE + AEAD) cipher suites |
| TLS 1.3 | Preferred |

People still say "SSL certificate"; everything in use today is TLS.

## The TLS 1.3 handshake

The TCP three-way handshake (SYN, SYN-ACK, ACK) happens first and is
separate. TLS runs on top of it.

![TLS 1.3 full handshake in one round trip](/assets/img/tls13-handshake.svg)

1. **ClientHello**: supported versions and cipher suites, a `client_random`,
   **a `key_share`** (an ephemeral ECDHE public value), and **SNI**, the
   hostname the client wants.
2. **ServerHello**: the *one* version and cipher the server picked, a
   `server_random`, and its own `key_share`.
3. Both sides now compute the same shared secret with ECDHE. **Everything after
   this point is encrypted.**
4. **{Certificate}**: the server's certificate chain.
   **{CertificateVerify}**: a signature over the handshake transcript, made with
   the private key matching the certificate. **{Finished}**: a MAC over the
   whole handshake.
5. The client validates the chain against its trust store, the hostname,
   expiry and revocation, the CertificateVerify signature, and the Finished MAC,
   then sends its own **{Finished}**.

Because the client guesses a key exchange group and sends its `key_share` up
front, TLS 1.3 needs **one round trip (1-RTT)**; TLS 1.2 needed two.

Two common mistakes to avoid:

- The client does **not** send "its public key" or a certificate. It sends an
  ephemeral ECDHE value. A client certificate appears only in mutual TLS.
- No secret is ever sent. The shared secret is **computed** on both sides.

### Why CertificateVerify exists

A certificate is public; anyone can copy it and replay it. The certificate
proves *which public key belongs to bank.com*. CertificateVerify proves *the
party you are talking to holds the matching private key*. You need both.

### SNI and Encrypted Client Hello

SNI tells a server hosting many sites which certificate to present. It sits in
the ClientHello, before encryption starts, so **even in TLS 1.3 the hostname
is visible on the network**. ISPs, corporate firewalls and censors filter on it.
**ECH (Encrypted Client Hello)** encrypts it.

### TLS 1.2 for comparison

After ServerHello: `Certificate` (in plaintext), `ServerKeyExchange` (the
server's ECDHE value, signed with its certificate key; this is TLS 1.2's
proof of key possession), `ServerHelloDone`, then the client's
`ClientKeyExchange`, `ChangeCipherSpec` + `Finished` from both sides, and only
then application data.

### What TLS 1.3 changed

| | TLS 1.2 | TLS 1.3 |
|---|---|---|
| Round trips | 2 | 1 (0-RTT on resumption) |
| Static RSA key exchange | Allowed | Removed |
| Forward secrecy | Optional | Mandatory |
| Server certificate | Plaintext | Encrypted |
| RC4, CBC modes, SHA-1, export ciphers | Allowed | Removed |

**0-RTT caveat:** early data on resumption can be **replayed**. Only allow it
for idempotent requests such as GETs, never for payments or state changes.

## Forward secrecy

**Forward secrecy means that if the server's long-term private key leaks, previously recorded sessions still can't be decrypted.**

![Static RSA key exchange has no forward secrecy; ephemeral ECDHE does](/assets/img/forward-secrecy.svg)

With **static RSA key exchange**, the client encrypted the pre-master secret
with the server's RSA public key and sent it. Anyone who recorded that traffic
and later obtains the private key (breach, bug, insider, legal order) can
decrypt the pre-master secret and every past session: "harvest now, decrypt
later".

With **ephemeral ECDHE**, each connection uses fresh key pairs. Only public
values cross the wire, the shared secret is computed locally, and the ephemeral
private keys are deleted after the handshake. The long-term key only *signs*
(identity), so its compromise reveals nothing about past traffic. The **E** in
ECDHE is what provides forward secrecy.

TLS 1.3 makes it mandatory by removing static RSA and static DH key exchange.

One senior-level detail: **session resumption**. TLS 1.2 session tickets and
TLS 1.3 PSKs are protected by a server-side ticket key. If that key is
long-lived and leaks, resumed sessions lose their forward secrecy. Rotate
ticket keys frequently.

## PKI vs digital signatures

There are two different signatures in a handshake:

| Signature | Made by | Over | Proves |
|---|---|---|---|
| On the certificate | The **CA**, with its private key | The server's public key + name | This key belongs to bank.com |
| CertificateVerify | The **server**, with its private key | This handshake | I hold that key, right now |

A **digital signature** is a primitive: hash the data, sign it with a private
key, and anyone can verify it with the public key (RSA, ECDSA, Ed25519).

**PKI (Public Key Infrastructure)** is the system built on top of it that binds
public keys to identities: CAs, certificates, chains of trust, trust stores,
revocation (CRL, OCSP) and the policies around them.

```text
Root CA          ← pre-installed in the OS / browser trust store (self-signed)
  └─ signs Intermediate CA   ← sent by the server
       └─ signs bank.com     ← sent by the server
```

Common TLS findings in reviews:

- Old protocol versions or non-forward-secret cipher suites enabled.
- **Certificate validation disabled in code**: `verify=False`,
  `InsecureSkipVerify: true`, a Java `TrustManager` that accepts everything.
- Expired certificates, hostname mismatches, missing intermediates.

```python
# Never ship this
requests.get(url, verify=False)

# Correct: default verification, or a pinned internal CA bundle
requests.get(url, verify="/etc/ssl/internal-ca.pem")
```

## Mutual TLS (mTLS)

mTLS isn't new in TLS 1.3; client certificate authentication has existed since
SSL 3.0. In TLS 1.3 the server sends a `CertificateRequest`, and the client
answers with its own `Certificate` and `CertificateVerify`.

Differences from TLS 1.2:

- The **client certificate is encrypted**, so the client's identity is no
  longer visible on the network.
- **Post-handshake authentication** replaces renegotiation (but HTTP/2
  doesn't allow it, so per-path client certificates don't work there).

Where it's used: service meshes (Istio, Linkerd) for service-to-service
authentication, zero-trust device access, B2B and payment APIs.

Things to check:

- A valid certificate is **authentication, not authorization**. Allowlist
  subjects or SANs.
- If a load balancer terminates mTLS and forwards the client certificate in a
  header (`X-Client-Cert`), the backend must accept that header **only** from
  the load balancer.
- Plan revocation; short-lived certificates are the practical answer.
- Keep client private keys in a TPM, Secure Enclave or HSM.

## HSTS

### The problem: SSL stripping

A user types `bank.com`. The browser tries `http://` first, and the server
replies with a 301 to HTTPS, but that first request travels in plaintext. An
attacker on the same Wi-Fi intercepts it, talks HTTP to the user and HTTPS to
the bank, and the user never reaches HTTPS (the classic `sslstrip`).

![A server redirect leaves the first HTTP request open to SSL stripping; HSTS upgrades inside the browser](/assets/img/hsts-vs-redirect.svg)

### The fix

The server sends, **over HTTPS**:

```http
Strict-Transport-Security: max-age=31536000; includeSubDomains; preload
```

For `max-age` seconds the browser then:

1. Rewrites any `http://` URL for the domain to `https://` **internally**
   (DevTools shows a `307 Internal Redirect`); no plaintext request is sent.
2. Refuses to let the user click through certificate errors.

The header is ignored over HTTP; otherwise an attacker could inject it.

### The first-visit gap and preloading

HSTS only works after the browser has seen the header once. A brand-new browser
can still be stripped on its first visit. The fix is the **HSTS preload list**,
a list of domains hardcoded into Chrome, Firefox, Safari and Edge and submitted
through hstspreload.org. Requirements: a valid certificate, HTTP→HTTPS
redirect, and a header with `max-age` of at least one year plus
`includeSubDomains` and `preload`. Whole TLDs such as `.dev` and `.app` are
preloaded.

Removal takes months because browsers must ship an update, so make sure every
subdomain supports HTTPS before preloading.

Other limits: only browsers honour HSTS (not curl or most app HTTP clients), and
`max-age=0` removes the policy.

## Interview one-liners

- **TLS 1.3**: one round trip; ECDHE key shares in the hellos; certificate,
  CertificateVerify and Finished are encrypted.
- **CertificateVerify**: proves possession of the certificate's private key,
  because the certificate itself is public.
- **Forward secrecy**: a long-term key compromise doesn't expose past sessions,
  thanks to ephemeral (EC)DHE; mandatory in TLS 1.3.
- **PKI vs signatures**: signatures are the primitive; PKI binds keys to identities.
- **HSTS vs redirect**: a redirect leaves the first request in plaintext; HSTS
  upgrades inside the browser; preloading closes the first-visit gap.
