# User manual

For installation, start with [Getting started](getting-started.md). This manual covers everyday operation. Every choice the wizard offers is explained in [Options explained](OPTIONS.md).

- [Concepts in two minutes](#concepts-in-two-minutes)
- [Command reference](#command-reference)
- [Everyday tasks](#everyday-tasks)
- [Updating and rolling back](#updating-and-rolling-back)
- [Backups and restoring](#backups-and-restoring)
- [Where things are](#where-things-are)
- [Troubleshooting](#troubleshooting)

## Concepts in two minutes

- **The portal** is Authentik. People sign in once and see tiles for their apps.
- **Admins** see every app and manage the portal. Everyone else sees the apps of their **groups**.
- **Single sign-on (SSO):** the app lets the portal handle the login. **Gate:** Caddy asks the portal before every request. **Tile:** the app keeps its own accounts.
- **Your answers are the source of truth.** They live in `/opt/portal/answers.json`. The kit renders the Docker Compose file, the Caddyfile and the Authentik blueprints from them.
  Don't edit the generated files by hand; change the answers instead and re-apply.

## Command reference

Run everything as root, in the kit folder.

### `portal-setup`

| Command | What it does |
|---|---|
| `sudo ./portal-setup` | the guided installation |
| `sudo ./portal-setup --check` | only checks the required programs; exit 0 = all there, 1 = something missing |
| `sudo ./portal-setup --edit` | opens the summary of your saved answers; change anything, then apply |
| `sudo ./portal-setup --answers file.json --yes` | unattended: take the answers from a file, ask nothing, install |
| `sudo ./portal-setup --install-deps` | with `--answers ... --yes`: allow installing missing programs without asking |
| `sudo ./portal-setup --render-only` | write the files but start nothing |

### `portal-ctl`

| Command | What it does |
|---|---|
| `status` | containers and their state |
| `info` | addresses, paths and the commands you need, with your real names (no secrets) |
| `secrets [--encrypt FILE \| --html FILE \| --print \| --save FILE \| --reveal]` | the emergency sheet **with** passwords; masked on screen unless `--reveal` |
| `test [--deep]` | checks that the settings really took effect; `--deep` also runs a real backup and tests the home-network lock |
| `link <user> [minutes]` | one-time setup link for a person (password and second factor); removes nothing |
| `recover <user> [minutes]` | break-glass: removes all second factors of a person, clears their login lock, prints a one-time link. See [Recovery](RECOVERY.md) |
| `apply` | re-render from the answers and apply (after `portal-setup --edit`) |
| `update` | take the versions of this kit release: pull first, backup, restore point, switch, wait, re-wire, test |
| `rollback [TIMESTAMP] [--restore-db]` | go back to the state before an update; `--restore-db` also restores the databases |
| `backup` | run the backup now |
| `vpn` | enter or change the VPN provider for qBittorrent, then start the gate |
| `tunnel` | enter the Cloudflare Tunnel token and start the tunnel |
| `leaktest` | compare the IP qBittorrent uses with your home IP |
| `kuma` | (re)create the Uptime Kuma monitors and notification channel chosen in the wizard |
| `doctor` | check the required programs (same as `portal-setup --check`) |

## Everyday tasks

### Add a person

`sudo ./portal-setup --edit` > **People** > add the person, tick Admin if needed, pick their groups > **Install** (it applies the change).
Then send them their link: `sudo ./portal-ctl link <username>`.

### Change who sees which app

`sudo ./portal-setup --edit` > **Groups**. Rename a group, change its apps, delete it, or add your own. A person can be in several groups.
Admin-only apps (the *arr apps, qBittorrent, the DNS and VPN consoles, Dozzle, Arcane, Uptime Kuma, the dashboard) can't be given to groups on purpose.
`portal-ctl test` confirms every person is in exactly their groups and every app is permitted for exactly the right ones.

### Add or remove an app

`sudo ./portal-setup --edit` > **Apps**. A removed app's containers stop; its data under `/srv/portal` stays on disk until you delete it yourself.

### Someone lost their phone or key

`sudo ./portal-ctl recover <username>`, then give them the printed link. Details: [Recovery](RECOVERY.md).

### Check that everything works

`sudo ./portal-ctl test` (add `--deep` for a real backup run and a test of the home-network lock). It reports PASS, WARN, FAIL or INFO (INFO means a manual step).
The report is saved in `/opt/portal/test-report.txt`. Run it after every change.

### Move or rename (domain, access mode, sub-names)

This is not a harmless change: passkeys are bound to the old domain, every device and app must sign in again, and bookmarks break.
`portal-setup --edit` and `portal-ctl apply` warn clearly (the default answer is No), take a backup first, and re-align what can be corrected.
Unattended runs need `"accept_identity_change": true` in the answers file.

## Updating and rolling back

**No image runs on `latest`.** All versions are pinned in `kit/versions.py`, and the versions actually installed are frozen in
`/opt/portal/versions.lock.json`. Pulling a newer copy of the kit with `git pull` changes nothing on the running system, and neither does `apply`.
Only `portal-ctl update` moves versions.

```bash
cd PortalMultiKit
git pull
sudo ./portal-ctl update
```

`update` works in this order, and stops early without changing anything if the first step fails:

1. pull the new images (if this fails, nothing changes),
2. take a backup,
3. save a **restore point** (compose file, Caddyfile, versions and the exact image ids; the last 5 are kept),
4. switch the containers over and wait until everything is healthy (longer on slow hardware),
5. re-wire all settings and run the self-test.

If something is not healthy afterwards:

```bash
sudo ./portal-ctl rollback                 # back to the previous files and images
sudo ./portal-ctl rollback --restore-db    # also restore the databases (use this if an app migrated its database)
```

Plain `rollback` does **not** roll back databases, because that would throw away anything saved since the update.
After an app has migrated its database to a newer schema, the old version may not start on it. In that case use `--restore-db`.

## Backups and restoring

The installer sets up a **daily backup** (default 03:30, kept for 14 days; both can be changed in the wizard). A cron job runs `/usr/local/sbin/portal-backup` and writes to
`/srv/portal/backup/<date>_<time>/`. It holds database dumps and the app settings, not your photos or media. Those belong on a second disk and, additionally, off-site.

**The backup is stored unencrypted on the same machine and contains `/opt/portal/.env` (every secret) and the private key of the internal certificate authority.**
Copy it somewhere safe yourself, encrypted, for example with [restic](https://restic.net) or [borg](https://www.borgbackup.org). The kit deliberately does not do this for you.

Restore a database dump:

```bash
docker exec -i <database-container> pg_restore -U <user> -d <database> --clean < file.dump
```

`portal-ctl info` prints the restore steps for every database with your real container names. Run `sudo ./portal-ctl backup` for an extra backup before risky changes.

## Where things are

| Path | What |
|---|---|
| `/opt/portal/answers.json` | your answers (mode 600) |
| `/opt/portal/.env` | every generated secret (mode 600). **Copy it into a password manager** |
| `/opt/portal/compose.yaml`, `Caddyfile`, `blueprints/` | generated; do not edit by hand |
| `/opt/portal/REPORT.txt` | addresses, setup links and the remaining manual steps |
| `/opt/portal/test-report.txt` | result of the last `portal-ctl test` |
| `/opt/portal/versions.lock.json` | the versions that are installed |
| `/opt/portal/ca/root.crt` | root certificate of the internal CA (home-network mode) |
| `/opt/portal/recover.log` | every use of `portal-ctl recover`, with time and user |
| `/srv/portal/appdata` | databases and settings (put this on an SSD) |
| `/srv/portal/files` | Nextcloud, Immich, Paperless-ngx, Time Machine |
| `/srv/portal/data` | media: `torrents/` and `media/` |
| `/srv/portal/backup` | the daily dumps |
| `/usr/local/sbin/portal-backup`, `/etc/cron.d/portal-backup` | the backup script and its schedule |

The storage folders under `/srv/portal` can be moved to other disks in the wizard's network step.

## Troubleshooting

| Symptom | What to check |
|---|---|
| A device can't find `portal.home.local` | The device must use the server's DNS service. Check the router's DNS setting. With `home.local`, some Linux desktops and older Android versions use only mDNS; switch to `home.arpa` with `portal-setup --edit`. On the VPN, set the server's DNS as the VPN's DNS. |
| Browser warns about the certificate | Home-network mode: install `/opt/portal/ca/root.crt` on that device ([how-to](OPTIONS.md#8-installing-the-root-certificate-home-network-mode-only)). |
| Caddy doesn't start ("cannot assign requested address") | The LAN IP in your answers is not the server's address any more. Reserve the address in your router and fix it with `portal-setup --edit`. |
| IPv6-only clients or a second network can't reach the portal | Caddy listens on the LAN IPv4 address and loopback only. See [Known limitations](known-limitations.md). |
| Signed out too many times | The login lock holds your IP for a while. `portal-ctl recover <user>` clears it for that person. |
| A container is unhealthy after an update | `portal-ctl rollback`, or `rollback --restore-db` if a database was migrated. Then read `docker logs <container>`. |
| qBittorrent won't start | Without a VPN provider, gluetun and qBittorrent stay off on purpose. Run `portal-ctl vpn`. If `leaktest` shows the home IP, qBittorrent is stopped for your protection. |
| Mac can't find the Time Machine share | It isn't announced by Bonjour. In Finder: Go > Connect to Server > `smb://<server-ip>/`, user `timemachine`. |
| Something looks wrong but nothing says what | `sudo ./portal-ctl test --deep` and read `/opt/portal/test-report.txt`. |
