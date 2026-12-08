# Logic test of the Kuma wizard step and the monitor list (no system access).  PYTHONPATH=. python3 tests/kuma_wizard_test.py
import os, sys, tempfile
os.environ["PORTAL_STACK"] = tempfile.mkdtemp()
from kit import ui, wizard, kuma
from kit.render import Ctx
ui.set_lang("en")
res = []
def check(n, ok): res.append(ok); print(("PASS " if ok else "FAIL ") + n)
def run(mon, notify, extra=None, apps=None):
    A = {"apps": ["kuma", "nextcloud", "sonarr", "pihole", "timemachine", "plex", "wg-easy"], "opts": {}}
    ui.choose = lambda text, options, default=None: mon if "set up" in text else notify
    ui.choose_many = lambda text, options, selected: apps or ["sonarr"]
    vals = iter(extra or [])
    ui.ask = lambda text, default="", secret=False, validate=None: next(vals)
    wizard.step_kuma(A)
    return A["opts"]["kuma"]
k = run("all", "none"); check("all/none", k == {"monitors": "all", "notify": "none"})
k = run("custom", "discord", ["https://discord.com/api/webhooks/x/y"], ["nextcloud"]); check("custom + discord", k["apps"] == ["nextcloud"] and k["discord_webhook"].startswith("https://"))
k = run("all", "ntfy", ["https://ntfy.sh", "portal-abc"]); check("ntfy", k["ntfy_topic"] == "portal-abc")
k = run("all", "telegram", ["123:tok", "42"]); check("telegram", k["tg_chat"] == "42")
k = run("none", "ntfy"); check("none resets the notification", k["notify"] == "none")
for acc, pub in (("lan", {}), ("cloudflare", {"nextcloud": "public"})):
    A = {"apps": ["kuma", "nextcloud", "sonarr", "pihole", "timemachine", "plex", "wg-easy", "qbittorrent"], "access": acc, "domain": "x.example", "portal_host": "portal", "hosts": {},
         "lan_ip": "10.0.0.5", "lan_subnet": "10.0.0.0/24", "tz": "UTC", "exposure": pub, "opts": {"kuma": {"monitors": "all"}},
         "paths": {"appdata": "/a", "files": "/f", "data": "/d", "backup": "/b"}}
    T = {n: (kd, tg) for n, kd, tg in kuma.monitor_targets(A, Ctx(A, "/opt/portal", (0, 0)))}
    check(f"{acc}: portal, DNS port, Time Machine port, Plex by LAN ip", "Portal (Authentik)" in T and T["DNS (Port 53)"] == ("port", "10.0.0.5:53") and T["Time Machine (SMB)"][1] == "10.0.0.5:445" and "32400" in T["Plex"][1])
    check(f"{acc}: no UDP monitor for wg-easy, none for Kuma itself", not any("wg" in n.lower() or n == "Uptime Kuma" for n in T))
    nc = T["Nextcloud"][1]
    check(f"{acc}: Nextcloud monitored the way it is reached", (nc == "http://caddy:80/|cloud.x.example") if acc == "cloudflare" else nc == "https://cloud.x.example/")
print("SUMMARY %d/%d passed" % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
