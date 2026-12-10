# Testing

## Automated checks that need no installation

These run anywhere with Python 3.9+ and need no Docker and no root. They are what [CI](../.github/workflows/ci.yml) runs on every push and pull request.

```bash
export PYTHONPATH=.
python3 tests/groups_test.py          # user-defined groups, rendering of the group blueprints
python3 tests/identity_test.py        # the guard for changing domain/access/names after installation
python3 tests/kuma_wizard_test.py     # the Uptime Kuma wizard step and the monitor list
python3 tests/gen_apps_doc.py --check # docs/apps.md matches the catalog
bash tests/deps_test.sh               # the dependency check, with stubbed tools in a private PATH
for mode in lan cloudflare proxy; do
  for lang in de en; do
    python3 tests/wizard_flow.py $mode $lang "$(mktemp -d)"   # the whole wizard, scripted answers, logic only
  done
done
TEST_GROUPS=custom python3 tests/wizard_flow.py lan en "$(mktemp -d)"   # add/delete groups in the wizard
TEST_OLD=1         python3 tests/wizard_flow.py lan de "$(mktemp -d)"   # migration from the old role-based answers
python3 -m py_compile kit/*.py kit/dashboard/*.py
shellcheck -S error portal-setup portal-ctl kit/deps.sh tests/*.sh
```

`wizard_flow.py` reads the machine's network interfaces, so it needs `iproute2` (the `ip` command).

## Tests that need a test installation

These run against a real, installed portal on a throw-away machine, as root, in the kit folder. Never run them against a system you care about:
some of them create users and reset passwords.

| Test | What it proves |
|---|---|
| `tests/sso_apps.py` | End-to-end single sign-on for every OIDC app: starts the login in the app, runs it through the portal and checks that the app accepts it |
| `tests/sso_technitium.py` | The Technitium and Authentik single sign-on |
| `tests/onboard.py` | A one-time link (`link` / `recover`) sets a password and, if required, a second factor |
| `tests/sheet_test.sh` | The emergency sheet lists the restore steps and leaks no secret into `info` or the masked output |
| `tests/sheet_offer.py` | The end-of-installation offer of the encrypted sheet, driven through a pseudo terminal |
| `tests/wizard_whiptail.py` | The real whiptail wizard, driven through a pseudo terminal like a person pressing keys |

On a live installation, `sudo ./portal-ctl test --deep` is the broad check: SSO keys, wiring of every app, the *arr stack, the VPN gate, library paths, DNS, backup (including a real run and reading the dumps back) and the home-network lock from a foreign address.

## What was run on real machines

The kit was tested on real systems before release. These are the runs that matter, in short:

| Date | Machine | What | Result |
|---|---|---|---|
| 2026-12-07 | x86_64 virtual machine, Ubuntu | full wizard flow (whiptail and unattended), SSO for every OIDC app, Technitium SSO, onboarding and recovery, platform review drills (update, rollback, backup, hardening) | passed after fixes found during the run |
| 2026-12-07 | Raspberry Pi 4B, 8 GB, Debian 13 (arm64) | install, update and rollback on arm64 | passed after fixes (Immich ML URL, registry mirror fallback, blueprint status race) |
| 2026-12-08 | x86_64 virtual machine, 6 GB, Ubuntu | fresh install; upgrade from the role-based version; user-defined groups; dependency check without and with `--install-deps` | passed: `portal-ctl test` 48 ok, 1 note, 0 errors |
| 2026-12-08 | Raspberry Pi 4B, 8 GB, microSD, Debian 13 (arm64) | fresh unattended install, 8 apps, 3 groups, 6 fictive people | passed: about 40 minutes (images 16.5 min); `portal-ctl test` 48 ok, 1 note, 0 errors; 20 containers, 4.2 GB RAM, 52 to 54 °C, no throttling, no OOM kill |
| 2026-12-10 | Docker test stack (portal Authentik + Arcane, kit-rendered files), amd64 | Arcane: portal login, group to admin mapping, refused user, read-only proxy (403 on stop/restart), manage mode (stop/start work), version hints | passed after one fix found by the test (the role mapping key is `roleId`); not a full install: no Caddy, no real domain, no second factor |
| 2026-12-10 | VM, 4 vCPU, 8 GB, Debian 13 (amd64), unattended fresh install, then Arcane added to the running install | `portal-ctl test` before 31 ok / after adding Arcane 33 ok, `--deep` 40 ok, 0 failed; `tests/sso_apps.py` arcane + mealie 8/8; Arcane break-glass login, read-only stop refused, update hints for 7 apps; existing containers recreated once (labels) | passed; the domain is a test name (`home.test`, internal CA), not a public one; no arm64 |

The one note in each run is the missing Uptime Kuma notification channel, which a test system doesn't have. The maintainer keeps the detailed records (commands and findings) of these runs.
What the runs did **not** cover is listed under [Known limitations](known-limitations.md#not-tested-on-real-systems).

## Reporting a failing test

Open an issue and include the output of the failing script, the kit commit (`git rev-parse --short HEAD`), the architecture (`uname -m`) and the OS. Never paste the content of `/opt/portal/.env`.
