# Locked out? Break-glass access

## When do I need this?

- The phone with the authenticator app is lost or broken, or the passkey/security key is gone.
- Too many wrong attempts: the login lock is holding your IP address.
- The only admin is locked out (no other admin can help).
- After a change of domain or access mode (passkeys only work for the old domain).

## The command

On the server, as root, in the kit folder:

```bash
sudo ./portal-ctl recover <username>          # link valid for 60 minutes
sudo ./portal-ctl recover <username> 15       # or 15 minutes
```

What it does:

1. removes **all** second factors of that person (authenticator app, passkeys/security keys, recovery codes),
2. clears the login lock of this person (not anyone else's, and not an attacker's),
3. a **deactivated** account (for example someone who left) is re-enabled only with `--reactivate`; `akadmin` can never be recovered,
4. prints a **one-time link**: set a new password and, if the second factor is required, enrol a new one.

Every call is logged with time and user in `/opt/portal/recover.log`. The protection is access to the server: whoever is root on the
server needs no login. So the server must not fall into the wrong hands, and the link belongs in a private channel (Signal), not in an
e-mail or a group chat.

If other people on the same network also failed to sign in, the IP lock (which counts all names tried from one address) may keep the
person locked for up to an hour.

## The link expired or was used

Run `portal-ctl recover <username>` or `portal-ctl link <username>` again (the latter removes no factors).

## All admins locked out and the server unreachable?

Then only access to the server itself helps (SSH, or keyboard and screen). The default account `akadmin` is **disabled on purpose**;
there is no back door through the web interface. Make access to the server (an SSH key, notes in the emergency sheet from `portal-ctl secrets`)
part of your emergency plan.

## After the emergency

- Enrol the new device as the second factor **and**, if possible, two different ones: an authenticator app plus a passkey.
- Keep the authenticator app's backup export or recovery codes.
- Run `portal-ctl secrets --encrypt sheet.enc` and store the sheet away from the server.
