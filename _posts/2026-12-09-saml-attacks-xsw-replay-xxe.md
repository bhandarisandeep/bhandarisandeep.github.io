---
layout: post
title: "SAML Attacks: How Signature Validation Breaks, and How to Test It"
date: 2026-12-09 10:00:00 +0530
tags: [saml, sso, identity, xsw, xxe, appsec, security]
image: /assets/img/card-saml-attacks.svg
excerpt: "A practical tour of the SAML bugs that keep turning into account takeovers: signature stripping, certificate confusion, XML Signature Wrapping, comment injection, replay, audience confusion and XXE, with the fix for each."
---

This post follows on from [OAuth 2.0, OIDC, Federation and SAML](/posts/2026/12/07/oauth-oidc-federation-saml-security-guide/),
which covers how the SAML flow works. Here the focus is on how it breaks.

One fact explains almost every SAML bug: **the assertion travels through the
user's browser**. The IdP signs an XML assertion, the browser POSTs it to the
service provider (SP), and anyone controlling that browser can read and edit
it. So the whole protocol rests on the SP validating the signature correctly,
and on it reading identity only from what was signed.

## 1. Signature stripping

**The bug:** the SP verifies a signature *if one is present*, instead of
requiring one.

**The attack:**

1. Log in normally with your own account and capture the `SAMLResponse` in Burp.
2. Base64-decode it and change `NameID` from `attacker@corp.com` to `admin@corp.com`.
3. Delete the `<ds:Signature>` element entirely.
4. Re-encode and POST it to the ACS URL.

```python
# Vulnerable pattern
sig = assertion.find("ds:Signature")
if sig is not None:
    verify(sig, idp_cert)          # skipped when the attacker removes it
login(assertion.find("NameID").text)
```

**Fix:** a missing signature is a hard failure. Require the assertion (or the
whole response) to be signed, per your configuration, and reject anything else.

## 2. Certificate confusion

**The bug:** the SP verifies the signature with the certificate embedded in
the message (`<ds:KeyInfo>`) rather than the IdP certificate it was configured
with.

**The attack:** generate your own key pair, sign a forged assertion with it,
and put your certificate in `KeyInfo`. The signature is mathematically valid,
because it was checked with the attacker's own key.

**Fix:** verify only against the IdP certificate pinned from metadata at setup.
Never trust key material carried inside the assertion.

## 3. XML Signature Wrapping (XSW)

This is the classic one: the signature verifies correctly and the attack still
works.

![XML Signature Wrapping: the verifier checks the hidden signed assertion while the login code reads the forged one](/assets/img/saml-xsw.svg)

The root cause is that two parts of the SP locate "the assertion" differently:

- The **signature verifier** finds the signed element by ID
  (`Reference URI="#a1"`).
- The **login code** takes the first assertion it sees, e.g. XPath
  `//Assertion[1]`.

The attacker keeps the genuine signed assertion but moves it somewhere the
login code won't look (an `<Extensions>` element, inside the signature, after a
forged sibling), and puts an unsigned forged assertion first:

```xml
<samlp:Response>
  <saml:Assertion ID="evil">                    <!-- forged, unsigned, read by login code -->
    <saml:Subject><saml:NameID>admin@corp.com</saml:NameID></saml:Subject>
  </saml:Assertion>
  <samlp:Extensions>
    <saml:Assertion ID="a1">                    <!-- genuine, signed, checked by verifier -->
      <ds:Signature>… Reference URI="#a1" …</ds:Signature>
      <saml:Subject><saml:NameID>attacker@corp.com</saml:NameID></saml:Subject>
    </saml:Assertion>
  </samlp:Extensions>
</samlp:Response>
```

The verifier says "valid"; the login code reads `admin@corp.com`. There are
eight well-known placements (XSW1 to XSW8), and Burp's **SAML Raider** extension
tries all of them with one click.

**Fix:**

- Read identity **only from the node the verification routine returns**.
  Never search the document again after verifying.
- Validate against the SAML schema and reject responses with more than one
  `Assertion` or with duplicate `ID` values.
- Use a maintained SAML library; don't hand-roll XML handling.

## 4. Comment injection

Disclosed in 2018 across several SAML libraries. The attacker registers an
account at the IdP with an email like:

```text
admin@corp.com<!---->.evil.com
```

The IdP signs it, and the signature stays valid because XML canonicalization
ignores comments. But some libraries extracted `NameID` by reading only the
first text node, which is the part before the comment: `admin@corp.com`.

**Fix:** patched libraries that read the full text content of the element,
plus strict validation of the `NameID` format.

## 5. Replay

An assertion leaks through logs, a proxy, browser history on a shared machine,
or a misdirected redirect. The attacker POSTs it again before it expires.

**Fix:**

- Keep `NotOnOrAfter` short (minutes).
- Cache each assertion `ID` until it expires and reject repeats.
- Check `InResponseTo` against the `AuthnRequest` ID you issued. IdP-initiated
  SSO has no `AuthnRequest`, so it loses this check; disable it unless you need it.

## 6. Audience and recipient confusion

Every internal app trusts the same IdP. An attacker holds a valid assertion for
a low-value app (say, the cafeteria app) and POSTs it to the HR app. If HR
doesn't check `Audience`, it accepts it.

**Fix:** require `Audience` to equal your SP entity ID, and
`SubjectConfirmationData/@Recipient` to equal your ACS URL. This is the SAML
equivalent of checking `aud` on an OIDC ID token.

## 7. XXE in the parser

SAML is XML, and parsing happens **before** signature validation:

```xml
<!DOCTYPE r [ <!ENTITY f SYSTEM "file:///etc/passwd"> ]>
<samlp:Response> … &f; … </samlp:Response>
```

With external entities enabled, this reads local files or makes the SP send
requests to internal hosts (SSRF), without any valid signature.

**Fix:** disable DTDs and external entities in the parser.

```java
DocumentBuilderFactory dbf = DocumentBuilderFactory.newInstance();
dbf.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
dbf.setFeature("http://xml.org/sax/features/external-general-entities", false);
dbf.setFeature("http://xml.org/sax/features/external-parameter-entities", false);
dbf.setXIncludeAware(false);
dbf.setExpandEntityReferences(false);
dbf.setNamespaceAware(true);   // required for correct signature handling
```

## Summary

| Attack | What it exploits | Fix |
|---|---|---|
| Signature stripping | Signature treated as optional | Signature mandatory |
| Certificate confusion | Trusting the cert inside the message | Pinned IdP cert only |
| XSW | Verified element ≠ element read | Read from the verified node |
| Comment injection | Wrong text extraction from `NameID` | Patched library |
| Replay | No ID / time / request binding | Short expiry, ID cache, `InResponseTo` |
| Audience confusion | Assertion for another SP accepted | Check `Audience` and `Recipient` |
| XXE | Entities enabled in the parser | Disable DTDs and entities |

## Testing checklist

1. Capture a valid login with Burp and install **SAML Raider**.
2. Remove the signature and replay; change `NameID` and replay.
3. Re-sign with a self-signed certificate ("clone certificate").
4. Run every XSW variant.
5. Replay the same response twice, then again after `NotOnOrAfter`.
6. Send an assertion issued for another SP.
7. Try an XXE payload in the decoded XML.
8. If the IdP lets users set their own email, try the comment-injection trick.
