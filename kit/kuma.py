"""Uptime Kuma: the installer fills it with monitors (and, if wished, one notification channel), so the status page is useful from day one.

Kuma has no REST API, only a socket.io API. A throw-away python container (on the portal network) does the work; nothing is installed on the host.
The Kuma admin account ('admin', password KUMA_PASS in .env) is created by the same script when Kuma is still unconfigured. Every run is repeatable:
monitors and notifications that exist (by name) are left alone.

Wizard answers:  A["opts"]["kuma"] = {"monitors": "all"|"custom"|"none", "apps": [...], "notify": "none"|"ntfy"|"discord"|"telegram", + channel settings}
"""
import json

from .catalog import APPS
from .ui import t
from .versions import IMG

IMAGE = IMG["python"]
NOTIFY = ("none", "ntfy", "discord", "telegram")
NOTIFY_FIELDS = {"ntfy": ("ntfy_url", "ntfy_topic"), "discord": ("discord_webhook",), "telegram": ("tg_token", "tg_chat")}


def monitor_targets(A, ctx):
    """[(name, kind, target)] for the chosen apps. kind: http (container-internal URL, no login in the way) or port."""
    k = A.get("opts", {}).get("kuma", {})
    mode = k.get("monitors", "all")
    if mode == "none":
        return []
    chosen = [a for a in A["apps"] if mode == "all" or a in k.get("apps", [])]
    out = [("Portal (Authentik)", "http", "http://authentik-server:9000/-/health/ready/")]
    for a in chosen:
        app = APPS[a]
        if a == "kuma":
            continue
        if a == "plex":
            out.append((app["name"], "http", f"http://{A['lan_ip']}:32400/identity"))
        elif a == "timemachine":
            out.append(("Time Machine (SMB)", "port", f"{A['lan_ip']}:445"))
        elif a == "wg-easy":
            continue            # UDP: not checkable the Kuma way; the dashboard shows the container
        elif app["integ"] == "gate" and app.get("upstream") and not app["upstream"].startswith("host."):
            # Behind the gate Authentik answers 302 for every request without a session, so a monitor through Caddy stays green while the app is dead.
            # Watch the container itself on the portal network instead (the gate itself is watched by "Portal (Authentik)" and portal-ctl test).
            q = A.get("opts", {}).get("qbittorrent", {})
            if a == "qbittorrent" and q.get("vpn", "gluetun") == "gluetun" and not (q.get("provider") or q.get("extra_env")):
                continue          # off by design until a VPN provider is set
            path = {"pihole": "/admin/"}.get(a, "/")          # Pi-hole answers 404 on "/"
            out.append((app["name"], "http", f"http://{app['upstream']}{path}"))
        elif app["host"]:
            # Watch what a person gets: the real address through Caddy (name, certificate, gate). Containers resolve every name to Caddy, except the
            # public names behind a Cloudflare tunnel: there the plain-HTTP site is asked with the right Host header.
            if A["access"] == "cloudflare" and ctx.public(a):
                out.append((app["name"], "http", f"http://caddy:80/|{ctx.fqdn(a)}"))
            else:
                out.append((app["name"], "http", f"https://{ctx.fqdn(a)}/"))
    if any(d in chosen for d in ("pihole", "technitium")):
        out.append(("DNS (Port 53)", "port", f"{A['lan_ip']}:53"))
    return out


PY = r'''
import json, os, sys, time
import socketio
cfg = json.load(open("/cfg.json"))
sio = socketio.Client(reconnection=False)
lst = {"monitors": None, "notifications": None}
sio.on("monitorList", lambda d: lst.__setitem__("monitors", d))
sio.on("notificationList", lambda d: lst.__setitem__("notifications", d))
hb = {}
sio.on("heartbeatList", lambda mid, data, *a: hb.__setitem__(int(mid), data[-1]["status"] if data else None))
def call(ev, *a, timeout=40):
    box = {}
    sio.emit(ev, a, callback=lambda r: box.setdefault("r", r))
    end = time.time() + timeout
    while "r" not in box and time.time() < end:
        time.sleep(0.1)
    return box.get("r") or {"ok": False, "msg": "no answer to " + ev}
out = {"ok": False}
for i in range(30):
    try:
        sio.connect(cfg["url"], transports=["websocket"], wait_timeout=10); break
    except Exception:
        time.sleep(5)
else:
    print("RESULT " + json.dumps({"ok": False, "error": "cannot connect"})); sys.exit(0)
need = call("needSetup") if False else None
time.sleep(1)
r = call("login", {"username": "admin", "password": cfg["pass"], "token": ""})
if not r.get("ok"):
    s = call("setup", "admin", cfg["pass"])
    if s.get("ok"):
        r = call("login", {"username": "admin", "password": cfg["pass"], "token": ""})
if not r.get("ok"):
    print("RESULT " + json.dumps({"ok": False, "error": "login: " + str(r.get("msg"))[:100]})); sys.exit(0)
time.sleep(3)
mons = {m["name"]: m for m in (lst["monitors"] or {}).values()}
notes = {n["name"]: n for n in (lst["notifications"] or [])} if isinstance(lst["notifications"], list) else {}
if cfg.get("check"):
    down = sorted(m["name"] for i, m in ((int(i), m) for i, m in (lst["monitors"] or {}).items()) if hb.get(i) == 0)
    print("RESULT " + json.dumps({"ok": True, "monitors": sorted(mons), "notifications": sorted(notes), "down": down, "seen": len(hb)})); sys.exit(0)
nid = None
n = cfg.get("notify")
if n:
    if n["name"] in notes:
        nid = notes[n["name"]]["id"]
    else:
        body = dict(n["config"], name=n["name"], type=n["type"], isDefault=True, applyExisting=True)
        r = call("addNotification", body, None)
        nid = r.get("id") if r.get("ok") else None
        out["notify_error"] = None if r.get("ok") else str(r.get("msg"))[:100]
added, skipped, failed, fixed = [], [], [], []
for m in cfg["monitors"]:
    if m["name"] in mons:
        old = mons[m["name"]]
        url, _, host = m["target"].partition("|")
        if m["kind"] == "http" and old.get("type") == "http" and old.get("url") != url:
            e = dict(old, url=url, headers=(json.dumps({"Host": host}) if host else None))
            r = call("editMonitor", e)
            (fixed if r.get("ok") else failed).append(m["name"] if r.get("ok") else m["name"] + ": edit " + str(r.get("msg"))[:80])
        else:
            skipped.append(m["name"])
        continue
    base = {"name": m["name"], "interval": 60, "retryInterval": 60, "resendInterval": 0, "maxretries": 2, "upsideDown": False, "active": True,
            "notificationIDList": ({str(nid): True} if nid else {}), "accepted_statuscodes": ["200-299", "300-399", "401", "403"], "ignoreTls": True,
            "maxredirects": 5, "method": "GET", "timeout": 30, "expiryNotification": False, "dns_resolve_type": "A", "dns_resolve_server": "1.1.1.1",
            "kafkaProducerBrokers": [], "kafkaProducerSaslOptions": {"mechanism": "None"}, "rabbitmqNodes": [], "conditions": []}
    if m["kind"] == "push":
        base.update(type="push", pushToken=m["target"], interval=90000, retryInterval=3600, maxretries=0)
    elif m["kind"] == "http":
        url, _, host = m["target"].partition("|")
        base.update(type="http", url=url)
        if host:
            base["headers"] = json.dumps({"Host": host})
    else:
        h, p = m["target"].rsplit(":", 1)
        base.update(type="port", hostname=h, port=int(p))
    r = call("add", base)
    (added if r.get("ok") else failed).append(m["name"] if r.get("ok") else m["name"] + ": " + str(r.get("msg"))[:80])
out.update(ok=True, added=added, skipped=skipped, failed=failed, fixed=fixed, notification=bool(nid))
print("RESULT " + json.dumps(out))
'''


def _run(cfg, env_pass):
    """Config (with the Kuma password and webhook secrets) goes in a 0600 temp file mounted into the container, never on a command line."""
    import os
    import tempfile
    from . import install
    cfg = dict(cfg)
    cfg["pass"] = env_pass
    fd, path = tempfile.mkstemp(prefix="kuma-cfg-")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(cfg, f)
        cmd = ["docker", "run", "--rm", "-i", "--network", "portal_portal", "-v", f"{path}:/cfg.json:ro", IMAGE, "sh", "-c",
               "pip install -q --disable-pip-version-check 'python-socketio[client]==5.19.0' >/dev/null 2>&1 && python3 -"]
        out = install.run(cmd, inp=PY, check=False, timeout=900)
    finally:
        os.remove(path)
    for l in out.splitlines():
        if l.startswith("RESULT "):
            return json.loads(l[7:])
    return {"ok": False, "error": out[-200:]}


def notify_cfg(k):
    n = k.get("notify", "none")
    if n == "ntfy":
        return {"type": "ntfy", "name": "Portal ntfy", "config": {"ntfyserverurl": k.get("ntfy_url", "https://ntfy.sh"), "ntfytopic": k.get("ntfy_topic", ""),
                                                                    "ntfyPriority": 4, "ntfyAuthenticationMethod": "none"}}
    if n == "discord":
        return {"type": "discord", "name": "Portal Discord", "config": {"discordWebhookUrl": k.get("discord_webhook", ""), "discordUsername": "Portal"}}
    if n == "telegram":
        return {"type": "telegram", "name": "Portal Telegram", "config": {"telegramBotToken": k.get("tg_token", ""), "telegramChatID": k.get("tg_chat", "")}}
    return None


def all_targets(A, ctx, env):
    """The app monitors plus a push monitor the nightly backup reports to (no report for a day = alarm)."""
    out = monitor_targets(A, ctx)
    if out and A.get("backup", {}).get("enabled") and env.get("KUMA_PUSH_TOKEN"):
        out.append((t("Backup (nächtlich)", "Backup (nightly)"), "push", env["KUMA_PUSH_TOKEN"]))
    return out


def setup(A, ctx, env, log, REPORT):
    k = A.get("opts", {}).get("kuma", {})
    targets = all_targets(A, ctx, env)
    if not targets:
        log(t("Uptime Kuma: keine Monitore gewählt", "Uptime Kuma: no monitors chosen"))
        return
    log(t("Uptime Kuma: Monitore und Benachrichtigung anlegen", "Uptime Kuma: creating monitors and notification"), "== ")
    r = _run({"url": "http://kuma:3001", "monitors": [{"name": n, "kind": kd, "target": tg} for n, kd, tg in targets], "notify": notify_cfg(k)}, env["KUMA_PASS"])
    if not r.get("ok"):
        log(f"Kuma: {r.get('error')}", "!! ")
        REPORT.append(("todo", t("Uptime Kuma konnte nicht automatisch eingerichtet werden (Kuma-Anmeldung 'admin' mit KUMA_PASS aus .env, sonst selbst Monitore anlegen).",
                                 "Uptime Kuma could not be set up automatically (Kuma login 'admin' with KUMA_PASS from .env, otherwise add monitors yourself).")))
        return
    log(t(f"Kuma: {len(r['added'])} Monitore angelegt, {len(r['skipped'])} vorhanden, {len(r['failed'])} fehlgeschlagen; Benachrichtigung: {r['notification']}",
          f"Kuma: {len(r['added'])} monitors added, {len(r['skipped'])} existed, {len(r['failed'])} failed; notification: {r['notification']}")
        + (f"; {len(r.get('fixed', []))} " + t("Adressen korrigiert", "addresses corrected") if r.get("fixed") else ""),
        "!! " if r["failed"] else "  ")
    for f in r["failed"]:
        log("Kuma: " + f, "!! ")
    if r["failed"]:
        REPORT.append(("todo", "Uptime Kuma: " + t("Monitore nicht angelegt: ", "monitors not created: ") + ", ".join(r["failed"])))
    if r.get("notify_error"):
        log("Kuma: notification: " + r["notify_error"], "!! ")
    REPORT.append(("todo", t("Uptime Kuma: eigene Anmeldung zusätzlich zum Portal: Benutzer 'admin', Passwort KUMA_PASS (portal-ctl secrets). "
                             f"{len(targets)} Monitore sind angelegt" + ("; Benachrichtigungskanal ist eingerichtet." if r["notification"] else "; KEIN Benachrichtigungskanal: in Kuma unter Einstellungen > Benachrichtigungen einen anlegen, sonst merkst du Ausfälle nur beim Hinsehen."),
                             "Uptime Kuma: its own login on top of the portal: user 'admin', password KUMA_PASS (portal-ctl secrets). "
                             f"{len(targets)} monitors are set up" + ("; notification channel is set up." if r["notification"] else "; NO notification channel: add one in Kuma under Settings > Notifications, otherwise you only notice outages when you look."))))


def check(A, ctx, env, PASS, WARN, FAIL, INFO):
    g = "kuma"
    targets = all_targets(A, ctx, env)
    if not targets:
        INFO(g, t("Keine Monitore gewählt", "No monitors chosen"))
        return
    r = _run({"url": "http://kuma:3001", "check": True}, env.get("KUMA_PASS", ""))
    if not r.get("ok"):
        WARN(g, t("Kuma-Anmeldung mit KUMA_PASS nicht möglich (Passwort geändert?); Monitore nicht prüfbar", "Kuma login with KUMA_PASS not possible (password changed?); monitors not checkable"), r.get("error", ""))
        return
    miss = [n for n, _, _ in targets if n not in r["monitors"]]
    (FAIL if miss else PASS)(g, t("Alle gewählten Monitore vorhanden", "All chosen monitors exist"), ", ".join(miss) if miss else str(len(targets)))
    (FAIL if r.get("down") else PASS)(g, t("Kein Monitor meldet 'down'", "No monitor reports 'down'"), ", ".join(r.get("down", [])) or t(f"{r.get('seen', 0)} mit Messwert", f"{r.get('seen', 0)} with a reading"))
    k = A.get("opts", {}).get("kuma", {})
    if notify_cfg(k):
        (PASS if notify_cfg(k)["name"] in r["notifications"] else FAIL)(g, t("Benachrichtigungskanal vorhanden", "Notification channel exists"))
    else:
        WARN(g, t("Kein Benachrichtigungskanal: Ausfälle werden nur im Browser sichtbar", "No notification channel: outages only show in the browser"))
