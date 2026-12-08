# Security policy

## Supported versions

Only the latest commit on `main` is supported. The kit pins every image version; apply fixes with `git pull` and `sudo ./portal-ctl update`.

## Reporting a vulnerability

**Please don't open a public issue for a security problem.**

Use GitHub's private reporting: on the repository page choose **Security > Report a vulnerability**. If that is not available to you, contact the maintainer
through their GitHub profile ([@BouncingToad](https://github.com/BouncingToad)) and ask for a private channel before sending details.

Please include what you found, how to reproduce it, the kit commit and what you think the impact is. Don't include real secrets or data from a production system.
We'll acknowledge a report as soon as we can, work on a fix, and credit you in the changelog unless you prefer otherwise.

## What is in scope

The kit's own code (`portal-setup`, `portal-ctl`, `kit/`) and the configuration it generates: the Caddyfile, the Compose file, the Authentik blueprints, the dashboard and its proxy.
Vulnerabilities in the apps themselves (Authentik, Nextcloud, Immich ...) belong to those projects.

## Known and accepted risks

Some risks are documented rather than fixed, for example the unencrypted on-host backup and secrets in container environments.
See [docs/known-limitations.md](docs/known-limitations.md) before reporting one of these.
