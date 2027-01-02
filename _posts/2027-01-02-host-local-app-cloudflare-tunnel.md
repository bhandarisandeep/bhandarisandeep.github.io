---
layout: post
title: "Put an App on an Old Laptop Online with Cloudflare Tunnel (No Open Ports)"
date: 2027-01-02 16:30:00 +0530
tags: [cloudflare, tunnel, self-hosting, zero-trust, homelab, security]
image: /assets/img/card-cloudflare-tunnel.svg
excerpt: "How I put a self-hosted app running on an old Debian laptop at home on a real https subdomain, without a static IP, port forwarding or a reverse proxy: moving DNS to Cloudflare, running cloudflared, adding a published application route, and the security caveats that come with it."
---

I wanted my self-hosted social media scheduler, running on an old HP laptop at home, to be
reachable at `https://ssm.bhandarisandeep.com` from my phone, anywhere. My home connection has no
static IP (and may be behind carrier-grade NAT), and I didn't want to open a port on the router.
Cloudflare Tunnel solves exactly this: the laptop makes an **outbound** connection to Cloudflare,
and Cloudflare sends requests for the hostname down that connection.

```
phone ──https──▶ Cloudflare edge ◀──outbound tunnel── cloudflared on laptop ──▶ http://localhost:8010
```

Nothing listens on the internet side of my router. The app itself only binds to `127.0.0.1`.

## 1. Move the domain's DNS to Cloudflare

A tunnel hostname has to be in a zone Cloudflare manages. My domain is registered at GoDaddy, so I
added the domain to a free Cloudflare account and replaced GoDaddy's nameservers with the two
Cloudflare gave me.

Caveats:

- **Replace, don't add.** Keep only Cloudflare's two nameservers. Mixing old and new nameservers gives
  inconsistent answers.
- Cloudflare imports the existing records. Check they're all there before switching, especially the
  ones for GitHub Pages (the `A` records for the apex and the `www` `CNAME`), or the blog goes down.
- While you're in there, delete records for things you no longer run. I had an old `NS` delegation for
  a retired subdomain pointing at a DNS provider I no longer used. A dangling `NS` or `CNAME` is a
  subdomain takeover waiting to happen: anyone who can claim that zone at the provider can serve
  content on your domain.

## 2. Create the tunnel and run `cloudflared`

In the dashboard: **Networking → Tunnels → Create a tunnel** (Cloudflared type), give it a name, and
pick Debian. It shows one command that installs the connector as a system service with its token.
Run it on the laptop:

```bash
sudo cloudflared service install <TOKEN-FROM-DASHBOARD>
systemctl status cloudflared
```

The token is a credential for the tunnel. Don't paste it into chats, tickets or shell history you
share. If it leaks, rotate it from the tunnel's page.

Because it's a systemd service, the tunnel comes back on its own after a reboot or a power cut. Two
extra things made the laptop a real always-on server:

```bash
# keep running with the lid closed
sudo sed -i 's/^#\?HandleLidSwitch=.*/HandleLidSwitch=ignore/' /etc/systemd/logind.conf
sudo sed -i 's/^#\?HandleLidSwitchExternalPower=.*/HandleLidSwitchExternalPower=ignore/' /etc/systemd/logind.conf
sudo systemctl restart systemd-logind
```

…and the app itself runs in Docker with `restart: unless-stopped`, so it starts with the machine.

![Tunnels list: the new tunnel is Healthy with one replica](/assets/img/cloudflare-tunnel/tunnels.png)

The inactive one above was a first attempt; delete tunnels you don't use.

## 3. Add a published application route

Open the tunnel → **Routes → Add route → Published application**: hostname `ssm.bhandarisandeep.com`,
service `http://localhost:8010` (the app's port on the laptop). Cloudflare creates the DNS record for
you: a proxied `CNAME` to the tunnel.

![Route added: Cloudflare created the CNAME for the hostname automatically](/assets/img/cloudflare-tunnel/route-added.png)

![The route: ssm.bhandarisandeep.com → http://localhost:8010](/assets/img/cloudflare-tunnel/routes-page.png)

I never created an `ssm` record myself, and it never existed at GoDaddy; adding the route is what
makes the subdomain. That confused me for a minute.

## Security caveats

A tunnel removes the open port, not the need for security. The app is now on the public internet.

- **The app still needs its own login.** Mine has a password login with rate limiting, server-side
  sessions and CSRF protection. The tunnel does no authentication by default.
- **Put Cloudflare Access in front** (Zero Trust → Access → Applications) to require a Google login
  before a request ever reaches the laptop. Leave out paths that machines call (OAuth callbacks from
  platforms, webhook receivers, an MCP endpoint with its own key) with a *Bypass* policy scoped to
  those paths only.
- **Bind to localhost.** Publish the container as `127.0.0.1:8010:8000`, not `8010:8000`, so the app
  isn't also reachable from every device on the home Wi-Fi.
- **Client IPs.** Behind the tunnel every request comes from `cloudflared`. If the app rate-limits by
  IP, trust `X-Forwarded-For` / `CF-Connecting-IP` only from the connector's address, or every attacker
  shares one bucket with you (or can spoof their way out of one).
- **Subdomains on a free plan are free.** Cloudflare doesn't charge for tunnel hostnames or proxied
  subdomains; the paid parts are add-ons like advanced certificates and some Zero Trust features.

## What I'd check if it doesn't work

| Symptom | Likely cause |
|---|---|
| `502 Bad Gateway` from Cloudflare | Tunnel is up but the app isn't answering on the route's port (container restarting, wrong port) |
| `1033` / tunnel error page | `cloudflared` isn't running or can't reach Cloudflare |
| DNS doesn't resolve | Nameservers not switched yet, or the route was added in a different zone |
| Works on Wi-Fi, not on mobile data | You're testing the LAN IP, not the hostname |
