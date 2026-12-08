# Options explained

Every choice the wizard offers, with what it means and when to pick it. You can change any answer later with
`sudo ./portal-setup --edit`, then `portal-ctl apply` (the wizard does both).

- [0. Required programs](#0-required-programs)
- [1. What runs in the end](#1-what-runs-in-the-end)
- [2. Second factor (MFA): required or optional](#2-second-factor-mfa-required-or-optional)
- [3. Access from outside](#3-access-from-outside)
- [4. Why the home network is preferred](#4-why-the-home-network-is-preferred)
- [5. The *arr apps and the TRaSH Guides](#5-the-arr-apps-and-the-trash-guides)
- [6. The VPN gate for qBittorrent](#6-the-vpn-gate-for-qbittorrent)
- [7. Other settings](#7-other-settings)
- [8. Installing the root certificate](#8-installing-the-root-certificate-home-network-mode-only)
- [9. After the installation](#9-after-the-installation-checks-updates-emergencies-the-emergency-sheet)

## 0. Required programs

Before the wizard (and before every `portal-ctl` command) the kit runs a check (`kit/deps.sh`). It shows each requirement as `ok`
(with version) or `MISSING` (with the package name): python3 3.9+, whiptail, curl, CA certificates, openssl, cron, tar, gzip,
iproute2, flock, Docker (package `docker.io`, service running) and Docker Compose v2 (Ubuntu: `docker-compose-v2`,
Debian 13: `docker-compose`; Debian 12 only through Docker's official repository). Optional: `lp`/`lpr` for `portal-ctl secrets --print`.

| Situation | What happens |
|---|---|
| Everything is there | continues without a question |
| Something is missing, in a terminal | list, exact command, and the question "Install now? [y/N]". **No (the default) changes nothing.** Yes: apt installs the packages, the Docker service is started, then the check runs again |
| Something is missing, unattended (`--answers ... --yes`) | stops with the list, unless you allow it with `--install-deps` |
| Not an apt system | installs nothing and names the packages |
| python3 too old | tells you a newer system is needed (there is no package to replace it) |

Check only, without changing anything: `sudo ./portal-setup --check` or `sudo ./portal-ctl doctor` (exit code 0 = everything there, 1 = something missing).
Docker comes from your distribution's repository, not from Docker's own. It sets up a system service (dockerd, running as root) and the
`docker` group. If Docker is already installed another way on the machine, check that first.

## 1. What runs in the end

A **portal** (Authentik) at `https://portal.<domain>`: each person signs in once (password **and** a second factor: passkey or
security key, or an authenticator app) and sees the tiles of the apps their groups may use. In front of everything stands **Caddy**, the
reverse proxy (HTTPS certificates, forwarding to the apps, locks).

| Connection | Meaning | Examples |
|---|---|---|
| **SSO (OIDC)** | The app leaves the sign-in to the portal. One login for everything; the account in the app is created automatically. | Nextcloud, Immich, Paperless-ngx, Mealie, K7, Technitium |
| **Gate** | The app has no (good) login of its own. Before **every** request, Caddy asks the portal whether the person may enter. | Uptime Kuma, the *arr apps, qBittorrent, Pi-hole, Stirling PDF, Seerr |
| **Tile** | The app keeps its own accounts (for example a master password); the portal only shows a link. | Vaultwarden, Jellyfin, Plex |
| **Service** | No web login. | Time Machine, Recyclarr, FlareSolverr |

### Groups: who sees which app

- **Admins** (`portal-admins`; the "Admin" tick on a person) always see **all** apps and manage the portal. At least one person must be an admin.
- **You define the groups**: a name and a selection of apps. The wizard suggests **"Family"** (everyday apps: files, photos, documents,
  recipes, media server, Seerr ...) and **"Media"** (only Seerr and the media server). You can rename them, change their apps, delete them,
  or add your own (for example "Kids", "Friends") in the "Groups" step or later with `portal-setup --edit`. As long as you leave the
  suggestions alone, newly chosen everyday apps join them automatically; after your first change the groups are yours.
- **A person can be in several groups** and sees the apps of all of them. "Admin" is a separate tick, not a group.
- In Authentik a group is called `portal-<id>`. The id is made once from the name (a-z, 0-9, `-`) and stays the same when you rename the
  group. `admins` is reserved. The display name is stored as the attribute `portal_name` on the group.
- **Admin-only, deliberately not selectable for groups:** the *arr apps, qBittorrent, Pi-hole/Technitium administration, Dozzle, wg-easy,
  Uptime Kuma and the dashboard. They control the server, other people's downloads or the network (see section 4). Anyone who needs them is an admin.
- Everyday apps that are in **no** group are visible to admins only (the summary lists them).
- Accounts that the kit creates in advance (Immich) follow **who may open the app**, not a role. Nextcloud, Paperless-ngx, Mealie and K7
  create the account at the person's first portal sign-in.
- `portal-ctl apply` reconciles: people in the answers are put into exactly their groups (and taken out of other kit groups); permissions of
  an app for groups that no longer have it are deleted; removed groups are deleted in Authentik, unless someone who is **not** in the answers is
  still in them (then the group stays without app permissions, and the log says so). **People who are not in the answers** (created in the
  Authentik admin) and groups without the kit marker are never touched. Names `portal-<id>` are reserved for the kit: a group of that name created by hand would be adopted.
- `portal-ctl test` checks that every person is in exactly their groups and every app is permitted for exactly the admins and its groups.

**Existing installations (old roles admin/family/media):** the old answers are converted automatically. `admin` becomes the admin tick,
`family` becomes the group `family` ("Family", Authentik `portal-family`), and `media` the group `media` (`portal-media`), with the same apps as before.
The first `portal-ctl apply` or `update` afterwards also copies every membership that a person already had in Authentik (for example one
you set by hand in both groups) into the answers, and deletes nothing in that run (no membership, no permission, no group), so nobody loses access.
If you explicitly change a person in the same `--edit`, your new answer wins.

**Unattended** (`portal-setup --answers file.json --yes`), an example with three own groups and several memberships (`tests/answers-groups-example.json`):

```json
"groups": [
  {"id": "kids",      "name": "Kids",                 "apps": ["jellyfin", "seerr"]},
  {"id": "friends",   "name": "Friends & neighbours", "apps": ["jellyfin"]},
  {"id": "household", "name": "Household",            "apps": ["nextcloud", "immich", "paperless"]}
],
"users": [
  {"username": "anna", "name": "Anna", "email": "anna@example.org", "admin": true,  "groups": []},
  {"username": "mia",  "name": "Mia",  "email": "mia@example.org",  "admin": false, "groups": ["kids", "household"]},
  {"username": "sam",  "name": "Sam",  "email": "sam@example.org",  "admin": false, "groups": ["friends"]}
]
```

`id` may be left out (it is then made from `name`). Apps of a group that are not installed are ignored. An admin-only app in a group, an
unknown group on a person, or no admin at all stops the run with a clear message. Without `"groups"` the suggestions apply.

## 2. Second factor (MFA): required or optional

A password can be guessed, phished, or taken from someone else's data leak. The **second factor** (passkey or security key, or an authenticator app)
protects the account anyway. The portal is the door to every app, so it is the most important target. In the wizard you choose:

| Setting | What happens | When |
|---|---|---|
| **Required for everyone** (default) | Each person sets up a second factor from their setup link; without it there is no access. | **Strongly recommended** as soon as the portal can be reached from the **internet** (Cloudflare Tunnel, own proxy): passwords are tried there around the clock. |
| **Optional / off** | Nothing is forced. Anyone who wants it switches it on in their profile (Settings > MFA devices); whoever did is asked at sign-in. | Reasonable for a **home network only (+ VPN)** setup: strangers cannot reach the sign-in page, and the VPN is strong protection itself. |

With internet access the wizard asks again and advises against "Optional". Even on a home network, a second factor remains sensible for **admin accounts**:
anyone on your Wi-Fi (a visitor, an infected device) only has to guess one password otherwise. Whatever you choose, these always apply: password of at
least 10 characters with a breach check, lock after 5 failed attempts per address, recovery codes at setup. Change it later with `portal-setup --edit`, section "Security".

## 3. Access from outside

| Variant | Advantages | Drawbacks / requirements |
|---|---|---|
| **Home network only (+ VPN)** | Nothing is on the internet. The safest variant. **No domain needed** (see below). | Caddy creates its own certificate authority: install `/opt/portal/ca/root.crt` once on every device as trusted (see section 8). Away from home, only through the VPN. |
| **Cloudflare Tunnel** | No open ports; works behind **CGNAT / DS-Lite** (many cable and mobile connections). Protection by Cloudflare. | The domain must be on Cloudflare. **100 MB per upload request** (Immich videos fail; Nextcloud clients split uploads). **Video streaming is forbidden** by Cloudflare's terms (no Jellyfin/Plex through the tunnel). Cloudflare can see the traffic. |
| **Own reverse proxy** | No size limits, streaming allowed, everything stays with you. Let's Encrypt certificates automatically. | A **public IPv4** (or IPv6) address is required, which is impossible behind CGNAT/DS-Lite. Router: forward TCP 80 + 443 to the server. With a changing IP you need **dynamic DNS**. |

### Do I need a domain?

**Only for access from the internet without a VPN** (Cloudflare Tunnel, own proxy). Not on a pure home network: the apps do need names
(`portal.<name>`, `cloud.<name>` ...) because each one lives at its own address, but a local name is enough. The wizard **recommends `home.local`**
(so `portal.home.local`, `cloud.home.local` ...). Your home network resolves it itself (the DNS service on this server, or entries in your router).

| Name | Note |
|---|---|
| **`home.local`** (recommended) | Works well on Windows, macOS and iPhone. But `.local` is also the name for **mDNS/Bonjour**: some Linux desktops (nss-mdns) and older Android versions look `.local` up through mDNS only and ignore the DNS server. If a device cannot find the names, this is the cause. |
| `home.arpa` | The name reserved for home networks by the Internet standards (RFC 8375), without the mDNS quirk. The fallback if `.local` does not work on a device. |
| Your own domain | Only worthwhile for internet access without a VPN, or so that devices without the root certificate installed can connect without warnings (Let's Encrypt through DNS). |

**Away from home** you reach everything through the **VPN (WireGuard)**: the VPN puts the device onto the home network, where the same names apply.
Important: in the VPN (wg-easy) the **DNS service of this server must be entered as the DNS server**, otherwise the phone cannot find `portal.home.local`.

### DNS service: Pi-hole or Technitium

For the names to point at the server, your home network needs a DNS server that knows them. You choose one (not both; both need port 53):

| | Pi-hole | Technitium DNS |
|---|---|---|
| What it is | The best-known ad and tracker blocker for the home network. | A full DNS server with a web console. |
| Strengths | Very simple, huge community, many ready-made block lists, clear statistics. | Own zones and records, encrypted DNS (DoH/DoT/DoQ), block lists, query log, a second server for failover later. |
| Limits | Plain as a DNS server (local names work, but it is not a full DNS server). | More powerful but more technical; the ad-blocking side is less polished. |
| In the portal | **Gate**: the portal protects the page; Pi-hole has no SSO of its own. | **Real SSO (OIDC)**: portal admins sign in without a second password. A local fallback account `admin` stays (password `TECH_ADMIN_PASS` in `.env`). |
| Good if | the ad blocker is what you care about. | you want to manage your home network cleanly and flexibly yourself. |

**How Technitium is connected to the portal** (the installer does this): Authentik gets an OIDC application `technitium` with a mapping that passes the
user's application entitlements as `roles`; the entitlement "Technitium Admins" is held by the group `portal-admins`. In Technitium, SSO is switched on by API
(issuer `https://portal.<domain>/application/o/technitium/`) and "Technitium Admins" is mapped to the local group "Administrators"; new accounts are
created only for mapped users. Technitium fetches the provider through its own DNS resolution, which is why it knows the portal names (a zone with a wildcard) and trusts Caddy's
root certificate. The installer also sets up forwarders to 1.1.1.1 and 9.9.9.9, recursion for private networks only, and an ad block list (StevenBlack).
Guide: [Authentik integration for Technitium](https://integrations.goauthentik.io/networking/technitium/) (community status).

**Dynamic DNS** is needed only with your own reverse proxy **and** an IP address that changes (almost all home connections). Options: the router
(FRITZ!Box/MyFRITZ, UniFi ...), a Cloudflare DDNS container (domain at Cloudflare, API token with "Zone.DNS Edit"), a DuckDNS container (free subdomain; your domain points to it by CNAME).
With the tunnel and in home-network mode it is not needed.

## 4. Why the home network is preferred

Every app on the internet is attack surface. The portal protects with a login and a second factor, but administration apps have far-reaching rights:

- **Sonarr/Radarr/Lidarr/Prowlarr/Bazarr**: write access to all media, API keys, indexer accounts.
- **qBittorrent**: can download arbitrary files and run scripts after a download.
- **Pi-hole, Dozzle, the VPN console**: control over the network and over Docker.

These apps are therefore **always reachable from the home network only** (Caddy answers connections from public addresses with 403), whichever access
variant you chose. For use away from home there is the **VPN** (WireGuard/wg-easy): the phone is then "at home" and reaches everything. Only apps your
people use on the go make sense publicly: photos, files, recipes, documents, and **Seerr**, so that requests work from anywhere without anyone reaching the administration.

## 5. The *arr apps and the TRaSH Guides

- **Folder layout** (TRaSH): one shared folder `data` with `torrents/{tv,movies,music}` and `media/{tv,movies,music}`, mounted as `/data` in **all**
  containers. Only then do **hardlinks** and instant moves work: a file exists once on disk, is seeded **and** is in the library.
- **User**: all media containers run as the user `portal` (UID/GID 1500), `UMASK=002`.
- **Prowlarr** manages the indexers and hands them to Sonarr/Radarr/Lidarr automatically (full sync). You enter the indexers yourself.
- **Recyclarr** syncs the TRaSH **quality profiles and custom formats** daily. You choose:

  | Profile | For |
  |---|---|
  | WEB-1080p / HD Bluray + WEB | the standard, a good compromise of quality and size |
  | WEB-2160p / UHD Bluray + WEB | 4K; needs a lot of storage and a 4K-capable TV |
  | [German] HD / UHD | German audio preferred (DL/Multi), otherwise as above |
  | [Anime] Remux-1080p | anime following the TRaSH anime guide |

- **FlareSolverr** helps with indexers behind Cloudflare protection: set the tag `flaresolverr` on the indexer.
- **Bazarr** fetches subtitles; after the first start you enter Sonarr/Radarr in it (host `sonarr`/`radarr`, API keys from `/opt/portal/.env`).
- **Seerr** takes requests and passes them to Sonarr/Radarr.
- The apps do not check a login of their own (`AuthenticationMethod External`): they can be reached only through Caddy, only from the home network,
  and the portal gate asks for the sign-in first.

### Media server: Jellyfin, Plex or K7, and how it works with the *arr stack

The media server is the "library": it shows movies, shows (and music) on the TV, phone and in the browser, remembers what was watched, and converts formats when needed (transcoding).
The wizard allows a **multiple choice** (for example Jellyfin for video and K7 for music); each extra server costs RAM and upkeep.

| | Jellyfin | Plex | K7 |
|---|---|---|---|
| What | Movies, shows, music | Movies, shows, music | Movies, shows, music |
| Licence, account | Free and open source, **no account** with the vendor, no ads | Not open source, **Plex account required** (sign-in and metadata through Plex's servers) | Open source (AGPL-3.0), no vendor account |
| Cost | All features free, including hardware transcoding | Basic features free; hardware transcoding, offline download to the phone and more need **Plex Pass** | Free |
| Apps | Android, iOS, TV boxes: usable, less polished | Very mature on almost every device, easy sharing with friends, own remote access | Web, Android (phone/TV), Windows; iOS/Mac **not tested** by the developer; **OpenSubsonic** for music apps (Symfonium, Feishin) |
| Sign-in | Own accounts (portal SSO possible through a plugin, not set up here) | Plex accounts | **Portal SSO (OIDC) is set up**: one login for everything; the first user who signs in this way becomes administrator |
| Database | built in | built in | own PostgreSQL (installed with it) |
| Maturity | Established for years, large community | Very mature | **Young** (since July 2026, one developer, fast releases): less proven, small community |
| Good if | you want independence and privacy | the best experience on every device matters more | SSO and music in the same interface matter to you and you accept a young project |

All of them run on the home network/VPN (video streaming through a Cloudflare Tunnel is not allowed by Cloudflare's terms). K7 mounts the media folders **read-only** and puts nothing next to your files.
**Seerr** can connect only to **Plex or Jellyfin**, not to K7: if you use Seerr, also choose one of those two.

**How it works together with the *arr apps:**

1. **Sonarr** (shows) and **Radarr** (movies) download through **qBittorrent** (behind the VPN gate), rename the files by the TRaSH scheme and place them in `/data/media/tv` and `/data/media/movies`; **Lidarr** (music) in `/data/media/music`.
2. The media server reads **exactly those folders** as libraries: new episodes and movies appear on their own, with poster, description and cast (matched through the TVDB/TMDB id in the name).
3. **Recyclarr** sets the naming to suit the media server (scheme `plex-tvdb`/`plex-tmdb` or `jellyfin-tvdb`/`jellyfin-tmdb`); with both servers the Plex scheme applies; with K7 only, the default naming stays (K7 reads folders and file names without requiring a particular scheme).
4. **Bazarr** puts subtitles next to the files; the media server finds them.
5. **Seerr** ties it together for your users: a request in Seerr (signed in with the Plex or Jellyfin account) -> Sonarr/Radarr download -> the media server shows it.
6. Thanks to the **TRaSH folder layout** (`/data` with `torrents/` and `media/` on the same file system) each file exists only **once** on disk (hardlink): seeded **and** in the library.
7. Optional: in Sonarr/Radarr under Settings > Connect, add the media server so that new episodes show up immediately (otherwise it scans by itself after a few minutes).

Without a media server the *arr apps only store files, and Seerr cannot sign anyone in. That is why the wizard asks when you choose *arr/Seerr without one.

## 6. The VPN gate for qBittorrent

With a torrent, every tracker and every peer sees the IP address that downloads and shares. Without a VPN that is your home IP. A VPN alone is not
enough: if it drops briefly, traffic otherwise continues over the normal connection (**IP leak**).

| Variant | How | Assessment |
|---|---|---|
| **A) gluetun + qBittorrent** (default) | qBittorrent has **no network of its own** (`network_mode: service:gluetun`). gluetun builds the VPN, and its firewall lets nothing else out. VPN gone = network gone. | Recommended. Many providers built in (Mullvad, ProtonVPN, AirVPN, PIA ...), WireGuard or OpenVPN, port forwarding (ProtonVPN, PIA). |
| B) All-in-one image (for example binhex/arch-qbittorrentvpn) | VPN and client in one container with its own iptables lock. | Works, but tied to that image; not set up automatically. |
| C) VPN on the router / for the whole server | Everything goes through the VPN. | The leak protection depends on the router rule; all other services also sit inside the VPN. Not recommended. |
| D) No VPN | - | Your home IP is publicly visible. Only if you know what you are doing. |

In addition:

- qBittorrent is bound to the VPN interface `tun0` (a second safeguard).
- The installer and `portal-ctl leaktest` compare the IP inside the container with your home IP. If they are equal, qBittorrent is stopped.
- Without a provider entered, gluetun and qBittorrent stay **off** (`portal-ctl vpn` enters one and starts both).

### Dashboard: state of the server and apps

Every installation gets a **dashboard** (can be deselected) at `dash.<domain>`: at the top **CPU and memory** (with swap) and **uptime**, below it the **storage space** of the data folders and a table with **every app (every container)**: state (running/stopped/unhealthy), **CPU** and **RAM**. It refreshes every 10 seconds.

- **Home network only and admins only**, **even if the portal has a public domain**: Caddy answers requests from public addresses with 403, and the portal gate asks for the sign-in as well. It is never offered through the Cloudflare Tunnel.
- **Read-only**: Docker access goes through a proxy that allows only listing and statistics (no starting, stopping, executing, no secrets). The proxy sits in a separate, sealed-off network that only the dashboard reaches; the dashboard itself is a single Python script without extra packages (amd64 and arm64).
- **Limits**: it shows the current value, **no history** and no alerts. For history and alarms, Uptime Kuma (availability) is included; if you want charts over weeks, add Beszel, Netdata or Prometheus/Grafana.

## 7. Other settings

- **Immich recognition (ML)**: faces, objects ("dog", "beach"). About 1 GB RAM; on ARM CPU only, so slow.
- **Nextcloud upload size**: limit for single files (default 16G). With the Cloudflare Tunnel, 100 MB per request on top.
- **Time Machine**: an SMB share for Macs, **home network only**. It is deliberately not offered over the internet (SMB is a well-known entry point and does not go through a tunnel);
  away from home the Mac backs up over the VPN. The share listens only on the server's LAN address, so the Mac does not find it by itself: once, in Finder choose
  **Go > Connect to Server**, `smb://<server-ip>/`, user `timemachine`, then pick the volume in the Time Machine settings.
- **Backup**: daily database dumps and settings into `backup` (not the photos/media themselves; those belong on a second disk and, in addition, off-site). Restore:
  `docker exec -i <db> pg_restore -U <user> -d <db> --clean < file.dump`.
  **Not part of the kit (out of scope): encrypted or off-site backups.** The backup sits on the same machine, unencrypted, and contains `.env` with all secrets.
  You set up an encrypted off-site copy (for example with borg or restic) yourself; the wizard and the report point this out.
- **Pi-hole / Technitium**: ad blocker and local DNS; all portal names point straight to the server on the home network. Enter it as DNS in your router (see above).
- **WireGuard (wg-easy)**: VPN for the road; router: forward UDP 51820. Behind CGNAT without IPv4, reachable over IPv6 only.

## 8. Installing the root certificate (home-network mode only)

File: `/opt/portal/ca/root.crt` (fetch it, for example, with `scp`).

- **Windows**: double-click, "Install certificate", Local Computer, "Trusted Root Certification Authorities".
- **macOS**: double-click (keychain "System"), then in the certificate set "Trust: Always Trust".
- **iPhone/iPad**: open the file by AirDrop/mail, Settings > Profile Downloaded > install; then Settings > General > About > Certificate Trust Settings > switch it on.
- **Android**: Settings > Security > Encryption > Install certificate > CA certificate.
- **Linux**: copy to `/usr/local/share/ca-certificates/portal.crt`, then `sudo update-ca-certificates`.

## 9. After the installation: checks, updates, emergencies, the emergency sheet

- **`portal-ctl test [--deep]`** checks that the settings really took effect, not merely that containers are running: Authentik (blueprints, users, second factor, `akadmin` off,
  login lock), every SSO key (client id + secret), whether each app reaches the portal login **from the inside** (name + certificate), Nextcloud (cron, SSO provider, trusted domain),
  Immich (SSO, users), *arr (API keys, root folders, download client, Prowlarr connections, TRaSH profiles, renaming), qBittorrent (login, `tun0` binding, categories, leak test),
  library paths (a file from Sonarr/Radarr/Lidarr must be at the same path in the media server; hardlink download -> library), DNS (answer on port 53), WireGuard, Time Machine,
  the dashboard, Kuma monitors, backup. `--deep` also runs a real backup (and reads the dumps back) and tests the home-network lock from a "foreign" address.
  Result: PASS / WARN / FAIL / INFO (INFO = a manual step, for example the Jellyfin wizard, entering indexers). It runs automatically at the end of the installation; the report is in `/opt/portal/test-report.txt`.
- **Pinned versions**: no image runs on `latest`. The installed versions are in `/opt/portal/versions.lock.json`; a newer kit state (`git pull`) changes nothing there, not even `apply`.
  Only `portal-ctl update` takes the versions from `kit/versions.py`: first pull the images (if that fails, everything stays as it was), then a backup, a restore point (compose file,
  Caddyfile, versions and the exact image ids; the last 5 are kept), switch over, wait until everything is healthy (longer on ARM), re-wire all settings and run the test.
  `portal-ctl rollback [TIMESTAMP]` goes back, also for images with a floating tag (caddy:2, postgres:16). Databases only with `portal-ctl rollback --restore-db`
  (restores the dumps from the backup taken before the update).
- **Locked out**: `portal-ctl recover <user>`, see [RECOVERY.md](RECOVERY.md).
- **Uptime Kuma** is filled on request: monitors for all (or chosen) apps through the real addresses (the way you open them) and a notification channel
  (ntfy, Discord or Telegram). Without a channel you only see outages when you look. Kuma has its own login (`admin`, password `KUMA_PASS`). Afterwards: `portal-ctl kuma`.
- **Changing the domain, access mode or sub-names later** is not a harmless change: passkeys are bound to the old domain, every device and app must sign in again, bookmarks become invalid.
  `portal-setup --edit` and `portal-ctl apply` therefore warn clearly (default: No), take a backup first, and afterwards re-align what can be corrected (certificates, Caddy, redirect URIs,
  Nextcloud, Immich, DNS). Unattended only with `"accept_identity_change": true` in the answers file.
- **Cloudflare Tunnel and SSO**: the portal name is additionally served internally over HTTPS (own CA), and all containers resolve it to Caddy. If the tunnel or the internet
  goes down, signing in to the apps keeps working (only access from outside is missing).
- **The emergency sheet**: `portal-ctl info` (addresses, paths, commands with your real names, backup restore; no secrets) and `portal-ctl secrets` (additionally every generated
  password/key; masked on screen, `--reveal` shows them). Save it with `--encrypt FILE` (AES-256, your own password), `--html FILE` (for printing), `--print`, or `--save FILE`.
  An interactive installation offers this at the end. The sheet belongs **away from the server** (password manager, a printout in a safe).
