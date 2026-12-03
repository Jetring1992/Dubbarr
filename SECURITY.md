# Security policy

## Supported versions

Only the **latest release** (`ghcr.io/jetring1992/dubbarr:latest`) gets security fixes. Please update before reporting.

## Reporting a vulnerability

**Please don't open a public issue for security problems.**

Report privately through GitHub: **[Security → Report a vulnerability](https://github.com/Jetring1992/dubbarr/security/advisories/new)**.

Include what you found, how to reproduce it, the version you tested and what an attacker could do with it. You'll get a reply within a few days; once a fix is out, the advisory is published with credit to you (unless you'd rather not).

## Scope

In scope: the Dubbarr web app and API, its authentication, the Docker image and the Unraid template.

Out of scope: running Dubbarr exposed to the internet without authentication, problems in Sonarr, Radarr, Plex or Subarr themselves, and denial of service from your own network.

## How Dubbarr protects you

- Login like Sonarr/Radarr (forms, basic or external), scrypt-hashed passwords, login rate limiting, signed session cookies
- CSRF protection on every change, a strict Content Security Policy
- API key for webhooks, Subarr and scripts, with one-click regeneration
- Secrets never sent to the browser; can come from environment variables or Docker secrets (`*_FILE`)
- Container runs as your PUID/PGID, works with a read-only root filesystem and no extra capabilities
- Media can be mounted read-only; nothing is changed until you monitor something and turn off dry run

Keep Dubbarr on your LAN or behind a VPN / authenticating reverse proxy.
