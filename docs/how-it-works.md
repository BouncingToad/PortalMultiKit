# How it works

A short tour of the design, for people who want to understand, audit or extend the kit.

## The pieces

```
 browser / app
      |
      v
 +---------+   forward-auth    +-----------+
 |  Caddy  | ----------------> | Authentik |  (the portal: users, groups, MFA, SSO provider)
 +---------+                   +-----------+
      |  reverse proxy
      v
 apps on the "portal" network  (Nextcloud, Immich, Paperless-ngx, Mealie, Vaultwarden, ...)
 apps on the "media" network   (Sonarr, Radarr, Lidarr, Prowlarr, Bazarr, qBittorrent via gluetun, ...)
```

- **Caddy** terminates HTTPS, routes each name (`cloud.<domain>`, `photos.<domain>` ...) to its app, and applies the locks.
- **Authentik** is the identity provider. It holds the people, groups and second factors, and issues OIDC logins.
- Everything else is an ordinary container started from one generated Docker Compose file.

## Three ways an app joins the portal

| Connection | How | Apps |
|---|---|---|
| **SSO (OIDC)** | The app is registered in Authentik as an OIDC client. The installer creates the client, writes its id and secret into the app's configuration and checks that the app can reach the login from inside. | Nextcloud, Immich, Paperless-ngx, Mealie, K7, Technitium |
| **Gate** | The app has no good login of its own. Caddy sends a forward-auth request to Authentik before every request; only permitted people get through. The apps are configured to trust the gate (for example `AuthenticationMethod External` for the *arr apps). | Uptime Kuma, *arr apps, qBittorrent, Pi-hole, Stirling PDF, Seerr, Dozzle, wg-easy, the dashboard, IT-Tools |
| **Tile** | The app keeps its own accounts; the portal shows only a link. | Vaultwarden, Jellyfin, Plex |

Because the gate sits in Caddy, an app that is only reachable through Caddy cannot be used without passing it.

## Who may see what

Access is decided by Authentik groups. The kit owns every group named `portal-<id>` (and the admin group `portal-admins`). Each app has an application in Authentik
whose bindings are generated from your answers: admins plus the groups that include that app. `portal-ctl apply` reconciles Authentik to the answers, and never touches people
or groups the kit didn't create. Admin-only apps are excluded from group selection in the code (`kit/catalog.py`, `suggest: []`; `kit/groups.py`).

## Networks

| Network | Purpose |
|---|---|
| `portal` | Caddy and the everyday apps. Caddy listens on the server's **LAN IPv4 address** and loopback only |
| `backend` | internal only: databases and caches, not reachable from outside |
| `media` | the *arr apps and the download client, kept apart from the everyday apps; Jellyfin sits on both |
| `dashnet`, `dozzlenet`, `arcanenet` | internal only: a Docker-API proxy for the dashboard, for Dozzle and for Arcane (read-only unless you switch Arcane to manage mode) |

**Home-network lock.** Admin tools and everything marked LAN-only are served only when the client address is private. From a public address Caddy answers 403,
whichever access mode you chose. The Cloudflare Tunnel never offers these apps.

**VPN gate.** qBittorrent has no network of its own (`network_mode: service:gluetun`). gluetun's firewall lets nothing out except through the VPN, so no VPN means no network.
qBittorrent is also bound to `tun0`, and a watchdog and `portal-ctl leaktest` compare its public IP with your home IP.

## Pinned versions, updates and rollback

Every image reference lives in `kit/versions.py`. A new kit release changes that file. The installed versions are frozen in `/opt/portal/versions.lock.json`, and only
`portal-ctl update` moves them: pull first, backup, restore point, switch, wait for health, re-wire, test. A restore point stores the compose file, the Caddyfile, the versions
and the exact image ids, so that `rollback` also works for floating tags such as `caddy:2` or `postgres:16`. See the [manual](manual.md#updating-and-rolling-back).

## First start

The first start brings services up in stages (Authentik and the databases first, then the apps) and waits for each stage to be healthy, with timeouts scaled up on slow hardware
such as a Raspberry Pi. While the images download, the installer prints progress about once a minute. At the end it runs the full self-test.

## Secrets

Generated secrets are written to `/opt/portal/.env` (mode 600). They are plain environment variables of the containers, so anyone with Docker access can read them.
The Authentik bootstrap password is removed after the first install. See [Known limitations](known-limitations.md).

## Code layout

| Path | What |
|---|---|
| `portal-setup`, `portal-ctl` | thin shell wrappers: check the required programs (`kit/deps.sh`), then run the Python modules |
| `kit/deps.sh` | the dependency check and the consent-based installer |
| `kit/catalog.py` | **one entry per app**: architectures, RAM estimate, connection type, default reach, suggested groups, compose service |
| `kit/versions.py` | every image version, in one place |
| `kit/wizard.py` | the questions and the summary screen |
| `kit/ui.py` | whiptail and plain-terminal prompts |
| `kit/groups.py` | the user-defined groups and how they map to apps |
| `kit/render.py` | generates the Compose file, the Caddyfile and the Authentik blueprints, and pre-configures the media apps |
| `kit/install.py` | first start, Authentik, SSO wiring, leak test, backup script |
| `kit/ctl.py` | the `portal-ctl` commands |
| `kit/checks.py` | the self-test behind `portal-ctl test` |
| `kit/sheet.py` | the emergency sheet |
| `kit/kuma.py` | Uptime Kuma monitors and notifications |
| `kit/dashboard/` | the read-only dashboard and its Docker-API proxy |
| `kit/blueprints/` | Authentik blueprints: MFA requirement, password policy, login lock, onboarding flow |
| `tests/` | see [Testing](testing.md) |

**To add an app,** add an entry to `kit/catalog.py` (and its image to `kit/versions.py`). The wizard, the renderer, the groups and the self-test pick it up from there.
