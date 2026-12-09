# Contributing

Thanks for helping. Bug reports, test results from other hardware, documentation fixes and new apps are all welcome.

## Before you start

- **Bugs and ideas:** open an issue using the templates. Never paste `/opt/portal/.env`, `answers.json`, setup links or tokens.
- **Security problems:** do not open an issue. See [SECURITY.md](SECURITY.md).
- **Larger changes:** open an issue first so we can agree on the approach.

## Development setup

You need Python 3.9+, `bash`, `iproute2` and `shellcheck`. No Docker and no root are needed for the automated checks.

```bash
git clone https://github.com/BouncingToad/PortalMultiKit.git
cd PortalMultiKit
export PYTHONPATH=.
python3 tests/groups_test.py && python3 tests/identity_test.py && python3 tests/kuma_wizard_test.py
bash tests/deps_test.sh
python3 tests/wizard_flow.py lan en "$(mktemp -d)"
shellcheck -S error portal-setup portal-ctl kit/deps.sh tests/*.sh
```

The full list is in [docs/testing.md](docs/testing.md); CI runs the same checks. Tests that need an installed portal must only be run on a throw-away machine.

## Making a change

1. Fork the repository and create a branch from `main` (`fix/short-name` or `feature/short-name`).
2. Keep the change focused: one fix or one feature per pull request.
3. Add or update a test when behaviour changes. Run the checks above.
4. **User-visible text:** the installer is bilingual. Every prompt goes through `t("German", "English")`; supply both.
5. **Docs:** update the relevant page in `docs/` and add a line under *Unreleased* in [CHANGELOG.md](CHANGELOG.md). Documentation is written in English.
6. Open a pull request and fill in the template.

### Adding an app

Add an entry to `APPS` in `kit/catalog.py` (the module docstring explains each field) and its image to `kit/versions.py`, with a pinned tag
that exists for the architectures you list. Add the app to `META` in `tests/gen_apps_doc.py` and run it to regenerate `docs/apps.md`. Tell us in the pull request how you tested it, and on which architecture.

### Commit messages

Short imperative subject line (about 70 characters), then a blank line and the reason for the change if it isn't obvious.
Example: `Fix backup retention when two runs happen on the same day`.

### Style

- Python: standard library only (the kit must run on a bare Debian), readable over clever, comments explain *why*.
- Shell: must pass `shellcheck -S error`.
- Never log, print or commit secret values. Test scripts print counts and PASS/FAIL, not values.

## Reporting test results

Results from hardware we haven't tried (Raspberry Pi 5, SSD boot, other distributions) are very valuable. Use the *Test report* issue template: kit commit, machine, OS, apps chosen, and the result of `sudo ./portal-ctl test`.
