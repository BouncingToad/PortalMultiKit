"""The emergency sheet: everything that was chosen or generated at installation, plus the commands you will need, in one document you can
print or store safely.   portal-ctl info      addresses, paths, commands with your real names - NO secrets
                         portal-ctl secrets   the same WITH all generated passwords and keys (masked on screen unless --reveal)

  --reveal          show the secrets on the screen
  --save FILE       plain text, file mode 600
  --encrypt FILE    AES-256 encrypted with a password you type (openssl); the sheet shows how to open it
  --html FILE       printable page (open in a browser and print), file mode 600
  --print           send to a printer (lp/lpr). Note: the print spooler keeps a copy for a moment

Treat the result like the keys to the house: a password manager, or a printout in a safe place - NOT only on this server.
"""
import getpass
import html
import os
import shutil
import subprocess
import sys
import time

from . import groups, install, wizard
from .catalog import APPS
from .render import load_env, ARR_PORTS, Ctx
from .ui import t

MASK = "********"


def secrets_table(A, env, ctx):
    """[(group, label, account, value-or-None, note)]; value is looked up in .env / gluetun.env / answers."""
    S = []
    ap = A["apps"]

    def add(group, label, account, key, note="", value=None):
        v = value if value is not None else env.get(key, "")
        S.append((group, label, account, v, note))
    add("Portal (Authentik)", "Authentik SECRET KEY", "", "AK_SECRET_KEY", t("OHNE diesen Schlüssel ist ein zurückgespieltes Backup nutzlos", "WITHOUT this key a restored backup is useless"))
    add("Portal (Authentik)", t("Datenbank-Passwort", "Database password"), "authentik", "AK_PG_PASS")
    S.append(("Portal (Authentik)", t("Notfall-Zugang", "Break-glass"), "", None, t("Das Standardkonto akadmin ist abgeschaltet. Zugang zurückholen: auf dem Server  portal-ctl recover <benutzer>",
                                                                                 "The default account akadmin is disabled. Get access back: on the server  portal-ctl recover <user>")))
    if "nextcloud" in ap:
        add("Nextcloud", t("Lokales Admin-Konto (Notfall; normal Login über das Portal)", "Local admin account (emergency; normally log in via the portal)"), "ncadmin", "NC_ADMIN_PASS")
        add("Nextcloud", t("Datenbank-Passwort", "Database password"), "nextcloud", "NC_DB_PASS")
    if "immich" in ap:
        adm = groups.first_admin(A) or {"email": ""}
        add("Immich", t("Admin-Konto (Notfall)", "Admin account (emergency)"), adm["email"], "IMMICH_ADMIN_PASS")
        add("Immich", t("Datenbank-Passwort", "Database password"), "immich", "IMMICH_DB_PASS")
    if "paperless" in ap:
        add("Paperless", t("Lokales Admin-Konto (Notfall)", "Local admin account (emergency)"), "paperlessadmin", "PAPERLESS_ADMIN_PASS")
        add("Paperless", t("Datenbank-Passwort", "Database password"), "paperless", "PAPERLESS_DB_PASS")
        add("Paperless", "SECRET KEY", "", "PAPERLESS_SECRET")
    if "vaultwarden" in ap:
        add("Vaultwarden", t("Admin-Seite /admin (Token)", "Admin page /admin (token)"), "", "VW_ADMIN_TOKEN", t("Die Master-Passwörter der Benutzer kennt NUR der jeweilige Benutzer: nicht wiederherstellbar", "Users' master passwords are known ONLY to each user: not recoverable"))
    if "pihole" in ap:
        add("Pi-hole", t("Weboberfläche", "Web interface"), "", "PIHOLE_PASS")
    if "technitium" in ap:
        add("Technitium DNS", t("Lokales Admin-Konto (Notfall; normal Login über das Portal)", "Local admin account (emergency; normally log in via the portal)"), "admin", "TECH_ADMIN_PASS")
    if "qbittorrent" in ap:
        add("qBittorrent", t("Weboberfläche (aus dem Medien-Netz ohne Passwort)", "Web interface (no password from the media network)"), "admin", "QBIT_PASS")
    if "timemachine" in ap:
        add("Time Machine", t("SMB-Freigabe: Finder > Mit Server verbinden, smb://<server-ip>/", "SMB share: Finder > Connect to Server, smb://<server-ip>/"), "timemachine", "TM_PASS")
    if "kuma" in ap:
        add("Uptime Kuma", t("Eigene Anmeldung zusätzlich zum Portal", "Own login on top of the portal"), "admin", "KUMA_PASS")
    if "arcane" in ap:
        add("Arcane", t("Notfall-Konto (normal Login über das Portal)", "Emergency account (normally log in via the portal)"), "arcane", "ARCANE_ADMIN_PASS")
    if "k7" in ap:
        add("K7", t("Datenbank-Passwort", "Database password"), "k7", "K7_DB_PASS")
        add("K7", "API key hash secret", "", "K7_HASH_SECRET")
        out = install.run("docker logs k7 2>&1 | grep -o 'K7_SETUP_TOKEN=.*' | head -1", check=False).strip()
        if out:
            add("K7", t("Einrichtungs-Token (nur bis zur ersten Einrichtung nötig)", "Setup token (only needed until first setup)"), "/setup", "", "", value=out.split("=", 1)[1])
    for k in ARR_PORTS:
        if k in ap:
            add("*arr", f"{APPS[k]['name']} API-Key", "", f"{k.upper()}_API_KEY", t("für Seerr, Bazarr, Recyclarr, Handy-Apps", "for Seerr, Bazarr, Recyclarr, phone apps"))
    for k in ap:
        if APPS[k]["integ"] == "oidc":
            add("SSO (OIDC)", f"{APPS[k]['name']} client secret", f"client id: {k}", f"OIDC_SECRET_{k.upper().replace('-', '_')}",
                t("steht in Authentik UND in der App; beide müssen gleich sein", "is in Authentik AND in the app; both must match"))
    # what the OWNER typed during the installation
    g = load_env(os.path.join(install.STACK, "gluetun.env"))
    q = A.get("opts", {}).get("qbittorrent", {})
    if "qbittorrent" in ap and (q.get("provider") or g):
        S.append(("VPN (gluetun)", t("Anbieter / Art", "Provider / type"), "", f"{q.get('provider', '')} {q.get('type', '')}".strip(), ""))
        for key in ("WIREGUARD_PRIVATE_KEY", "OPENVPN_USER", "OPENVPN_PASSWORD"):
            if g.get(key):
                S.append(("VPN (gluetun)", key, "", g[key], t("von deinem VPN-Anbieter; liegt in /opt/portal/gluetun.env", "from your VPN provider; lives in /opt/portal/gluetun.env")))
    if env.get("CF_TUNNEL_TOKEN"):
        add("Cloudflare", "Tunnel token", "", "CF_TUNNEL_TOKEN", t("neu erzeugbar im Cloudflare-Dashboard", "can be re-created in the Cloudflare dashboard"))
    if env.get("DDNS_TOKEN"):
        add("DynDNS", "Token", "", "DDNS_TOKEN")
    return S


def addresses(A, ctx):
    L = [f"Portal: https://{ctx.fqdn('portal')}"]
    for k in A["apps"]:
        if APPS[k]["host"]:
            L.append(f"  {APPS[k]['name']:<22} https://{ctx.fqdn(k):<38} {'Internet' if ctx.public(k) else t('Heimnetz/VPN', 'home/VPN')}")
    return L


def commands(A, ctx):
    P, S = A["paths"], install.STACK
    kit = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    dbs = [("authentik-db", "authentik", "authentik")]
    for app, c, u, d in (("nextcloud", "nextcloud-db", "nextcloud", "nextcloud"), ("immich", "immich-db", "immich", "immich"),
                         ("paperless", "paperless-db", "paperless", "paperless"), ("k7", "k7-db", "k7", "K7")):
        if app in A["apps"]:
            dbs.append((c, u, d))
    adm = (groups.first_admin(A) or {"username": "<user>"})["username"]
    L = []
    L += [t("== Alltag (als root auf dem Server) ==", "== Day to day (as root on the server) =="),
          f"  cd {kit}",
          f"  ./portal-ctl status                    {t('Container und Zustand', 'containers and state')}",
          f"  ./portal-ctl test [--deep]             {t('prüfen, ob alle Einstellungen greifen', 'check that all settings took effect')}",
          f"  ./portal-ctl link <benutzer>           {t('neuer Einrichtungs-Link (Passwort + zweiter Faktor)', 'new set-up link (password + second factor)')}",
          f"  ./portal-ctl recover {adm:<18}{t('AUSGESPERRT: entfernt alle zweiten Faktoren, löscht die Login-Sperre, gibt einen Link', 'LOCKED OUT: removes all second factors, clears the login lock, gives a link')}",
          f"  ./portal-ctl backup                    {t('Backup jetzt', 'backup now')}",
          f"  ./portal-ctl update                    {t('Backup, dann die Versionen dieses Kit-Stands einspielen, prüfen', 'backup, then apply the versions of this kit release, check')}",
          f"  ./portal-ctl rollback [--restore-db]   {t('zurück auf den Stand vor dem letzten Update (mit Datenbanken)', 'back to the state before the last update (with databases)')}",
          f"  ./portal-ctl vpn | tunnel              {t('VPN-Anbieter bzw. Cloudflare-Token eintragen', 'enter VPN provider / Cloudflare token')}",
          f"  ./portal-ctl leaktest                  {t('qBittorrent: andere IP als zu Hause?', 'qBittorrent: different IP than home?')}",
          f"  ./portal-setup --edit                  {t('Antworten ändern, dann erneut anwenden', 'change answers, then apply again')}",
          f"  ./portal-ctl secrets --encrypt FILE    {t('dieses Blatt MIT Passwörtern verschlüsselt speichern', 'save this sheet WITH passwords, encrypted')}", ""]
    L += [t("== Docker ==", "== Docker =="),
          f"  cd {S} && docker compose ps",
          f"  docker compose -f {S}/compose.yaml --project-directory {S} logs -f --tail 100 <dienst>",
          f"  docker compose -f {S}/compose.yaml --project-directory {S} restart <dienst>",
          f"  docker exec caddy caddy reload --config /etc/caddy/Caddyfile      {t('Caddy neu laden', 'reload Caddy')}", ""]
    L += [t("== Wichtige Pfade ==", "== Important paths =="),
          f"  {S}/answers.json        {t('deine Antworten', 'your answers')}", f"  {S}/.env                {t('alle Geheimnisse (600)', 'all secrets (600)')}",
          f"  {S}/compose.yaml, Caddyfile, blueprints/   {t('erzeugt, nicht von Hand ändern', 'generated, do not edit by hand')}",
          f"  {S}/REPORT.txt, test-report.txt, install.log",
          f"  {P['appdata']}   {t('Datenbanken und Einstellungen', 'databases and settings')}", f"  {P['files']}   {t('Dateien/Fotos/Dokumente', 'files/photos/documents')}",
          f"  {P['data']}   {t('Medien und Downloads', 'media and downloads')}", f"  {P['backup']}   {t('Backups (täglich)', 'backups (daily)')}"]
    if ctx.internal_ca:
        L.append(f"  {S}/ca/root.crt        {t('Stammzertifikat: auf jedem Gerät installieren', 'root certificate: install on every device')}")
    L.append("")
    L += [t("== Backup zurückspielen (nach einem Verlust) ==", "== Restore a backup (after a loss) =="),
          t("  1. Kit + Docker auf dem (neuen) Server bereitstellen, aus dem Backup-Ordner .env, answers.json, compose.yaml nach /opt/portal kopieren.",
            "  1. Provide kit + Docker on the (new) server, copy .env, answers.json, compose.yaml from the backup folder to /opt/portal."),
          f"  2. tar -xzf {P['backup']}/<DATUM>/appdata.tgz -C {P['appdata']}",
          t("  3. Nur die Datenbanken starten:  docker compose up -d " + " ".join(c for c, _, _ in dbs), "  3. Start only the databases:  docker compose up -d " + " ".join(c for c, _, _ in dbs)),
          t("  4. Je Datenbank einspielen:", "  4. Restore each database:")]
    for c, u, d in dbs:
        L.append(f"       docker exec -i {c} pg_restore -U {u} -d {d} --clean --if-exists < {P['backup']}/<DATUM>/{c}.dump")
    L += [t("  5. Alles starten:  docker compose up -d   dann  ./portal-ctl test", "  5. Start everything:  docker compose up -d   then  ./portal-ctl test"),
          t("  Die Dateien unter files/ und data/ sind NICHT im Backup: eigene Sicherung nötig.", "  The files under files/ and data/ are NOT in the backup: they need their own copy."),
          t("  Das Backup liegt auf demselben Rechner und ist unverschlüsselt: verschlüsselte Kopie außer Haus (borg/restic) selbst einrichten.",
            "  The backup is on the same machine and unencrypted: set up an encrypted off-site copy (borg/restic) yourself."), ""]
    L += [t("== Einzelne Werkzeuge ==", "== Single tools =="),
          "  docker exec -u www-data nextcloud php occ <befehl>          Nextcloud (occ list)" if "nextcloud" in A["apps"] else "",
          "  docker exec -i authentik-server ak shell                    Authentik (Django-Shell)",
          "  docker logs k7 2>&1 | grep K7_SETUP_TOKEN                   K7" if "k7" in A["apps"] else "",
          "  docker exec recyclarr recyclarr sync                        TRaSH" if "recyclarr" in A["apps"] else ""]
    return [x for x in L if x != "" or True]


def build(A, reveal, with_secrets=True):
    groups.normalize(A)
    ctx = Ctx(A, install.STACK, (0, 0))
    env = load_env(os.path.join(install.STACK, ".env"))
    L = [t("PORTAL - NOTFALL-BLATT", "PORTAL - EMERGENCY SHEET"), "=" * 60,
         time.strftime("%F %T") + f"   {os.uname().nodename}   LAN {A['lan_ip']}", ""]
    if with_secrets:
        L += [t("!! ENTHÄLT ZUGANGSDATEN. Wie Hausschlüssel behandeln: Passwort-Manager oder Ausdruck im Safe, NICHT nur auf diesem Server.",
                "!! CONTAINS CREDENTIALS. Treat like house keys: password manager or a printout in a safe place, NOT only on this server."), ""]
    L += [t("== Adressen ==", "== Addresses ==")] + addresses(A, ctx) + [""]
    L += [t("== Deine Auswahl bei der Installation ==", "== Your choices at installation ==")] + ["  " + l for l in wizard.summary(A).splitlines()] + [""]
    gname = {g["id"]: g["name"] for g in A.get("groups", [])}
    L += [t("== Personen ==", "== People ==")] + [f"  {u['username']:<14} {u['name']} <{u['email']}>: "
                                                  + ", ".join((["admin"] if u.get("admin") else []) + [gname.get(x, x) for x in u.get("groups", [])])
                                                  for u in A["users"]]
    L += [t("== Gruppen (wer welche App sieht; Admins sehen alles) ==", "== Groups (who sees which app; admins see everything) ==")]
    L += [f"  {g['name']} (portal-{g['id']}): " + (", ".join(APPS[k]["name"] for k in g["apps"] if k in A["apps"]) or "-") for g in A.get("groups", [])]
    L += [t("  Nur Admins: ", "  Admins only: ") + (", ".join(APPS[k]["name"] for k in A["apps"] if k in groups.bindings(A)
                                                            and not any(k in g["apps"] for g in A.get("groups", []))) or "-")]
    L += [t("  Passwörter der Personen gibt es nicht: jede Person setzt ihres per Einrichtungs-Link selbst (portal-ctl link <benutzer>).",
            "  There are no passwords for people: everybody sets their own through the set-up link (portal-ctl link <user>)."), ""]
    if with_secrets:
        L += [t("== Zugangsdaten (vom Installer erzeugt oder von dir eingegeben) ==", "== Credentials (generated by the installer or typed by you) ==")]
        grp = None
        for g, label, account, v, note in secrets_table(A, env, ctx):
            if g != grp:
                L.append(f" [{g}]")
                grp = g
            val = "" if v is None else (v if reveal else (MASK if v else "-"))
            L.append(f"   {label}" + (f"  [{account}]" if account else "") + (f":  {val}" if v is not None else ""))
            if note:
                L.append(f"      ({note})")
        L.append("")
    L += commands(A, ctx)
    if with_secrets:
        L += ["", t("Dieses Blatt jederzeit neu erzeugen:  portal-ctl secrets --encrypt blatt.enc", "Create this sheet again any time:  portal-ctl secrets --encrypt sheet.enc"),
              t("Verschlüsselte Datei öffnen:  openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -in blatt.enc", "Open an encrypted file:  openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -in sheet.enc")]
    return "\n".join(L) + "\n"


def write_private(path, text):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(path, 0o600)


def encrypt(path, text):
    pw = os.environ.get("PORTAL_SHEET_PASSWORD")      # for scripts/tests; interactive use is asked
    if pw is None:
        pw = getpass.getpass(t("Passwort für die Datei: ", "Password for the file: "))
        again = getpass.getpass(t("Noch einmal: ", "Again: "))
    else:
        again = pw
    if len(pw) < 8 or pw != again:
        sys.exit(t("Passwörter leer/kurz (min. 8) oder verschieden.", "Passwords empty/short (min 8) or different."))
    r, w = os.pipe()
    os.write(w, (pw + "\n").encode())
    os.close(w)
    os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))      # exists 0600 before openssl writes into it
    p = subprocess.Popen(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "600000", "-salt", "-pass", f"fd:{r}", "-out", path],
                         stdin=subprocess.PIPE, pass_fds=(r,))
    p.communicate(text.encode())
    os.close(r)
    os.chmod(path, 0o600)
    return p.returncode == 0


def html_page(text):
    return ("<!doctype html><meta charset=utf-8><title>Portal</title><style>body{font:12px/1.35 ui-monospace,Menlo,Consolas,monospace;margin:18mm}"
            "pre{white-space:pre-wrap}@media print{body{margin:0}}</style><pre>" + html.escape(text) + "</pre>")


def main(A, cmd, args):
    reveal = "--reveal" in args
    text = build(A, reveal or any(a in args for a in ("--save", "--encrypt", "--html", "--print")), with_secrets=(cmd == "secrets"))
    # saved/encrypted/printed sheets always carry the real values; the screen shows them only with --reveal
    def val(flag):
        if flag in args:
            i = args.index(flag)
            if i + 1 >= len(args):
                sys.exit(f"{flag} FILE")
            return args[i + 1]
    did = False
    if cmd == "secrets":
        if (f := val("--save")):
            write_private(f, text)
            print(t(f"Gespeichert (Modus 600, UNVERSCHLÜSSELT): {f}", f"Saved (mode 600, UNENCRYPTED): {f}"))
            did = True
        if (f := val("--encrypt")):
            if not shutil.which("openssl"):
                sys.exit("openssl missing")
            if encrypt(f, text):
                print(t(f"Verschlüsselt gespeichert: {f}\nÖffnen:  openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -in {f}", f"Saved encrypted: {f}\nOpen:  openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -in {f}"))
                did = True
        if (f := val("--html")):
            write_private(f, html_page(text))
            print(t(f"Druckseite gespeichert (Modus 600): {f}. Im Browser öffnen und drucken; danach die Datei löschen.", f"Print page saved (mode 600): {f}. Open in a browser and print; delete the file afterwards."))
            did = True
        if "--print" in args:
            pr = shutil.which("lp") or shutil.which("lpr")
            if not pr:
                print(t("Kein Drucker-Befehl (lp/lpr) auf diesem Server: --html FILE benutzen und vom Rechner drucken.", "No printer command (lp/lpr) on this server: use --html FILE and print from your computer."))
            else:
                subprocess.run([pr], input=text, text=True)
                print(t("An den Drucker gesendet (der Druckspooler behält kurz eine Kopie).", "Sent to the printer (the print spooler keeps a copy for a moment)."))
                did = True
    if not did:
        print(text)
        if cmd == "secrets" and not reveal:
            print(t("Auf dem Bildschirm sind die Geheimnisse verdeckt. Anzeigen: --reveal. Speichern/Drucken: --encrypt FILE | --save FILE | --html FILE | --print",
                    "On screen the secrets are masked. Show: --reveal. Save/print: --encrypt FILE | --save FILE | --html FILE | --print"))
    return 0


def offer(A):
    """At the end of an interactive installation: put the sheet somewhere safe NOW (this is the moment everything is known)."""
    from . import ui
    ch = ui.menu(t("Notfall-Blatt: alle Zugangsdaten, Adressen und Befehle dieser Installation.\n\nJetzt sichern? Ohne dieses Blatt sind die erzeugten Passwörter nur in /opt/portal/.env "
                   "auf diesem Server; geht er verloren, sind sie weg.", "Emergency sheet: all credentials, addresses and commands of this installation.\n\nSave it now? Without it the generated "
                   "passwords exist only in /opt/portal/.env on this server; if it is lost, they are gone."),
                 [("enc", t("Verschlüsselt speichern (empfohlen), dann auf einen anderen Rechner/USB kopieren", "Save encrypted (recommended), then copy to another computer/USB")),
                  ("html", t("Druckseite (HTML) erzeugen und ausdrucken", "Create a print page (HTML) and print it")),
                  ("print", t("Direkt an einen Drucker dieses Servers senden", "Send straight to a printer on this server")),
                  ("plain", t("Als Textdatei speichern (unverschlüsselt, Modus 600)", "Save as a text file (unencrypted, mode 600)")),
                  ("skip", t("Später: portal-ctl secrets ...", "Later: portal-ctl secrets ..."))], "enc")
    d = os.path.join(install.STACK, "sheet")
    os.makedirs(d, exist_ok=True)
    os.chmod(d, 0o700)
    stamp = time.strftime("%Y%m%d")
    if ch == "enc":
        main(A, "secrets", ["--encrypt", f"{d}/portal-sheet-{stamp}.enc"])
    elif ch == "html":
        main(A, "secrets", ["--html", f"{d}/portal-sheet-{stamp}.html"])
    elif ch == "print":
        main(A, "secrets", ["--print"])
    elif ch == "plain":
        main(A, "secrets", ["--save", f"{d}/portal-sheet-{stamp}.txt"])
    if ch != "skip":
        print(t(f"Wichtig: Kopiere die Datei aus {d} jetzt an einen ANDEREN Ort (Passwort-Manager, USB-Stick, anderer Rechner).",
                f"Important: copy the file from {d} to ANOTHER place now (password manager, USB stick, another computer)."))
