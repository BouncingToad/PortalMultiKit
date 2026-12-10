# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
The kit has no version numbers yet; entries are grouped by date.

## Unreleased

### Changed
- CI actions moved to `actions/checkout@v7` and `actions/setup-python@v7` (the Node.js 20 deprecation warning is gone).

### Added
- Arcane, a Docker manager with portal single sign-on (home network, admins only): it lists every container with the version that runs and the newer version that exists. Read-only by default (its Docker proxy has no write access), so updates still go through `portal-ctl update`. The version tags are watched with update labels the kit sets on each service (only when Arcane is installed; adding it recreates the containers once). The dashboard shows the running version per app and links to Arcane.
- `docs/apps.md`: the list of all 27 apps with sign-in method, reachability, RAM estimate and pinned version, generated from the catalog (`tests/gen_apps_doc.py`, checked in CI).
- `docs/updating.md`: how to update the pinned apps after installation, update a single app early, and what never moves automatically.
- Project documentation in English: README, getting started, user manual, how it works, options, recovery, known limitations, testing.
- GitHub project files: contributing guide, security policy, issue and pull request templates, CI workflow.

## 2026-12-08

### Added
- Dependency check with consent (`kit/deps.sh`): `portal-setup --check`, `portal-ctl doctor`, `--install-deps`.
- User-defined groups instead of fixed roles; a person can be in several groups. Old role-based installations are converted automatically.
- Pull progress heartbeat while images download (instead of a silent wait).
- MIT licence and neutral defaults for public use.

### Fixed
- The optional `lp`/`lpr` check in the dependency script was silently skipped.

## 2026-12-07

### Added
- Post-install self-test (`portal-ctl test [--deep]`), emergency sheet (`portal-ctl info`, `portal-ctl secrets`), break-glass recovery (`portal-ctl recover`).
- Pinned image versions with `portal-ctl update` and `portal-ctl rollback`; staged first start; reworked backup.
- Technitium DNS with single sign-on, K7 media server, dashboard, home-network lock before the gate, Uptime Kuma setup.

### Fixed
- Wizard crash in the app-settings step; Immich ML URL; registry mirror fallback on pull rate limits; a race in the Authentik blueprint status on slow hardware.
