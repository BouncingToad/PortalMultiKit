# PortalMultiKit

**A guided installer that turns one Linux machine into a private home portal: one login, with a second factor, for all your self-hosted apps.**

[![CI](https://github.com/BouncingToad/PortalMultiKit/actions/workflows/ci.yml/badge.svg)](https://github.com/BouncingToad/PortalMultiKit/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Platforms](https://img.shields.io/badge/platform-x86__64%20%7C%20arm64-lightgrey)

PortalMultiKit asks you what you want to do (back up photos, share files, stream media, block ads ...), checks what your
machine can carry, and then sets up everything with Docker:

- **[Authentik](https://goauthentik.io)** as the portal: every person signs in once, with a password and a second factor
  (passkey, security key or authenticator app), and sees a tile for each app they are allowed to use.
- **[Caddy](https://caddyserver.com)** in front of everything: HTTPS certificates, the login gate, and a lock that keeps
  admin tools reachable from your home network only.
- **The apps you pick**, already connected to the portal login: single sign-on where the app supports it, the gate where it doesn't.

Nothing on your system changes until you review the summary and choose **Install**.

> The installer itself is bilingual: its prompts are available in English and German (you choose at the start).

## Contents

- [What you get](#what-you-get)
- [Requirements](#requirements)
- [Quick start](#quick-start)
- [Day-to-day commands](#day-to-day-commands)
- [Documentation](#documentation)
- [Limitations](#limitations)
- [Legal note on the media apps](#legal-note-on-the-media-apps)
- [Contributing](#contributing) · [Security](#security) · [License](#license)

## What you get

| Area | Apps | How they sign in |
|---|---|---|
| Portal and proxy | Authentik, Caddy | always installed |
| Files and documents | Nextcloud, Paperless-ngx, Stirling PDF, IT-Tools | single sign-on (Nextcloud, Paperless), gate (Stirling, IT-Tools) |
| Photos | Immich (optional face and object recognition) | single sign-on |
| Passwords | Vaultwarden (works with the Bitwarden apps) | own accounts, tile in the portal |
| Household | Mealie (recipes, meal plan, shopping list) | single sign-on |
| Media servers | Jellyfin, Plex, K7 (pick one or more) | own accounts (Jellyfin, Plex), single sign-on (K7) |
| Media automation | Seerr, Sonarr, Radarr, Lidarr, Prowlarr, Bazarr, Recyclarr, FlareSolverr, qBittorrent behind a VPN gate (gluetun) | gate; set up following the [TRaSH Guides](https://trash-guides.info) |
| Network | Pi-hole **or** Technitium DNS, WireGuard (wg-easy), Time Machine for Macs | gate (Pi-hole, wg-easy), single sign-on (Technitium) |
| Monitoring | Uptime Kuma, Dozzle, a built-in read-only dashboard | gate |
| Docker manager | Arcane: installed and newer version per app (read-only by default) | single sign-on |

The full list with versions is in [Apps](docs/apps.md). Nothing runs on `latest`: versions are pinned, and you update on purpose with `portal-ctl update` ([Updating the apps](docs/updating.md)).

All 27 apps have images for **x86_64 and arm64**. Admin tools (the *arr apps, qBittorrent, DNS and VPN consoles, Dozzle,
Uptime Kuma, the dashboard) are **reachable from the home network only and visible to admins only**, whatever access mode you choose.

**Who sees what:** admins see every app. Everyone else sees the apps of their groups. You define the groups (the wizard
suggests "Family" and "Media"), and a person can be in several of them.

**Access modes:**

| Mode | Needs | Good for |
|---|---|---|
| Home network only (+ WireGuard VPN on the go) | nothing extra; no domain needed (`home.local` or `home.arpa`) | the safest setup; recommended |
| Cloudflare Tunnel | a domain on Cloudflare | homes without a public IPv4 address (CGNAT / DS-Lite) |
| Your own reverse proxy | a public IP, ports 80/443 forwarded, a domain (and DynDNS if the IP changes) | no upload limits, media streaming from outside |

## Requirements

- A 64-bit machine: **x86_64** or **arm64** (Raspberry Pi 4 or 5 with a 64-bit OS). 32-bit ARM is refused, because Authentik and Immich do not run there.
- **Debian 12/13, Ubuntu 24.04 LTS or Raspberry Pi OS (64-bit).**
- **RAM:** 4 GB for the core and small apps, 8 GB with Immich and Paperless-ngx, 16 GB or more for everything. The wizard adds up the estimate for your choice.
- A **fixed LAN IP** for the server (reserve it in your router).
- Programs: python3 (3.9+), whiptail, curl, CA certificates, openssl, cron, tar, gzip, iproute2, flock, Docker and Docker Compose v2.
  You don't have to install these first: the kit lists what is missing and installs it from your distribution's repository **only after you say yes**.
  (Debian 12 has no Compose v2 package; install Docker from [Docker's own repository](https://docs.docker.com/engine/install/debian/) there.)

## Quick start

```bash
git clone https://github.com/BouncingToad/PortalMultiKit.git
cd PortalMultiKit
sudo ./portal-setup --check   # only checks the required programs, changes nothing
sudo ./portal-setup           # the guided setup
```

The wizard walks you through: language, system check, what you want to do, apps, access mode, names, security, network,
groups, people and app settings. It ends on a **summary** where every section can still be changed. Only **Install** starts the work.

When it is done, `/opt/portal/REPORT.txt` lists the addresses, one-time setup links (valid 24 h) for the admins, and the few
steps left for you (router settings, installing the root certificate on your devices ...). The installer then runs the
self-test and offers to save an encrypted emergency sheet.

Step-by-step instructions: **[docs/getting-started.md](docs/getting-started.md)**.

## Day-to-day commands

```bash
sudo ./portal-setup --edit                 # change your answers (summary screen), then apply them
sudo ./portal-ctl status                   # containers and their state
sudo ./portal-ctl test [--deep]            # check that every setting really took effect
sudo ./portal-ctl link <user>              # one-time setup link for a person
sudo ./portal-ctl recover <user>           # locked out: reset the second factor, clear the lock, print a link
sudo ./portal-ctl update | rollback        # move to this kit's pinned versions (backup first) / go back
sudo ./portal-ctl info                     # addresses, paths and commands (no secrets)
sudo ./portal-ctl secrets --encrypt sheet.enc   # emergency sheet with all passwords, encrypted
```

Full reference: [docs/manual.md](docs/manual.md#command-reference).

## Documentation

| Document | What it covers |
|---|---|
| [Getting started](docs/getting-started.md) | Preparing the machine, running the wizard, first login |
| [Apps](docs/apps.md) | All 27 apps: what they do, how they sign in, RAM, pinned versions |
| [Updating the apps](docs/updating.md) | Why nothing runs on `latest`, how to update, update one app early, roll back |
| [User manual](docs/manual.md) | Every wizard step, everyday operation, updates, backups, all commands, file locations |
| [How it works](docs/how-it-works.md) | Architecture: portal, gate, single sign-on, networks, pinned versions, code layout |
| [Options explained](docs/OPTIONS.md) | Every choice in the wizard, with pros and cons |
| [Locked out? Recovery](docs/RECOVERY.md) | Break-glass access when a phone or key is lost |
| [Known limitations](docs/known-limitations.md) | What the kit does not do, and what has not been tested |
| [Testing](docs/testing.md) | The test suites and how the kit was tested on real machines |

## Limitations

- **The daily backup is unencrypted and stored on the same server** (it includes `/opt/portal/.env` with every secret).
  An encrypted off-site copy (for example with restic or borg) is up to you.
- Whoever has root on the server has access to everything. Keep the server in trusted hands.
- Not tested yet: a real Cloudflare Tunnel, Let's Encrypt with a real domain, real VPN providers, Plex, Time Machine with a real Mac.

More in [docs/known-limitations.md](docs/known-limitations.md).

## Legal note on the media apps

Sonarr, Radarr, Lidarr, Prowlarr and qBittorrent are tools to manage and download files. Whether a download is legal depends
on the content and on the law where you live. Use them only for content you are allowed to download and share (free licences,
public domain, your own recordings). BitTorrent uploads while it downloads. The VPN gate protects your privacy towards your
internet provider; it does not make an unlawful download lawful. The kit ships no indexers and no sources.

## Contributing

Bug reports, ideas and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Security

Please report vulnerabilities privately, as described in [SECURITY.md](SECURITY.md), not in a public issue.

## License

[MIT](LICENSE). The software comes without warranty. Each app the kit installs keeps its own licence.
