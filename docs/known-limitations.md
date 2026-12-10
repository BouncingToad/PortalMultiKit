# Known limitations

An honest list of what the kit does not do and what has not been proven. "Tested" means run on a real machine, not only read in the code.

## By design

- **Backups are unencrypted and on the same machine.** They contain `/opt/portal/.env` (every secret) and the private key of the internal CA.
  An encrypted, off-site copy is yours to set up (restic, borg ...). The wizard and the report say so.
- **Whoever is root on the server has access to everything.** There is deliberately no web back door: the default Authentik account `akadmin` is disabled.
- **Media apps ship with no indexers or sources.** You enter your own, and you are responsible for what you download (see the legal note in the README).
- **Time Machine has no Bonjour discovery.** Macs connect once through Finder > Go > Connect to Server (`smb://<server-ip>/`).

## Behaviour to know about

- **Caddy listens only on the LAN IPv4 address and loopback.** IPv6-only clients, a second network interface (a second LAN, Tailscale on the host) and a changed DHCP address
  don't reach the portal. If the configured LAN IP is wrong, Caddy doesn't start. Reserve the server's address in your router.
- **The *arr apps live on their own `media` network.** A custom integration between an *arr app and something on the `portal` network (a notification to Nextcloud, a webhook into Mealie) won't work out of the box.
- **`apply` doesn't reset Technitium settings and doesn't re-enable deactivated Authentik users.** Fix DNS forwarders in Technitium itself.
- **Backup folders are per run** (`YYYY-MM-DD_HHMMSS`), and retention counts days, so many `test --deep` runs in one day leave many folders until `keep_days` has passed.
- **`recover` refuses `akadmin` and deactivated accounts** (use `--reactivate` for the latter) and clears only the lock entries of that user name. The IP lock sums all names tried from one address, so a person may stay locked for up to an hour if someone else on the same network also failed.
- **Raspberry Pi kernels may lack memory cgroups.** Then the memory limits of the large apps do nothing (the installer warns). Fix: `cgroup_enable=memory cgroup_memory=1` in `/boot/firmware/cmdline.txt`, then reboot.
- **Memory ceilings may be too tight for large jobs:** Immich recognition on a big library, OCR of very large PDFs. The result is an out-of-memory-killed job, visible only in the logs.

## Security items open on purpose or only partly closed

- No image digest pinning (`image@sha256:`). Rollback re-tags exact image ids, but a re-pushed tag is pulled as it is on `update`.
- Arcane (Docker manager) sees every container, image and network, and its sign-in is the portal (members of `portal-admins` become Arcane admins). Its Docker proxy has no write access by default. With `opts.arcane.manage` set to `true` in `answers.json` anyone who can sign in there can start, stop and replace containers, which is root on the server: leave it off unless you need it. An update started from Arcane would also bypass the backup and restore point of `portal-ctl update`.
- Arcane lists a newer version only for images with a complete `x.y.z` tag (most of them). Floating tags (`caddy:2`, `postgres:16`) and `nextcloud 34-apache` show "update available" when the image behind the tag changed. A rebuild of the same app version (a higher `-lsNN` number) is not listed; it arrives with the next kit release. Arcane v3 is new (3.0 was released in November 2026). The Arcane login was tested in a Docker test stack and in a full installation in a VM (amd64, 8 GB, fresh install and later adding Arcane to a running install, with Caddy and the internal CA, second factor required); not tested on arm64.
- Dozzle can read every container's details and logs (including environment variables) through its proxy; only start, stop and exec are blocked. It is admin-only and on the home network only.
- The dashboard's Docker proxy runs as root with the Docker socket (read-only file system, no capabilities, internal network only). A bug in its allow-list would expose the socket API to the dashboard container.
- The Uptime Kuma helper installs `python-socketio` from PyPI on every run (version pinned, no hash check) with the Kuma password mounted.
- Secrets in container environments (OIDC client secrets, database passwords, the Cloudflare tunnel token) are plain environment variables, visible through `docker inspect` to anyone with Docker access.
- The LAN-only gate depends on Caddy not being published on `0.0.0.0` or `::`. `portal-ctl test` checks this for Caddy and Time Machine only.

## Not tested on real systems

- A real Cloudflare Tunnel and Cloudflare's edge; Let's Encrypt in own-proxy mode with a real domain.
- A real VPN provider with gluetun (leak test against a real VPN address, the VPN watchdog after a gluetun restart); port forwarding.
- Plex (host networking, claim token), Paperless mail import, K7 setup, Seerr connected to Jellyfin or Plex.
- Time Machine with a real Mac; iOS and Mac clients for K7.
- Restoring `appdata.tgz` onto a clean host. (The archive leaves out Nextcloud's code and relies on the image to recreate it.)
- A version jump of Authentik, Nextcloud or Immich through `update` followed by `rollback --restore-db`. The update and rollback paths were exercised, but with the versions already running.
- Raspberry Pi 5, SSD boot, 4 GB models; Debian 12 and Ubuntu 22.04; a host that already runs other services on ports 80, 443 or 53.
- Real single sign-on logins in a browser for every app after a fresh install (the OIDC flows are tested by script).

## Process

- The tests under `tests/` cover the wizard logic, groups, identity-change guard, dependency check and the OIDC flows. There is no automated test yet for `update`, `rollback`, backup and restore or the hardening checks; those were drilled by hand.
- Only one x86 virtual machine and one Raspberry Pi 4B were used as regression targets. See [Testing](testing.md).

If you hit one of these and have a fix, see [CONTRIBUTING.md](../CONTRIBUTING.md).
