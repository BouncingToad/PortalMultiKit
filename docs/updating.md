# Updating the apps

The kit does **not** run the newest version of anything. Every image is pinned to a tested version in [`kit/versions.py`](../kit/versions.py),
and the versions your installation really runs are frozen in `/opt/portal/versions.lock.json`. This is on purpose: an automatic jump to "latest"
can change a database schema or a login flow while nobody is looking, and the kit's wiring (single sign-on, the portal gate, the self-test) is
only tested against the pinned versions. The list of apps and their pinned versions is in [Apps](apps.md).

The consequence: **updates are a deliberate step that you start.** Nothing on the running system changes by itself, not even after `git pull`.

## The normal way: take a newer kit release

```bash
cd PortalMultiKit
git pull                      # fetch the new release (changes nothing on the running system yet)
less CHANGELOG.md             # what changed, which apps moved to which version
sudo ./portal-ctl update      # apply it
sudo ./portal-ctl test        # confirm (update already runs the self-test)
```

`update` pulls the new images first (if that fails, nothing has changed), takes a backup, saves a restore point, switches the containers,
waits until they are healthy, re-wires the settings and runs the self-test. Details and the exact order: [User manual](manual.md#updating-and-rolling-back).
Docker Compose recreates only the containers whose image or settings changed.

If something is not healthy afterwards:

```bash
sudo ./portal-ctl rollback                 # previous files and images
sudo ./portal-ctl rollback --restore-db    # also the databases, if an app already migrated its schema
```

Plain `rollback` keeps your databases as they are (so nothing saved after the update is lost). An app that migrated its database to a newer schema
may refuse to start on the old one: use `--restore-db` then, and accept that data written since the update is gone. The last 5 restore points are kept.

## Update one app earlier than the kit release

When an app has a security fix and the kit has no release yet, edit the pin yourself:

1. Read the app's release notes. Look for "breaking changes" and for database migrations.
2. Check that the tag exists for your CPU: `docker manifest inspect <image>:<tag>` (the kit images are multi-arch: amd64 and arm64).
3. Change the one line in `kit/versions.py` (an entry in `IMG`, or `TAGS` for Nextcloud, Immich and Authentik).
4. `sudo ./portal-ctl update`.

Notes:

- `git pull` will report a conflict if the kit release touches the same line. Keep your change on a branch, or `git stash` before pulling and `git stash pop` afterwards.
- `update` applies **everything** in `versions.py` that differs from your lock file, not just your edit. After a `git pull` that is the whole release.
- Test it first if you can: a restore point is made automatically, but a migrated database needs `rollback --restore-db`.

## What moves and what does not

| Kind of pin | Examples | What `update` does |
|---|---|---|
| Exact version | `sonarr 4.0.20.3014-ls8`, `immich v3.4.2`, `authentik 2026.8.7` | moves to exactly the version in `versions.py` |
| Floating major tag | `caddy:2`, `postgres:16-alpine`, `redis:7-alpine`, `uptime-kuma:2`, `wg-easy:15`, `recyclarr:8`, `dozzle:v10`, `cloudflare-ddns:1` | the major stays; minor and patch releases are fetched at the next `update`. A rollback restores the exact earlier image. |
| Major-only on purpose | `nextcloud 34-apache` | Nextcloud can only be upgraded **one major version at a time**. The kit pins a major; a kit release moves it by one. Never jump several majors. |
| Never moved by the kit | PostgreSQL major version | `postgres:16` stays 16. A major upgrade of a database needs a dump and restore and is **not automated**; it is not a routine update. |

## Do not update inside the apps

The containers are rebuilt from the image on every `update`, so changes made by an app's own updater are lost, and they may break the wiring the kit expects.
Do **not** use the Nextcloud web updater, an app's "update available" button, or `docker pull` plus `docker compose up` by hand.
Use `portal-ctl update` and `portal-ctl rollback`.

## See what runs and what is newer: Arcane

With the **Arcane** app (Docker manager, `docker.<your domain>`, admins only, portal login) you see every container with the image tag that runs and, where one
exists, the newer version. The dashboard shows the running version per app too and links to Arcane.

- **Installed** is what Docker runs right now (it matches `versions.lock.json`).
- **Newer** is what the registry offers. It is a hint, not a recommendation: the kit's wiring is only tested against the pinned versions, and Arcane stays inside the same major version. For databases and for Nextcloud, which moves one major at a time, read the app's notes first.
- It is read-only by default: no button can start, stop or replace a container, so nothing bypasses the backup and restore point of `portal-ctl update`. To act on a hint use [Update one app earlier than the kit release](#update-one-app-earlier-than-the-kit-release) above, or wait for the next kit release.
- Arcane's own automatic updates stay off (the kit sets `updater=false` on every service).

`opts.arcane.manage: true` in `answers.json` (then `portal-setup --answers answers.json --yes`) switches the proxy to read-write. Everyone who may sign in to Arcane then has root on the server: only do it if you accept that, and still update with `portal-ctl update`.

## Staying informed

The kit does not watch upstream releases for you (apart from the hints in Arcane). A pinned version also means you will not get a security fix by waiting. Suggested routine:

- Watch the **Releases** page of this repository (GitHub: Watch > Custom > Releases). A kit release means: tested versions are available.
- For apps that face the internet (Nextcloud, Immich, Paperless-ngx, Vaultwarden, Authentik), also watch their own security announcements; see the links in [Apps](apps.md).
- Update at a quiet time. Expect a few minutes of downtime per update, longer on slow hardware or when an app migrates its database.
- After the update: `sudo ./portal-ctl test --deep` runs a real backup and the home-network lock test.

## For maintainers: how a kit release moves the versions

1. Pick the new tags. Verify each with `docker manifest inspect` (amd64 and arm64 must both be there). Do not use `latest`.
2. Change `kit/versions.py` and update the "verified on" date in its docstring.
3. Regenerate the app list: `PYTHONPATH=. python3 tests/gen_apps_doc.py` (CI fails if `docs/apps.md` is stale).
4. Run the test suites ([Testing](testing.md)), and test an update **and** a rollback on a real machine with real data, not only the render tests.
5. Add the moved versions to `CHANGELOG.md`, tag and publish a release.
