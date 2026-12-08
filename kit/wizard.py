"""Setup wizard: asks everything, shows one summary where every section can be changed, then hands over to the installer.

Nothing on the system changes before the user confirms "Install" in the summary (except reading facts like RAM and IP).
Answers are kept in /opt/portal/answers.json (mode 600): the wizard can be re-run to change things later (portal-setup --edit).
"""
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys

from . import groups, ui
from .ui import t, Back
from .catalog import APPS, ORDER, USECASES, PROFILES, CATS, TRASH

STACK = os.environ.get("PORTAL_STACK", "/opt/portal")
ANSWERS = os.path.join(STACK, "answers.json")
RE_DOMAIN = re.compile(r"^(?=.{4,200}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
LOCAL_SUFFIXES = (".arpa", ".local", ".internal", ".lan", ".home", ".localhost", ".test")
RE_SUB = re.compile(r"^[a-z0-9]([a-z0-9-]{0,40}[a-z0-9])?$")
RE_USER = re.compile(r"^[a-z0-9][a-z0-9._-]{1,30}$")
RE_MAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.I)


# ---------------------------------------------------------------------------- facts about this machine
def facts():
    m = platform.machine().lower()
    arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(m, m)
    ram = 0
    try:
        with open("/proc/meminfo") as f:
            ram = int(next(l for l in f if l.startswith("MemTotal")).split()[1]) // 1024
    except Exception:
        pass
    ip, subnet = "", ""
    try:
        out = subprocess.run(["ip", "-4", "route", "get", "1.1.1.1"], capture_output=True, text=True).stdout
        ip = re.search(r"src (\S+)", out).group(1)
        dev = re.search(r"dev (\S+)", out).group(1)
        a = subprocess.run(["ip", "-4", "-o", "addr", "show", "dev", dev], capture_output=True, text=True).stdout
        pfx = re.search(re.escape(ip) + r"/(\d+)", a).group(1)
        import ipaddress
        subnet = str(ipaddress.ip_network(f"{ip}/{pfx}", strict=False))
    except Exception:
        pass
    disk = shutil.disk_usage("/").free // 2**30
    busy = []
    for p in (80, 443, 53):
        s = socket.socket()
        s.settimeout(0.3)
        try:
            if s.connect_ex(("127.0.0.1", p)) == 0:
                busy.append(p)
        finally:
            s.close()
    return {"arch": arch, "machine": m, "ram": ram, "ip": ip, "subnet": subnet, "disk_gb": disk,
            "docker": bool(shutil.which("docker")), "busy": busy, "hostname": socket.gethostname()}


# ---------------------------------------------------------------------------- defaults
def defaults(f):
    return {"lang": "de", "arch": f["arch"], "ram": f["ram"], "usecases": [], "apps": [], "domain": "",
            "hosts": {}, "portal_host": "portal", "access": "lan", "acme_email": "", "cf_tunnel_token": "",
            "ddns": "none", "ddns_token": "", "lan_ip": f["ip"], "lan_subnet": f["subnet"], "exposure": {}, "mfa": "required",
            "paths": {"appdata": "/srv/portal/appdata", "files": "/srv/portal/files", "data": "/srv/portal/data",
                      "backup": "/srv/portal/backup"},
            "tz": _tz(), "users": [], "opts": {}, "backup": {"enabled": True, "keep_days": 14, "time": "03:30"}}


def _tz():
    try:
        return os.path.realpath("/etc/localtime").split("zoneinfo/")[1]
    except Exception:
        return "Etc/UTC"


def app_label(k, a):
    tag = {"oidc": "SSO", "gate": "Gate", "tile": t("Kachel", "Tile"), "infra": t("Dienst", "Service")}[a["integ"]]
    return f"{a['name']} [{tag}, ~{a['ram']} MB] - {a['desc'][ui.LANG]}"[:120]


# ---------------------------------------------------------------------------- steps
def step_lang(A, F):
    A["lang"] = ui.choose("Sprache / Language", [("de", "Deutsch"), ("en", "English")], A["lang"])
    ui.set_lang(A["lang"])


def step_system(A, F):
    warn = []
    if F["arch"] not in ("amd64", "arm64"):
        ui.info(t(f"Architektur {F['machine']} wird nicht unterstützt. Nötig ist 64 Bit: x86_64 (Intel/AMD) oder arm64 "
                  "(z. B. Raspberry Pi 4/5 mit 64-Bit-System). Auf 32-Bit-ARM laufen Authentik und Immich nicht.",
                  f"Architecture {F['machine']} is not supported. 64-bit is required: x86_64 (Intel/AMD) or arm64 "
                  "(e.g. Raspberry Pi 4/5 with a 64-bit OS). Authentik and Immich do not run on 32-bit ARM."))
        sys.exit(2)
    if F["ram"] < 3500:
        warn.append(t("Weniger als 4 GB RAM: nur der Kern und kleine Apps sind sinnvoll.", "Less than 4 GB RAM: only the core and small apps make sense."))
    if F["disk_gb"] < 30:
        warn.append(t("Weniger als 30 GB frei auf /: Images und Datenbanken brauchen Platz.", "Less than 30 GB free on /: images and databases need room."))
    if F["busy"]:
        warn.append(t(f"Ports schon belegt: {F['busy']}. 80/443 braucht der Reverse-Proxy, 53 nur Pi-hole.",
                      f"Ports already in use: {F['busy']}. The reverse proxy needs 80/443, only Pi-hole needs 53."))
    arch_txt = {"amd64": t("x86_64 (Intel/AMD): alle Apps verfügbar, Hardware-Transcoding mit Intel-GPU möglich.",
                           "x86_64 (Intel/AMD): all apps available, hardware transcoding with an Intel GPU possible."),
                "arm64": t("arm64: alle Apps im Katalog haben ARM-Images. Grenzen: Immich-Gesichtserkennung nur mit der CPU (langsam), "
                           "Transcoding meist ohne Hardware-Hilfe, RAM ist oft knapp.",
                           "arm64: every app in the catalog has ARM images. Limits: Immich face recognition CPU only (slow), "
                           "transcoding mostly without hardware help, RAM is often tight.")}[F["arch"]]
    ui.info(t("Systemprüfung (es wird noch nichts verändert)\n\n", "System check (nothing is changed yet)\n\n")
            + f"Host: {F['hostname']}\n{t('Architektur', 'Architecture')}: {F['arch']}\n  {arch_txt}\n"
            + f"RAM: {F['ram']} MB\n{t('Frei auf /', 'Free on /')}: {F['disk_gb']} GB\n"
            + f"{t('LAN-Adresse', 'LAN address')}: {F['ip'] or '?'} ({F['subnet'] or '?'})\n"
            + f"Docker: {t('vorhanden', 'present') if F['docker'] else t('fehlt, wird installiert', 'missing, will be installed')}\n\n"
            + ("\n".join("! " + w for w in warn) if warn else t("Keine Probleme gefunden.", "No problems found.")))


def step_usecases(A, F):
    opts = [(k, v[0] if ui.LANG == "de" else v[1]) for k, v in USECASES.items()]
    A["usecases"] = ui.choose_many(t("Wofür soll das Portal da sein? (Mehrfachauswahl, Leertaste)\n"
                                     "Daraus mache ich einen App-Vorschlag, den du im nächsten Schritt änderst.",
                                     "What is the portal for? (multiple choice, space bar)\n"
                                     "I turn this into an app suggestion that you change in the next step."), opts, A["usecases"])
    sug = []
    pick = {"photos": ["immich"], "files": ["nextcloud"], "pw": ["vaultwarden"], "docs": ["paperless", "stirling"],
            "media": ["jellyfin", "seerr"], "arr": ["prowlarr", "sonarr", "radarr", "bazarr", "recyclarr", "qbittorrent", "seerr"],
            "home": ["mealie"], "lab": ["kuma", "dozzle", "it-tools"], "net": ["pihole", "wg-easy"], "backup": ["timemachine"], "music": ["lidarr", "prowlarr", "qbittorrent"]}
    for u in A["usecases"]:
        sug += pick.get(u, [])
    if A["usecases"] and not A["apps"]:
        A["apps"] = [k for k in ORDER if k in sug and F["arch"] in APPS[k]["arch"]]
    for k in ("kuma", "dashboard"):         # every installation gets a status monitor and the host/app dashboard (both can be unticked)
        if k not in A["apps"] and A["apps"]:
            A["apps"].append(k)


MEDIA_TXT = (
    "MEDIASERVER: Jellyfin, Plex oder K7\n\n"
    "Der Mediaserver ist deine 'Mediathek': Er zeigt Filme und Serien in einer schönen Oberfläche auf Fernseher, Handy und im Browser, merkt sich, "
    "was du gesehen hast, und wandelt bei Bedarf das Format um (Transcoding).\n\n"
    "* JELLYFIN: frei und quelloffen, KEIN Konto beim Hersteller, keine Werbung, alle Funktionen kostenlos (auch Hardware-Transcoding). Apps für Android, iOS "
    "und TV-Boxen sind brauchbar, aber weniger poliert als bei Plex. Eigene Konten auf dem Server; Anmeldung per Portal-SSO wäre über ein Plugin möglich "
    "(hier nicht eingerichtet).\n\n"
    "* PLEX: sehr ausgereifte Apps auf fast jedem Gerät, tolle Oberfläche, einfaches Teilen mit Freunden und Fernzugriff. Braucht ein Plex-Konto "
    "(Anmeldung und Metadaten laufen über die Plex-Server); manche Funktionen (Hardware-Transcoding, Offline-Download aufs Handy) brauchen Plex Pass "
    "(kostenpflichtig). Nicht quelloffen.\n\n"
    "* K7: der Neuling. Spielt Filme, Serien UND Musik in einer App, mit Portal-SSO (ein Login für alles, ohne eigenes Passwort), Apps für Android/TV, "
    "Windows und Web, dazu OpenSubsonic für Musik-Apps (Symfonium, Feishin). Quelloffen (AGPL), eigene PostgreSQL-Datenbank, liest deine Ordner nur lesend. "
    "Aber jung (seit Juli 2026, ein Entwickler): weniger erprobt, kleinere Community, iOS/Mac vom Entwickler nicht getestet. Gut, wenn dir SSO und "
    "Musik in derselben Oberfläche wichtig sind und du ein junges Projekt in Kauf nimmst.\n\n"
    "* Mehrere zusammen sind möglich (zum Beispiel Jellyfin für Video, K7 für Musik), brauchen aber mehr RAM und Pflege. KEINER: dann hast du nur die Dateien.\n\n"
    "Alle laufen im Heimnetz/VPN. Über einen Cloudflare Tunnel ist Video-Streaming laut Cloudflare-Bedingungen nicht erlaubt.\n\n"
    "ZUSAMMENSPIEL MIT DEM *ARR-STACK\n"
    "Sonarr (Serien) und Radarr (Filme) laden über qBittorrent, benennen die Dateien nach der TRaSH-Vorgabe um und legen sie in /data/media/tv und "
    "/data/media/movies ab, Lidarr (Musik) nach /data/media/music. Der Mediaserver liest GENAU diese Ordner als Bibliotheken: Neue Folgen und Filme erscheinen dort von selbst, mit Plakat, "
    "Beschreibung und Besetzung (erkannt über die TVDB/TMDB-Kennung im Namen). Recyclarr stellt die Benennung passend zu deinem Mediaserver ein (Plex- "
    "oder Jellyfin-Schema). Bazarr legt Untertitel neben die Dateien, der Mediaserver findet sie. Seerr verbindet alles für deine Nutzer: Wunsch in Seerr "
    "(Anmeldung mit dem Plex- oder Jellyfin-Konto) -> Sonarr/Radarr laden -> der Mediaserver zeigt es an. Dank der TRaSH-Ordnerstruktur (Hardlinks) liegt "
    "jede Datei nur EINMAL auf der Platte: Sie wird geseedet UND steht in der Mediathek. Ohne Mediaserver speichern die *arr-Apps nur Dateien.",
    "MEDIA SERVER: Jellyfin or Plex\n\n"
    "The media server is your 'media library': it shows movies and shows in a nice interface on TV, phone and browser, remembers what you watched, and "
    "converts formats when needed (transcoding).\n\n"
    "* JELLYFIN: free and open source, NO vendor account, no ads, every feature free (hardware transcoding too). The Android, iOS and TV-box apps are "
    "good but less polished than Plex's. Own accounts on the server; portal SSO would be possible through a plugin (not set up here).\n\n"
    "* PLEX: very mature apps on almost every device, great interface, easy sharing with friends and remote access. Needs a Plex account (login and "
    "metadata go through Plex's servers); some features (hardware transcoding, offline download to the phone) need Plex Pass (paid). Not open source.\n\n"
    "* K7: the newcomer. Plays movies, shows AND music in one app, with portal SSO (one login for everything, no own password), apps for Android/TV, "
    "Windows and web, plus OpenSubsonic for music apps (Symfonium, Feishin). Open source (AGPL), own PostgreSQL database, reads your folders read-only. "
    "But young (since July 2026, one developer): less proven, smaller community, iOS/Mac untested by the developer. Good when SSO and music in the same "
    "interface matter to you and you accept a young project.\n\n"
    "* Several together are possible (for example Jellyfin for video, K7 for music), but need more RAM and upkeep. NONE: then you only have the files.\n\n"
    "All run on the home network/VPN. Video streaming through a Cloudflare tunnel is not allowed by Cloudflare's terms.\n\n"
    "HOW IT WORKS WITH THE *ARR STACK\n"
    "Sonarr (shows) and Radarr (movies) download through qBittorrent, rename the files per the TRaSH naming and put them in /data/media/tv and "
    "/data/media/movies, Lidarr (music) to /data/media/music. The media server reads EXACTLY those folders as libraries: new episodes and movies appear there by themselves, with poster, "
    "description and cast (matched through the TVDB/TMDB id in the name). Recyclarr sets the naming to match your media server (Plex or Jellyfin scheme). "
    "Bazarr puts subtitles next to the files, the media server finds them. Seerr ties it together for your users: request in Seerr (login with the Plex "
    "or Jellyfin account) -> Sonarr/Radarr download -> the media server shows it. Thanks to the TRaSH folder layout (hardlinks) every file exists only "
    "ONCE on disk: it is seeded AND in the library. Without a media server the *arr apps just store files.")


def choose_media(A, F):
    """Jellyfin or Plex (or both/none), with the explanation of what each is and how it works with the *arr stack."""
    want = bool(set(A["usecases"]) & {"media", "arr", "music"}) or any(a in A["apps"] for a in MEDIA_APPS + ("seerr", "sonarr", "radarr", "lidarr"))
    if not want:
        return
    ui.info(MEDIA_TXT[0] if ui.LANG == "de" else MEDIA_TXT[1], t("Mediaserver wählen", "Choose a media server"))
    cur = [a for a in A["apps"] if a in MEDIA_APPS]
    if not cur and (set(A["usecases"]) & {"media", "arr", "music"}):
        cur = ["jellyfin"]
    opts = [("jellyfin", t("Jellyfin: frei, ohne Konto, alle Funktionen kostenlos", "Jellyfin: free, no account, every feature free")),
            ("plex", t("Plex: ausgereifteste Apps, Plex-Konto nötig, Pass für Extras", "Plex: most mature apps, Plex account needed, Pass for extras")),
            ("k7", t("K7: Filme, Serien, Musik, Portal-SSO; jung (seit 2026)", "K7: movies, shows, music, portal SSO; young (since 2026)"))]
    chosen = [k for k in ui.choose_many(t("Welche(r) Mediaserver soll(en) installiert werden? Mehrfachauswahl; nichts ankreuzen = keiner.",
                                          "Which media server(s) should be installed? Multiple choice; tick nothing = none."), opts, cur)]
    if not chosen and any(a in A["apps"] for a in ("sonarr", "radarr", "seerr", "lidarr")):
        if not ui.yesno(t("Ohne Mediaserver speichern Sonarr/Radarr/Lidarr nur Dateien, und Seerr kann sich nirgends anmelden (es braucht Plex oder Jellyfin). "
                          "Wirklich ohne Mediaserver?", "Without a media server Sonarr/Radarr/Lidarr only store files, and Seerr cannot log anyone in (it needs "
                          "Plex or Jellyfin). Really without a media server?"), False):
            chosen = ["jellyfin"]
    if "k7" in chosen and not (set(chosen) & {"jellyfin", "plex"}) and "seerr" in A["apps"]:
        ui.info(t("Hinweis: Seerr kann sich nur mit Plex oder Jellyfin verbinden, nicht mit K7. Ohne einen von beiden kann Seerr keine Wünsche "
                  "annehmen. Entweder zusätzlich Jellyfin/Plex wählen oder Seerr abwählen.",
                  "Note: Seerr can connect to Plex or Jellyfin only, not to K7. Without one of them Seerr cannot take requests. Either also "
                  "choose Jellyfin/Plex or deselect Seerr."))
    A["apps"] = [a for a in A["apps"] if a not in MEDIA_APPS]
    A["apps"] = sorted(set(A["apps"]) | set(chosen), key=ORDER.index)


def step_apps(A, F):
    prof = [("keep", t("Auswahl aus den Use-Cases behalten", "Keep the selection from the use cases"))]
    prof += [(k, f"{v[0][0] if ui.LANG == 'de' else v[0][1]}: {', '.join(APPS[a]['name'] for a in v[1])}") for k, v in PROFILES.items()]
    p = ui.choose(t("Fertiges Profil verwenden?", "Use a ready-made profile?"), prof, "keep")
    if p != "keep":
        A["apps"] = list(PROFILES[p][1])
    dns_before = [a for a in A["apps"] if a in DNS_APPS]          # Pi-hole / Technitium are chosen in the network step
    media_before = [a for a in A["apps"] if a in MEDIA_APPS]      # Jellyfin / Plex are chosen in their own question below
    avail = [k for k in ORDER if F["arch"] in APPS[k]["arch"] and k not in DNS_APPS and k not in MEDIA_APPS]
    opts = []
    for c, (cde, cen) in CATS.items():
        for k in avail:
            if APPS[k]["cat"] == c:
                opts.append((k, f"{cde if ui.LANG == 'de' else cen}: " + app_label(k, APPS[k])))
    expl = t("Apps wählen. SSO = Anmeldung über das Portal (ein Login für alles). Gate = das Portal schützt die App, "
             "die selbst keinen guten Login hat. Kachel = App mit eigenen Konten, das Portal zeigt nur einen Link.\n"
             f"Architektur {F['arch']}: angezeigt werden nur Apps mit passendem Image.",
             "Choose apps. SSO = login through the portal (one login for all). Gate = the portal protects an app that "
             "has no good login itself. Tile = app with own accounts, the portal only shows a link.\n"
             f"Architecture {F['arch']}: only apps with a matching image are listed.")
    A["apps"] = [k for k in ui.choose_many(expl, opts, [a for a in A["apps"] if a not in DNS_APPS + MEDIA_APPS])] + dns_before + media_before
    choose_media(A, F)
    for k in list(A["apps"]):                     # dependencies
        for n in APPS[k].get("needs", []):
            if n not in A["apps"]:
                A["apps"].append(n)
    if "plex" in A["apps"] and "jellyfin" in A["apps"]:
        ui.info(t("Plex und Jellyfin zusammen gehen, brauchen aber doppelt RAM. Meist reicht einer.",
                  "Plex and Jellyfin together work but need twice the RAM. One is usually enough."))
    need = 1200 + sum(APPS[k]["ram"] for k in A["apps"])     # 1200: Authentik + Caddy + system
    if need > F["ram"] * 0.85:
        ui.info(t(f"Geschätzter RAM-Bedarf {need} MB, vorhanden {F['ram']} MB. Das wird eng; weniger Apps wählen oder "
                  "bei Immich die Gesichtserkennung abschalten (Schritt App-Einstellungen).",
                  f"Estimated RAM need {need} MB, available {F['ram']} MB. That is tight; choose fewer apps or switch off "
                  "Immich's face recognition (step app settings)."))


DNS_APPS = ("pihole", "technitium")
MEDIA_APPS = ("jellyfin", "plex", "k7")
LOCAL_DOMAINS = {"local": "home.local", "arpa": "home.arpa"}   # names for a home network without an own domain
LOCAL_DOMAIN = LOCAL_DOMAINS["local"]


def step_domain(A, F):
    if A["access"] == "lan":
        ui.info(t("Eine eigene Domain ist im reinen Heimnetz NICHT nötig.\n\nDie Apps brauchen aber Namen (portal.<name>, cloud.<name> ...), weil jede "
                  "unter einer eigenen Adresse läuft. Empfohlen: 'home.local' (also portal.home.local, cloud.home.local ...). Kostet nichts, und die "
                  "Namen löst dein Heimnetz selbst auf (DNS-Server auf diesem Server, oder Einträge im Router).\n\n"
                  "Gut zu wissen: '.local' wird auch von Bonjour/mDNS benutzt. Windows, macOS und iPhone kommen damit gut zurecht; manche Linux-Desktops und "
                  "ältere Android-Versionen fragen '.local' nur per mDNS und ignorieren den DNS-Server. Falls ein Gerät die Namen nicht findet, wähle "
                  "stattdessen 'home.arpa' (der von den Internet-Standards für Heimnetze reservierte Name, ohne diese Eigenheit).\n\n"
                  "Von unterwegs erreichst du alles über das VPN (WireGuard): Das VPN schaltet dein Gerät ins Heimnetz, dort gelten dieselben Namen. "
                  "Im VPN muss der DNS-Server dieses Servers als DNS eingetragen sein (steht im Abschlussbericht).\n\n"
                  "Eine echte Domain brauchst du nur, wenn du die Apps auch OHNE VPN aus dem Internet erreichen willst (Cloudflare Tunnel / eigener Proxy) "
                  "oder wenn Geräte ohne eigenes Zertifikat-Vertrauen warnfrei zugreifen sollen.",
                  "You do NOT need your own domain for a home-network-only setup.\n\nThe apps do need names (portal.<name>, cloud.<name> ...) because "
                  "each runs on its own address. Recommended: 'home.local' (so portal.home.local, cloud.home.local ...). Free, and your home network "
                  "resolves the names itself (DNS server on this server, or entries in the router).\n\n"
                  "Good to know: '.local' is also used by Bonjour/mDNS. Windows, macOS and iPhone cope well; some Linux desktops and older Android versions "
                  "look up '.local' via mDNS only and ignore the DNS server. If a device cannot find the names, choose 'home.arpa' instead (the name "
                  "the internet standards reserve for home networks, without that quirk).\n\n"
                  "On the go you reach everything over the VPN (WireGuard): the VPN puts your device on the home network, where the same names work. "
                  "The VPN must use this server's DNS server as its DNS (stated in the final report).\n\n"
                  "You only need a real domain if you want to reach the apps from the internet WITHOUT the VPN (Cloudflare Tunnel / own proxy), or want "
                  "devices to connect without any certificate warning."),
                t("Domain im Heimnetz", "Domain at home"))
        cur = "own" if A["domain"] and A["domain"] not in LOCAL_DOMAINS.values() else ("arpa" if A["domain"] == LOCAL_DOMAINS["arpa"] else "local")
        own = ui.choose(t("Welche Namen sollen die Apps haben?", "Which names should the apps have?"),
                        [("local", t("home.local (empfohlen im reinen Heimnetz)", "home.local (recommended for home-network only)")),
                         ("arpa", t("home.arpa (reservierter Heimnetz-Name, ohne mDNS-Eigenheit)", "home.arpa (reserved home-network name, no mDNS quirk)")),
                         ("own", t("Meine eigene Domain verwenden", "Use my own domain"))], cur)
        if own in LOCAL_DOMAINS:
            A["domain"] = LOCAL_DOMAINS[own]
    if not (A["access"] == "lan" and A["domain"] in LOCAL_DOMAINS.values()):
        A["domain"] = ui.ask(t("Domain für die Dienste, z. B. meier-home.de\n\nJede App bekommt einen Unternamen "
                           "(cloud.meier-home.de, photos.meier-home.de ...). Für Internet-Zugriff musst du die Domain "
                           "besitzen (bei Cloudflare Tunnel: bei Cloudflare verwaltet).",
                           "Domain for the services, e.g. smith-home.com\n\nEvery app gets a sub-name (cloud.smith-home.com, "
                           "photos.smith-home.com ...). For internet access you must own the domain "
                           "(with a Cloudflare tunnel: managed at Cloudflare)."),
                         A["domain"] if A["domain"] not in LOCAL_DOMAINS.values() else "",
                         validate=lambda v: (t("Keine gültige Domain.", "Not a valid domain.") if not RE_DOMAIN.match(v.lower()) else
                                             (t("Für den Zugang aus dem Internet braucht es eine ECHTE Domain, die dir gehört (nicht .arpa/.local/.lan/.test ...).",
                                                "Internet access needs a REAL domain that you own (not .arpa/.local/.lan/.test ...).")
                                              if A["access"] != "lan" and v.lower().endswith(LOCAL_SUFFIXES) else None)))
    A["domain"] = A["domain"].lower()
    if ui.yesno(t("Jede App ist unter einer eigenen Adresse erreichbar: <Unterdomain>.<deine Domain>. Hier siehst du die Vorschläge.\n"
                  "Unternamen anpassen? (Nein = Vorschläge übernehmen, das ist fast immer richtig)\n\n",
                  "Every app has its own address: <subdomain>.<your domain>. Here are the suggestions.\n"
                  "Change the sub-names? (No = keep the suggestions, which is almost always fine)\n\n")
                + "\n".join(f"{APPS[k]['name']}: {A['hosts'].get(k) or APPS[k]['host']}.{A['domain']}" for k in A["apps"] if APPS[k]["host"])
                + f"\nPortal: {A['portal_host']}.{A['domain']}", default=False):
        d = A["domain"]
        sub_rule = t("Erlaubt: Kleinbuchstaben, Ziffern und Bindestrich, z. B. 'portal' oder 'meine-cloud'.",
                     "Allowed: lowercase letters, digits and hyphen, e.g. 'portal' or 'my-cloud'.")
        A["portal_host"] = ui.ask(
            t(f"UNTERNAME (Subdomain) für die Anmeldeseite des Portals.\n\nHier melden sich alle Personen an und sehen ihre Apps. "
              f"Die Adresse lautet: https://<Eingabe>.{d}\nStandard 'portal' ergibt https://portal.{d}\n\n{sub_rule}",
              f"NAME (subdomain) of the portal's login page.\n\nEveryone logs in here and sees their apps. "
              f"The address is: https://<input>.{d}\nThe default 'portal' gives https://portal.{d}\n\n{sub_rule}"),
            A["portal_host"], validate=lambda v: None if RE_SUB.match(v) else t("Nur a-z, 0-9 und -", "Only a-z, 0-9 and -"))
        for k in A["apps"]:
            if APPS[k]["host"]:
                dflt = A["hosts"].get(k) or APPS[k]["host"]
                A["hosts"][k] = ui.ask(
                    t(f"UNTERNAME (Subdomain) für {APPS[k]['name']}.\n\n{APPS[k]['desc']['de']}\nDie Adresse lautet: https://<Eingabe>.{d}\n"
                      f"Standard '{APPS[k]['host']}' ergibt https://{APPS[k]['host']}.{d}\n\n{sub_rule}",
                      f"NAME (subdomain) for {APPS[k]['name']}.\n\n{APPS[k]['desc']['en']}\nThe address is: https://<input>.{d}\n"
                      f"The default '{APPS[k]['host']}' gives https://{APPS[k]['host']}.{d}\n\n{sub_rule}"),
                    dflt, validate=lambda v: None if RE_SUB.match(v) else t("Nur a-z, 0-9 und -", "Only a-z, 0-9 and -"))


ACCESS_TXT = {
    "cloudflare": ("Cloudflare Tunnel: kein offener Port am Router, funktioniert auch hinter CGNAT/DS-Lite. Domain muss bei "
                   "Cloudflare liegen. Grenzen: max. 100 MB pro Upload-Anfrage (Immich-Videos!), Video-Streaming (Jellyfin/Plex) "
                   "ist laut Cloudflare-Bedingungen nicht erlaubt, Cloudflare sieht den Verkehr unverschlüsselt.",
                   "Cloudflare Tunnel: no open port on the router, works behind CGNAT/DS-Lite as well. The domain must be on "
                   "Cloudflare. Limits: max 100 MB per upload request (Immich videos!), video streaming (Jellyfin/Plex) is not "
                   "allowed by Cloudflare's terms, Cloudflare sees the traffic unencrypted."),
    "proxy": ("Eigener Reverse-Proxy (Caddy) mit Let's-Encrypt-Zertifikaten: Router leitet TCP 80 und 443 an diesen Server weiter. "
              "Braucht eine öffentliche IPv4 (oder IPv6) - bei CGNAT/DS-Lite nicht möglich. Keine Upload-Grenze, Streaming erlaubt. "
              "Bei wechselnder IP: DynDNS.",
              "Own reverse proxy (Caddy) with Let's Encrypt certificates: the router forwards TCP 80 and 443 to this server. "
              "Needs a public IPv4 (or IPv6) - impossible behind CGNAT/DS-Lite. No upload limit, streaming allowed. "
              "With a changing IP: dynamic DNS."),
    "lan": ("Nur Heimnetz (und VPN): nichts ist aus dem Internet erreichbar. Caddy erstellt eine eigene Zertifizierungsstelle; "
            "deren Stammzertifikat installierst du einmal auf jedem Gerät, sonst warnt der Browser. Sicherste Variante.",
            "Home network only (and VPN): nothing is reachable from the internet. Caddy creates its own certificate authority; "
            "you install its root certificate once on every device, otherwise browsers warn. The safest option."),
}


def step_access(A, F):
    opts = [(k, (v[0] if ui.LANG == "de" else v[1]).split(":")[0]) for k, v in ACCESS_TXT.items()]
    ui.info("\n\n".join(f"* {v[0] if ui.LANG == 'de' else v[1]}" for v in ACCESS_TXT.values()),
            t("Zugang von außen: die Optionen", "Access from outside: the options"))
    A["access"] = ui.choose(t("Wie sollen die Dienste erreichbar sein?", "How should the services be reachable?"), opts, A["access"])
    if A["access"] == "cloudflare":
        A["cf_tunnel_token"] = ui.ask(t("Tunnel-Token (Cloudflare Zero Trust > Networks > Tunnels > Create > Docker; nur der lange "
                                        "Token-Teil). Eingabe verborgen. Leer = später mit portal-ctl tunnel eintragen.",
                                        "Tunnel token (Cloudflare Zero Trust > Networks > Tunnels > Create > Docker; only the long "
                                        "token part). Hidden input. Empty = add later with portal-ctl tunnel."), secret=True) or A["cf_tunnel_token"]
    if A["access"] == "proxy":
        A["acme_email"] = ui.ask(t("E-Mail für Let's Encrypt (Warnungen zu ablaufenden Zertifikaten)", "E-mail for Let's Encrypt (warnings about expiring certificates)"),
                                 A["acme_email"], validate=lambda v: None if RE_MAIL.match(v) else t("Keine gültige E-Mail.", "Not a valid e-mail."))
        A["ddns"] = ui.choose(t("DynDNS: Ändert sich deine öffentliche IP (bei den meisten Privatanschlüssen ja)?\n"
                                "Dann muss jemand die DNS-Einträge nachziehen.",
                                "Dynamic DNS: does your public IP change (with most home connections, yes)?\n"
                                "Then something must keep the DNS records up to date."),
                              [("none", t("Nein, feste IP", "No, fixed IP")),
                               ("router", t("Macht schon der Router (FRITZ!Box MyFRITZ, UniFi ...)", "The router does it already (FRITZ!Box, UniFi ...)")),
                               ("cloudflare", t("Cloudflare-DDNS-Container (Domain bei Cloudflare, API-Token)", "Cloudflare DDNS container (domain on Cloudflare, API token)")),
                               ("duckdns", t("DuckDNS-Container (kostenlose Subdomain, CNAME von deiner Domain)", "DuckDNS container (free sub-domain, CNAME from your domain)"))],
                              A["ddns"])
        if A["ddns"] in ("cloudflare", "duckdns"):
            A["ddns_token"] = ui.ask(t("Token des DynDNS-Anbieters (verborgen). Cloudflare: API-Token mit Recht 'Zone > DNS > Bearbeiten' nur für diese Domain. DuckDNS: der Token auf duckdns.org.",
                                         "Token of the dynamic DNS provider (hidden). Cloudflare: API token with 'Zone > DNS > Edit' for this domain only. DuckDNS: the token on duckdns.org."), secret=True) or A["ddns_token"]
        if A["ddns"] == "duckdns":
            A.setdefault("opts", {}).setdefault("ddns", {})["duckdns_sub"] = ui.ask(t("DuckDNS-Name ohne '.duckdns.org' (den hast du auf duckdns.org angelegt; deine Domain zeigt per CNAME darauf).",
                                                                                    "DuckDNS name without '.duckdns.org' (the one you created on duckdns.org; your domain points to it with a CNAME)."),
                                                                                    A["opts"].get("ddns", {}).get("duckdns_sub", ""))
    else:
        A["ddns"] = "none"
    # exposure per app
    ui.info(t("Warum Heimnetz bevorzugen?\n\nJede App im Internet ist eine Angriffsfläche. Das Portal schützt mit Anmeldung und "
              "zweitem Faktor, aber Verwaltungs-Apps (*arr, qBittorrent, Pi-hole, Dozzle) haben weitreichende Rechte (Dateien, "
              "API-Schlüssel, Docker) und brauchen niemand von unterwegs: Sie bleiben IMMER im Heimnetz. Für unterwegs gibt es das "
              "VPN (WireGuard): dann bist du 'zu Hause' und erreichst alles. Öffentlich sinnvoll sind nur Apps, die deine Leute von "
              "unterwegs nutzen (Fotos, Dateien, Rezepte, Wünsche in Seerr).",
              "Why prefer the home network?\n\nEvery app on the internet is attack surface. The portal protects with login and a "
              "second factor, but management apps (*arr, qBittorrent, Pi-hole, Dozzle) hold far-reaching rights (files, API keys, "
              "Docker) and nobody needs them on the go: they ALWAYS stay on the home network. On the go there is the VPN (WireGuard): "
              "then you are 'at home' and reach everything. Public only makes sense for apps your people use away from home "
              "(photos, files, recipes, requests in Seerr)."), t("Heimnetz oder Internet", "Home network or internet"))
    if A["access"] == "lan":
        A["exposure"] = {k: "lan" for k in A["apps"]}
        return
    cand = [k for k in A["apps"] if APPS[k]["host"] and not APPS[k].get("lan_only")]
    cur = [k for k in cand if A["exposure"].get(k, APPS[k]["expose"]) == "public"]
    pub = ui.choose_many(t("Welche Apps dürfen aus dem Internet erreichbar sein? Nicht angehakt = nur Heimnetz/VPN.\n"
                           "(*arr, qBittorrent, Pi-hole, Dozzle, VPN-Oberfläche stehen nicht zur Wahl: immer nur Heimnetz.)",
                           "Which apps may be reachable from the internet? Unchecked = home network/VPN only.\n"
                           "(*arr, qBittorrent, Pi-hole, Dozzle, the VPN UI are not offered: always home network only.)"),
                         [(k, APPS[k]["name"]) for k in cand], cur)
    A["exposure"] = {k: ("public" if k in pub else "lan") for k in A["apps"]}


MFA_TXT = (
    "ZWEITER FAKTOR (MFA) - warum und wann\n\n"
    "Ein Passwort kann erraten, abgefischt (Phishing) oder aus einem fremden Datenleck übernommen werden. Der zweite Faktor (Passkey/Sicherheitsschlüssel "
    "oder Authenticator-App auf dem Handy) schützt das Konto trotzdem: Wer nur das Passwort hat, kommt nicht hinein. Das Portal ist die Tür zu allen "
    "Apps, also das wichtigste Konto-Ziel.\n\n"
    "PFLICHT (empfohlen): Jede Person richtet beim ersten Login einen zweiten Faktor ein, ohne ihn geht es nicht. Bei einer eigenen Domain und "
    "Erreichbarkeit aus dem Internet (Cloudflare Tunnel oder eigener Proxy) ist das STARK empfohlen: Dort probieren Fremde ständig Passwörter durch.\n\n"
    "OPTIONAL / AUS: Es wird nichts erzwungen. Wer will, schaltet ihn selbst im Profil ein (Einstellungen > MFA-Geräte); wer es getan hat, wird beim Login "
    "gefragt. Das ist vertretbar, wenn das Portal NUR im Heimnetz (und per VPN) erreichbar ist: Dann kommt kein Fremder an die Anmeldeseite, und das VPN ist "
    "selbst ein starker Schutz. Nachteil: Wer im Heimnetz ist (Gast-WLAN-Probleme, ein infiziertes Gerät, ein Besucher mit dem WLAN-Passwort), muss nur ein "
    "Passwort erraten. Mindestens für Admin-Konten bleibt ein zweiter Faktor sinnvoll.\n\n"
    "Immer aktiv, unabhängig davon: Passwort-Mindestlänge 10 mit Leak-Prüfung, Sperre nach 5 Fehlversuchen pro Adresse, Notfall-Codes bei der Einrichtung.",
    "SECOND FACTOR (MFA) - why and when\n\n"
    "A password can be guessed, phished or taken from someone else's data leak. The second factor (passkey/security key or an authenticator app on the "
    "phone) protects the account anyway: whoever has only the password cannot get in. The portal is the door to all apps, so it is the most important "
    "account target.\n\n"
    "REQUIRED (recommended): everyone sets up a second factor at the first login; without it there is no access. With your own domain and reachability "
    "from the internet (Cloudflare Tunnel or own proxy) this is STRONGLY recommended: strangers constantly try passwords there.\n\n"
    "OPTIONAL / OFF: nothing is forced. Anyone who wants can switch it on in their profile (Settings > MFA devices); whoever did is asked at login. This is "
    "reasonable when the portal is reachable ONLY on the home network (and over the VPN): no stranger reaches the login page, and the VPN is a strong "
    "protection itself. Downside: someone on the home network (guest Wi-Fi mishaps, an infected device, a visitor with the Wi-Fi password) only has to "
    "guess a password. A second factor stays sensible at least for admin accounts.\n\n"
    "Always active regardless: minimum password length 10 with breach check, lock after 5 failed attempts per address, recovery codes during setup.")


def step_security(A, F):
    ui.info(MFA_TXT[0] if ui.LANG == "de" else MFA_TXT[1], t("Zweiter Faktor (MFA)", "Second factor (MFA)"))
    exposed = A["access"] in ("cloudflare", "proxy")
    opts = [("required", t("Pflicht für alle (empfohlen)", "Required for everyone (recommended)")),
            ("optional", t("Optional / aus: wird nicht erzwungen", "Optional / off: not enforced"))]
    q = t("Zweiter Faktor beim Login?", "Second factor at login?")
    if exposed:
        q += t("\n\nDas Portal ist aus dem Internet erreichbar: Pflicht ist STARK empfohlen.",
               "\n\nThe portal is reachable from the internet: required is STRONGLY recommended.")
    else:
        q += t("\n\nNur Heimnetz/VPN: 'Optional' ist hier vertretbar.", "\n\nHome network/VPN only: 'optional' is acceptable here.")
    A["mfa"] = ui.choose(q, opts, A.get("mfa", "required"))
    if exposed and A["mfa"] != "required":
        if not ui.yesno(t("ACHTUNG: Das Portal ist aus dem Internet erreichbar, und der zweite Faktor wäre NICHT Pflicht. Ein erratenes oder "
                          "geleaktes Passwort genügt dann für den Zugriff auf Fotos, Dateien und Dokumente.\n\nWirklich ohne Pflicht?",
                          "WARNING: the portal is reachable from the internet, and the second factor would NOT be required. A guessed or leaked "
                          "password is then enough to reach photos, files and documents.\n\nReally without it being required?"), False):
            A["mfa"] = "required"


def _private_ip(v):
    import ipaddress
    try:
        ip = ipaddress.IPv4Address(v)
    except ValueError:
        return "IPv4?"
    return None if ip.is_private and not ip.is_unspecified and not ip.is_loopback else t("keine private Heimnetz-Adresse", "not a private home-network address")


def _private_net(v):
    import ipaddress
    try:
        n = ipaddress.IPv4Network(v, strict=False)
    except ValueError:
        return t("z. B. 192.168.1.0/24", "e.g. 192.168.1.0/24")
    return None if n.is_private and n.prefixlen >= 8 else t("kein privates Subnetz", "not a private subnet")


def step_network(A, F):
    A["lan_ip"] = ui.ask(t("LAN-Adresse dieses Servers (feste IP im Router reservieren!)", "LAN address of this server (reserve a fixed IP in the router!)"),
                         A["lan_ip"], validate=_private_ip)
    A["lan_subnet"] = ui.ask(t("Heimnetz (Subnetz), z. B. 192.168.1.0/24\n\nAlle Adressen darin gelten als 'zu Hause': Nur von dort sind die Verwaltungs-Apps "
                                  "(*arr, qBittorrent, Pi-hole ...) erreichbar. Steht im Router unter den Netzwerk- oder DHCP-Einstellungen.",
                                  "Home network (subnet), e.g. 192.168.1.0/24\n\nEvery address in it counts as 'at home': only from there are the management "
                                  "apps (*arr, qBittorrent, Pi-hole ...) reachable. Found in the router's network or DHCP settings."), A["lan_subnet"],
                             validate=_private_net)
    ui.info(t("DNS-Dienst: Damit die Namen (cloud.<domain> usw.) im Heimnetz auf diesen Server zeigen, braucht dein Heimnetz einen DNS-Server, der sie kennt. "
              "Es gibt drei Wege:\n\n"
              "* PI-HOLE: der bekannteste Werbe- und Tracker-Blocker fürs Heimnetz. Sehr einfach, riesige Community, viele fertige Blocklisten, "
              "übersichtliche Statistik. Als DNS-Server schlicht (lokale Namen gehen, aber es ist kein vollwertiger DNS-Server). Im Portal per Gate "
              "geschützt (kein eigenes Single Sign-On). Gut, wenn der Werbeblocker im Vordergrund steht.\n\n"
              "* TECHNITIUM DNS: ein vollwertiger DNS-Server mit Weboberfläche: eigene Zonen und Einträge, verschlüsseltes DNS (DoH/DoT/DoQ), Blocklisten "
              "gegen Werbung, Abfrageprotokoll, später ein zweiter Server als Ausfallschutz. Mächtiger, aber technischer als Pi-hole. Im Portal mit echtem "
              "Single Sign-On (OIDC): Portal-Admins melden sich ohne zweites Passwort an; ein lokales Notfall-Konto bleibt bestehen. Gut, wenn du das "
              "Heimnetz sauber und flexibel selbst verwalten willst.\n\n"
              "* KEINER: Du trägst die Namen im Router ein (wenn er lokale DNS-Einträge kann) oder auf jedem Gerät in der hosts-Datei. Weniger Software, "
              "mehr Handarbeit; ohne Werbeblocker. Bei einer öffentlichen Domain gehen Anfragen sonst über das Internet zurück (Hairpin-NAT; manche Router "
              "können das nicht).\n\nEmpfehlung im reinen Heimnetz: einen der beiden DNS-Server installieren; im Router als DNS-Server eintragen.",
              "DNS service: for the names (cloud.<domain> etc.) to point to this server at home, your home network needs a DNS server that knows them. "
              "There are three ways:\n\n"
              "* PI-HOLE: the best-known ad and tracker blocker for the home network. Very simple, huge community, many ready-made block lists, clear "
              "statistics. As a DNS server it is plain (local names work, but it is not a full DNS server). Protected in the portal by the gate (no own "
              "single sign-on). Good when the ad blocker matters most.\n\n"
              "* TECHNITIUM DNS: a full DNS server with a web console: own zones and records, encrypted DNS (DoH/DoT/DoQ), block lists against ads, query "
              "log, later a second server for failover. More powerful but more technical than Pi-hole. Real single sign-on (OIDC) in the portal: portal "
              "admins log in without a second password; a local fallback account stays. Good when you want to manage the home network cleanly and "
              "flexibly yourself.\n\n"
              "* NONE: you enter the names in the router (if it supports local DNS entries) or in each device's hosts file. Less software, more manual "
              "work; no ad blocker. With a public domain, requests otherwise go out and back in (hairpin NAT; some routers cannot).\n\n"
              "Recommendation for home-network only: install one of the two DNS servers; set it as DNS server in the router."),
            t("DNS-Dienst wählen", "Choose a DNS service"))
    cur_dns = next((a for a in A["apps"] if a in DNS_APPS), "pihole" if A["access"] == "lan" else "none")
    pick = ui.choose(t("Welcher DNS-Dienst soll installiert werden?", "Which DNS service should be installed?"),
                     [("pihole", t("Pi-hole: Werbeblocker, einfach (Gate im Portal)", "Pi-hole: ad blocker, simple (gate in the portal)")),
                      ("technitium", t("Technitium DNS: vollwertiger DNS-Server (SSO im Portal)", "Technitium DNS: full DNS server (SSO in the portal)")),
                      ("none", t("Keiner (Router oder hosts-Datei)", "None (router or hosts file)"))], cur_dns)
    A["apps"] = [a for a in A["apps"] if a not in DNS_APPS]
    if pick in DNS_APPS:
        A["apps"] = sorted(set(A["apps"]) | {pick}, key=ORDER.index)
    if ui.yesno(t("VPN (WireGuard, wg-easy) für den Zugriff von unterwegs installieren? Empfohlen, wenn Apps nur im Heimnetz sind.",
                  "Install a VPN (WireGuard, wg-easy) for access on the go? Recommended when apps are home-network only."),
                default="wg-easy" in A["apps"]):
        A["apps"] = sorted(set(A["apps"]) | {"wg-easy"}, key=ORDER.index)
        A.setdefault("exposure", {})["wg-easy"] = "lan"
    else:
        A["apps"] = [a for a in A["apps"] if a != "wg-easy"]
    for k, v in A["paths"].items():
        pass
    if ui.yesno(t("Speicherorte anpassen?\n\n", "Change storage locations?\n\n")
                + "\n".join(f"{k}: {v}" for k, v in A["paths"].items())
                + t("\n\ndata = Medien und Downloads (TRaSH-Struktur: torrents/ und media/ auf demselben Dateisystem für Hardlinks). "
                    "files = Nextcloud, Immich, Paperless. appdata = Datenbanken und Einstellungen (am besten SSD).",
                    "\n\ndata = media and downloads (TRaSH layout: torrents/ and media/ on the same file system for hardlinks). "
                    "files = Nextcloud, Immich, Paperless. appdata = databases and settings (ideally SSD)."), default=False):
        for k in A["paths"]:
            what = {"appdata": t("Datenbanken und Einstellungen aller Apps. Am besten auf einer SSD; klein (einige GB), wird mitgesichert.",
                                 "Databases and settings of all apps. Ideally on an SSD; small (a few GB), included in the backup."),
                    "files": t("Dateien von Nextcloud, Immich (Fotos), Paperless und Time Machine. Wächst mit der Nutzung: große Platte.",
                               "Files of Nextcloud, Immich (photos), Paperless and Time Machine. Grows with use: a large disk."),
                    "data": t("Medien und Downloads (TRaSH-Struktur: torrents/ und media/ liegen darin, damit Hardlinks funktionieren). Große Platte.",
                              "Media and downloads (TRaSH layout: torrents/ and media/ live inside, so hardlinks work). A large disk."),
                    "backup": t("Ziel der täglichen Backups (Datenbanken + Einstellungen). Am besten eine ANDERE Platte als die Daten.",
                                "Target of the daily backups (databases + settings). Ideally a DIFFERENT disk than the data.")}[k]
            A["paths"][k] = ui.ask(t(f"Speicherort '{k}' (absoluter Pfad)\n\n", f"Storage location '{k}' (absolute path)\n\n") + what,
                                   A["paths"][k], validate=lambda v: None if v.startswith("/") else t("Absoluter Pfad (beginnt mit /)", "Absolute path (starts with /)"))


def _app_opts(A):
    return [(k, f"{APPS[k]['name']} - {APPS[k]['desc'][ui.LANG]}"[:90]) for k in A["apps"] if groups.eligible(k)]


def _group_lines(A):
    L = [f"- {g['name']}: " + (", ".join(APPS[k]["name"] for k in g["apps"] if k in A["apps"]) or t("(keine Apps)", "(no apps)")) for g in A["groups"]]
    return "\n".join(L) or t("(keine Gruppen: nur Admins sehen Apps)", "(no groups: only admins see apps)")


def step_groups(A, F):
    """Who sees which app. Admins see everything; the admin-only apps are never offered to a group (see kit/groups.py)."""
    groups.normalize(A)
    while True:
        admin_only = [APPS[k]["name"] for k in A["apps"] if not groups.eligible(k) and k in groups.bindings(A)]
        free = [APPS[k]["name"] for k in groups.unassigned(A)]
        text = (t("Gruppen: wer sieht welche App?\n\nJede Gruppe hat einen Namen und eine Auswahl von Apps. Eine Person kann in mehreren Gruppen sein; "
                  "Admins sehen immer alles. Die Vorschläge kannst du umbenennen, ändern, löschen und um eigene Gruppen ergänzen.\n\n",
                  "Groups: who sees which app?\n\nEach group has a name and a choice of apps. A person can be in several groups; admins always see "
                  "everything. You can rename, change or delete the suggestions and add your own groups.\n\n")
                + _group_lines(A) + "\n\n"
                + (t("Nur für Admins (Verwaltung von Server, Downloads, Netz): ", "Admins only (managing the server, downloads, network): ") + ", ".join(admin_only) + "\n" if admin_only else "")
                + (t("In keiner Gruppe (nur Admins sehen sie): ", "In no group (only admins see them): ") + ", ".join(free) if free else ""))
        items = [("done", t("Fertig", "Done")), ("add", t("Gruppe hinzufügen", "Add a group"))]
        if A["groups"]:
            items += [("apps", t("Apps einer Gruppe ändern", "Change the apps of a group")), ("rename", t("Gruppe umbenennen", "Rename a group")),
                      ("del", t("Gruppe löschen", "Delete a group"))]
        act = ui.menu(text, items, "done")
        if act == "done":
            return
        try:
            names = {g["name"].strip().lower() for g in A["groups"]}
            if act == "add":
                name = ui.ask(t("Name der neuen Gruppe (z. B. Freunde, Kinder, Nachbarn)", "Name of the new group (e.g. Friends, Kids, Neighbours)"),
                              validate=lambda v: None if v.strip() and len(v.strip()) <= 40 and v.strip().lower() not in names
                              else t("1 bis 40 Zeichen, noch nicht vergeben", "1 to 40 characters, not used yet")).strip()
                apps = ui.choose_many(t(f"Welche Apps sieht die Gruppe \"{name}\"? (Leertaste)", f"Which apps does the group \"{name}\" see? (space bar)"), _app_opts(A), [])
                A["groups"].append({"id": groups.new_id(name, {g["id"] for g in A["groups"]}), "name": name, "apps": list(apps)})
                A["groups_auto"] = False
                continue
            gid = ui.choose(t("Welche Gruppe?", "Which group?"), [(g["id"], g["name"]) for g in A["groups"]], A["groups"][0]["id"])
            g = next(x for x in A["groups"] if x["id"] == gid)
            if act == "apps":
                keep = [k for k in g["apps"] if k not in A["apps"]]          # apps deselected for now stay in the group for when they come back
                g["apps"] = keep + list(ui.choose_many(t(f"Welche Apps sieht die Gruppe \"{g['name']}\"? (Leertaste)", f"Which apps does the group \"{g['name']}\" see? (space bar)"),
                                                _app_opts(A), [k for k in g["apps"] if groups.eligible(k) and k in A["apps"]]))
            elif act == "rename":
                others = names - {g["name"].strip().lower()}
                g["name"] = ui.ask(t("Neuer Name (der Zugriff der Mitglieder bleibt gleich)", "New name (the members' access stays the same)"), g["name"],
                                   validate=lambda v: None if v.strip() and len(v.strip()) <= 40 and v.strip().lower() not in others
                                   else t("1 bis 40 Zeichen, noch nicht vergeben", "1 to 40 characters, not used yet")).strip()
            elif act == "del":
                who = [u["username"] for u in A["users"] if gid in u.get("groups", [])]
                if not ui.yesno(t(f"Gruppe \"{g['name']}\" löschen?" + (f" Mitglieder ({', '.join(who)}) verlieren die Apps, die sie nur über diese Gruppe hatten." if who else ""),
                                  f"Delete the group \"{g['name']}\"?" + (f" Members ({', '.join(who)}) lose the apps they had only through this group." if who else "")), False):
                    continue
                A["groups"] = [x for x in A["groups"] if x["id"] != gid]
                for u in A["users"]:
                    u["groups"] = [x for x in u.get("groups", []) if x != gid]
            A["groups_auto"] = False
        except Back:
            continue


def _who(A, u):
    gname = {g["id"]: g["name"] for g in A.get("groups", [])}
    if u.get("admin"):
        return t("Admin (sieht alles)", "admin (sees everything)")
    return ", ".join(gname.get(x, x) for x in u.get("groups", [])) or t("keine Gruppe (sieht nur das Portal)", "no group (sees only the portal)")


def _ask_access(A, u0, first):
    """Asks admin flag and groups on a copy; the person is changed only when both answers are in (Back leaves it as it was)."""
    u = dict(u0)
    _access_questions(A, u, first)
    if u0.get("username") and A.get("groups_adopt") and (u0.get("admin"), u0.get("groups")) != (u.get("admin"), u.get("groups")):
        A.setdefault("groups_adopt_skip", []).append(u0["username"])      # migration pending: this person's answer must win over the live state
    u0.update(u)


def _access_questions(A, u, first):
    u["admin"] = ui.yesno(t(f"Ist {u['name']} Admin?\n\nAdmins sehen alle Apps und verwalten das Portal (auch die Verwaltungs-Apps wie Downloads, DNS, "
                            "Protokolle). Mindestens eine Person muss Admin sein.",
                            f"Is {u['name']} an admin?\n\nAdmins see every app and manage the portal (including the admin apps such as downloads, DNS, "
                            "logs). At least one person must be an admin."), u.get("admin", first))
    if u["admin"]:
        return
    if not A["groups"]:
        ui.info(t("Es gibt keine Gruppen: diese Person sieht keine Apps, bis du im Schritt Gruppen eine anlegst.",
                  "There are no groups: this person sees no apps until you add one in the groups step."))
        u["groups"] = []
        return
    cur = [x for x in u.get("groups", []) if any(g["id"] == x for g in A["groups"])] or ([A["groups"][0]["id"]] if "groups" not in u else [])
    u["groups"] = list(ui.choose_many(
        t(f"In welchen Gruppen ist {u['name']}? (Leertaste, mehrere möglich)\n\n", f"Which groups is {u['name']} in? (space bar, several possible)\n\n") + _group_lines(A),
        [(g["id"], g["name"]) for g in A["groups"]], cur))


def step_users(A, F):
    groups.normalize(A)
    while True:
        lst = "\n".join(f"- {u['username']} ({u['name']}, {u['email']}): {_who(A, u)}" for u in A["users"]) or t("(noch niemand)", "(nobody yet)")
        act = ui.menu(t("Personen\n\n", "People\n\n") + lst + "\n\n" + t("Admins sehen alles; alle anderen sehen die Apps ihrer Gruppen.",
                                                                          "Admins see everything; everyone else sees the apps of their groups."),
                      [("add", t("Person hinzufügen", "Add a person")), ("edit", t("Admin/Gruppen einer Person ändern", "Change a person's admin flag/groups")),
                       ("del", t("Person entfernen", "Remove a person")), ("done", t("Fertig", "Done"))], "add" if not A["users"] else "done")
        if act == "done":
            if not any(u.get("admin") for u in A["users"]):
                ui.info(t("Mindestens ein Admin ist nötig.", "At least one admin is required."))
                continue
            return
        if act in ("del", "edit") and not A["users"]:
            continue
        try:
            if act == "del":
                k = ui.choose(t("Welche Person soll entfernt werden?", "Which person should be removed?"), [(u["username"], u["username"]) for u in A["users"]])
                A["users"] = [u for u in A["users"] if u["username"] != k]
            elif act == "edit":
                k = ui.choose(t("Welche Person?", "Which person?"), [(u["username"], f"{u['username']} ({_who(A, u)})") for u in A["users"]])
                _ask_access(A, next(u for u in A["users"] if u["username"] == k), False)
            elif act == "add":
                name = ui.ask(t("Anzeigename (z. B. Anna Meier)", "Display name (e.g. Anna Smith)"), validate=lambda v: None if v.strip() else "?")
                email = ui.ask(t("E-Mail-Adresse der Person.\n\nSie dient zur Anmeldung und wird in Apps wie Immich zum Zuordnen des Kontos benutzt "
                                 "(muss dort genauso stehen).", "E-mail address of the person.\n\nUsed for login, and apps like Immich use it to match the "
                                 "account (it must be identical there)."), validate=lambda v: None if RE_MAIL.match(v) else t("Keine gültige E-Mail.", "Not a valid e-mail."))
                sug = re.sub(r"[^a-z0-9._-]", "", email.split("@")[0].lower())[:30] or "user"
                used = {u["username"] for u in A["users"]}
                un = ui.ask(t("Benutzername (später nicht änderbar)", "Username (cannot be changed later)"), sug,
                            validate=lambda v: t("schon vergeben", "already taken") if v in used else (None if RE_USER.match(v) else "a-z 0-9 . _ -"))
                u = {"username": un, "name": name.strip(), "email": email.lower()}
                _ask_access(A, u, not any(x.get("admin") for x in A["users"]))
                A["users"].append(u)
        except Back:
            continue


def step_settings(A, F):
    o = A.setdefault("opts", {})
    apps = A["apps"]
    if "nextcloud" in apps:
        nc = o.setdefault("nextcloud", {})
        nc["upload"] = ui.ask(t("Nextcloud: größte erlaubte Datei beim Hochladen, z. B. 16G oder 2G.\n\nZu klein blockiert große Videos und Archive; sehr groß ist unkritisch, "
                                                           "solange genug Platz da ist. (Hinter einem Cloudflare-Tunnel gilt zusätzlich 100 MB pro Anfrage.)",
                                                           "Nextcloud: largest file allowed for upload, e.g. 16G or 2G.\n\nToo small blocks large videos and archives; very large is "
                                                           "harmless as long as there is space. (Behind a Cloudflare tunnel 100 MB per request applies on top.)"), nc.get("upload", "16G"))
    if "immich" in apps:
        o.setdefault("immich", {})["ml"] = ui.yesno(t("Immich: Gesichts- und Objekterkennung (Suche nach 'Hund', Personen)? ~1 GB RAM, "
                                                      "auf ARM langsam.", "Immich: face and object recognition (search for 'dog', people)? "
                                                      "~1 GB RAM, slow on ARM."), o.get("immich", {}).get("ml", F["arch"] == "amd64"))
    if "qbittorrent" in apps:
        vpn_settings(A, F)
    for app, key in (("sonarr", "sonarr"), ("radarr", "radarr")):
        if app in apps:
            prof = TRASH[key]
            o.setdefault(app, {})["profile"] = ui.choose(
                t(f"{APPS[app]['name']}: TRaSH-Qualitätsprofil (Recyclarr hält es aktuell). German = deutsche Tonspur bevorzugt "
                  "(DL/Multi); UHD = 4K, braucht viel Platz.",
                  f"{APPS[app]['name']}: TRaSH quality profile (Recyclarr keeps it current). German = German audio preferred "
                  "(DL/Multi); UHD = 4K, needs a lot of space."),
                [(k, v[1]) for k, v in prof.items()], o.get(app, {}).get("profile", "german-hd"))
    if "timemachine" in apps:
        o.setdefault("timemachine", {})["size"] = ui.ask(t("Time Machine: Größenlimit (z. B. 1 T, 500 G)", "Time Machine: size limit (e.g. 1 T, 500 G)"),
                                                         o.get("timemachine", {}).get("size", "1 T"))
        ui.info(t("Time Machine über das Internet: bewusst NICHT angeboten. SMB im Internet ist ein bekanntes Einfallstor, und durch "
                  "einen Cloudflare-Tunnel geht es gar nicht. Unterwegs sichert der Mac über das VPN (wg-easy) oder beim nächsten Mal zu Hause.",
                  "Time Machine over the internet: deliberately NOT offered. SMB on the internet is a well-known attack path, and it "
                  "does not pass a Cloudflare tunnel at all. Away from home the Mac backs up over the VPN (wg-easy) or next time at home."))
    for app in ("jellyfin", "plex", "k7"):
        if app in apps and os.path.exists("/dev/dri"):
            o.setdefault(app, {})["hwaccel"] = ui.yesno(t(f"{APPS[app]['name']}: Hardware-Transcoding mit /dev/dri (Intel/AMD-Grafik) einschalten?",
                                                          f"{APPS[app]['name']}: enable hardware transcoding with /dev/dri (Intel/AMD graphics)?"),
                                                        o.get(app, {}).get("hwaccel", True))
    if "plex" in apps:
        o.setdefault("plex", {})["claim"] = ui.ask(t("Plex-Claim-Token von plex.tv/claim (4 Minuten gültig; leer = später im Browser verbinden)",
                                                     "Plex claim token from plex.tv/claim (valid 4 minutes; empty = link later in the browser)"),
                                                   secret=True) or ""
    if "kuma" in apps:
        step_kuma(A)
    b = A["backup"]
    b["enabled"] = ui.yesno(t(f"Tägliches Backup (Datenbanken + Einstellungen, nicht die Mediendateien) nach {A['paths']['backup']}? "
                              "Am besten liegt das Ziel auf einer ANDEREN Platte; zusätzlich gehört eine Kopie außer Haus.\n\n"
                              "NICHT Teil dieses Kits (außerhalb des Umfangs): verschlüsselte oder externe Backups. Dieses Backup bleibt auf DIESEM Rechner, "
                              "unverschlüsselt, und enthält alle Geheimnisse (.env). Geht der Rechner oder seine Platten verloren, ist auch das Backup weg. "
                              "Bitte richte selbst eine verschlüsselte Kopie außer Haus ein, z. B. mit borg oder restic.",
                              f"Daily backup (databases + settings, not the media files) to {A['paths']['backup']}? "
                              "Ideally on a DIFFERENT disk; a copy away from home belongs on top.\n\n"
                              "NOT part of this kit (out of scope): encrypted or off-site backups. This backup stays on THIS machine, unencrypted, and contains "
                              "all secrets (.env). If the machine or its disks are lost, so is the backup. Please add an encrypted off-site copy yourself, "
                              "e.g. with borg or restic."), b.get("enabled", True))
    if b["enabled"]:
        b["keep_days"] = int(ui.ask(t("Wie viele Tage sollen Backups aufgehoben werden? (1-365)\n\nÄltere werden automatisch gelöscht. Jedes Backup enthält "
                                    "die Datenbanken und Einstellungen und ist je nach Nutzung einige hundert MB groß.",
                                    "How many days should backups be kept? (1-365)\n\nOlder ones are deleted automatically. Each backup holds the "
                                    "databases and settings and is a few hundred MB depending on use."), str(b.get("keep_days", 14)),
                                    validate=lambda v: None if v.isdigit() and 1 <= int(v) <= 365 else "1-365"))


def step_kuma(A):
    """Uptime Kuma: what to watch and where to be told. Without a notification channel an outage is only seen by looking."""
    from . import kuma
    k = A.setdefault("opts", {}).setdefault("kuma", {})
    k["monitors"] = ui.choose(
        t("Uptime Kuma überwacht, ob deine Dienste erreichbar sind (jede Minute) und zeigt es auf einer Statusseite.\n\nWas soll der Installer anlegen?",
          "Uptime Kuma checks every minute that your services answer and shows it on a status page.\n\nWhat should the installer set up?"),
        [("all", t("Alle installierten Apps überwachen (empfohlen)", "Monitor all installed apps (recommended)")),
         ("custom", t("Ich wähle die Apps selbst", "I choose the apps myself")),
         ("none", t("Nichts anlegen (leere Kuma, ich richte sie selbst ein)", "Nothing (empty Kuma, I set it up myself)"))], k.get("monitors", "all"))
    if k["monitors"] == "custom":
        opts = [(a, APPS[a]["name"]) for a in A["apps"] if APPS[a]["host"] and a != "kuma"]
        k["apps"] = ui.choose_many(t("Welche Apps überwachen? (Leertaste wählt)", "Which apps to monitor? (space selects)"), opts, k.get("apps", [a for a, _ in opts]))
    if k["monitors"] != "none":
        k["notify"] = ui.choose(
            t("Wohin soll Kuma bei einem Ausfall Bescheid sagen?\n\nOhne Kanal siehst du Ausfälle nur, wenn du die Statusseite öffnest. Alle drei Kanäle sind "
              "kostenlos; die Zugangsdaten bleiben nur auf diesem Server.\n"
              " ntfy: einfache Push-Nachrichten aufs Handy (App 'ntfy', ein frei gewähltes Thema; öffentlicher Server ntfy.sh oder eigener)\n"
              " Discord: Nachricht in einen Kanal über eine Webhook-Adresse\n"
              " Telegram: Nachricht von einem eigenen Bot (Bot-Token + Chat-ID)",
              "Where should Kuma tell you about an outage?\n\nWithout a channel you only see outages when you open the status page. All three channels are free; "
              "the credentials stay on this server only.\n"
              " ntfy: simple push messages to your phone (app 'ntfy', a topic you pick; public server ntfy.sh or your own)\n"
              " Discord: a message in a channel via a webhook address\n"
              " Telegram: a message from your own bot (bot token + chat id)"),
            [("none", t("Keinen (später selbst)", "None (later myself)")), ("ntfy", "ntfy"), ("discord", "Discord"), ("telegram", "Telegram")], k.get("notify", "none"))
        nonempty = lambda v: None if v.strip() else t("darf nicht leer sein", "must not be empty")
        if k["notify"] == "ntfy":
            k["ntfy_url"] = ui.ask(t("ntfy-Server (https://ntfy.sh ist der öffentliche)", "ntfy server (https://ntfy.sh is the public one)"), k.get("ntfy_url", "https://ntfy.sh"))
            k["ntfy_topic"] = ui.ask(t("ntfy-Thema: ein schwer zu erratender Name, z. B. portal-x7k2q9 (wer ihn kennt, kann mitlesen)",
                                       "ntfy topic: a hard-to-guess name, e.g. portal-x7k2q9 (anyone who knows it can read along)"), k.get("ntfy_topic", ""), validate=nonempty)
        elif k["notify"] == "discord":
            k["discord_webhook"] = ui.ask(t("Discord-Webhook-Adresse (Kanal > Einstellungen > Integrationen > Webhooks)", "Discord webhook URL (channel > settings > integrations > webhooks)"),
                                          k.get("discord_webhook", ""), secret=True, validate=lambda v: None if v.startswith("https://") else "https://...")
        elif k["notify"] == "telegram":
            k["tg_token"] = ui.ask(t("Telegram-Bot-Token (vom @BotFather)", "Telegram bot token (from @BotFather)"), k.get("tg_token", ""), secret=True, validate=nonempty)
            k["tg_chat"] = ui.ask(t("Telegram-Chat-ID (Zahl; z. B. über @userinfobot)", "Telegram chat id (a number; e.g. via @userinfobot)"), k.get("tg_chat", ""), validate=nonempty)
    else:
        k["notify"] = "none"


VPN_TXT = (
    "VPN-Gate für qBittorrent - warum und welche Optionen\n\n"
    "Beim Torrent sieht jeder Tracker und jeder Peer die IP, von der geladen und geteilt wird. Ohne VPN ist das deine "
    "Heim-IP (Abmahnrisiko je nach Land). Ein VPN allein reicht nicht: fällt es kurz aus, läuft der Verkehr sonst über die "
    "normale Leitung weiter (IP-Leak). Deshalb ein 'Gate', das bei VPN-Ausfall ALLES sperrt:\n\n"
    "A) gluetun + qBittorrent (empfohlen): qBittorrent hat kein eigenes Netz, es hängt im Netz des gluetun-Containers. "
    "gluetun baut das VPN auf und seine Firewall lässt nichts anderes raus. Kein VPN = kein Netz. Viele Anbieter eingebaut "
    "(Mullvad, ProtonVPN, AirVPN, PIA, ...), WireGuard oder OpenVPN, Port-Forwarding bei ProtonVPN/PIA/AirVPN.\n"
    "B) Fertiges All-in-one-Image (z. B. binhex/arch-qbittorrentvpn): VPN und Client in einem Container mit eigener "
    "iptables-Sperre. Einfacher, aber an das Image gebunden; hier nicht automatisch eingerichtet.\n"
    "C) VPN am Router / für den ganzen Server: alles geht übers VPN; Leak-Schutz hängt an der Router-Regel. Nicht empfohlen.\n"
    "D) Kein VPN: nur wenn du weißt, was du tust.\n\n"
    "Zusätzlich bindet der Installer qBittorrent an die VPN-Schnittstelle (tun0) und prüft nach der Installation, dass die "
    "IP im Container NICHT deine Heim-IP ist.",
    "VPN gate for qBittorrent - why and which options\n\n"
    "With torrents every tracker and peer sees the IP that downloads and shares. Without a VPN that is your home IP "
    "(legal risk depending on the country). A VPN alone is not enough: if it drops briefly, traffic otherwise continues "
    "over the normal line (IP leak). Hence a 'gate' that blocks EVERYTHING when the VPN is down:\n\n"
    "A) gluetun + qBittorrent (recommended): qBittorrent has no network of its own, it lives in the gluetun container's "
    "network. gluetun builds the VPN and its firewall lets nothing else out. No VPN = no network. Many providers built in "
    "(Mullvad, ProtonVPN, AirVPN, PIA, ...), WireGuard or OpenVPN, port forwarding with ProtonVPN/PIA/AirVPN.\n"
    "B) Ready all-in-one image (e.g. binhex/arch-qbittorrentvpn): VPN and client in one container with its own iptables "
    "block. Simpler, but tied to that image; not set up automatically here.\n"
    "C) VPN on the router / for the whole server: everything goes through the VPN; leak protection depends on the router "
    "rule. Not recommended.\n"
    "D) No VPN: only if you know what you are doing.\n\n"
    "On top, the installer binds qBittorrent to the VPN interface (tun0) and checks after installation that the IP inside "
    "the container is NOT your home IP.")


def vpn_settings(A, F):
    o = A.setdefault("opts", {}).setdefault("qbittorrent", {})
    ui.info(VPN_TXT[0] if ui.LANG == "de" else VPN_TXT[1], "VPN-Gate")
    o["vpn"] = ui.choose(t("Variante für qBittorrent", "Option for qBittorrent"),
                         [("gluetun", t("A) gluetun-Gate (empfohlen)", "A) gluetun gate (recommended)")),
                          ("none", t("D) Kein VPN (nicht empfohlen)", "D) No VPN (not recommended)"))], o.get("vpn", "gluetun"))
    if o["vpn"] != "gluetun":
        if not ui.yesno(t("Wirklich ohne VPN? Deine Heim-IP ist dann für alle Peers sichtbar.", "Really without a VPN? Your home IP is then visible to all peers."), False):
            o["vpn"] = "gluetun"
    if o["vpn"] == "gluetun":
        o["provider"] = ui.ask(t("VPN-Anbieter, wie gluetun ihn nennt (mullvad, protonvpn, airvpn, private internet access, ... "
                                 "oder custom). Leer = später mit 'portal-ctl vpn' eintragen; bis dahin bleibt qBittorrent ohne Netz.",
                                 "VPN provider as gluetun names it (mullvad, protonvpn, airvpn, private internet access, ... or custom). "
                                 "Empty = add later with 'portal-ctl vpn'; until then qBittorrent stays without network."),
                               o.get("provider", ""))
        if o["provider"]:
            o["type"] = ui.choose(t("Verbindungsart des VPN-Anbieters. WireGuard ist schneller und einfacher (empfohlen); OpenVPN nur, wenn der "
                                    "Anbieter nichts anderes bietet.", "Connection type of the VPN provider. WireGuard is faster and simpler (recommended); "
                                    "OpenVPN only if the provider offers nothing else."), [("wireguard", "WireGuard"), ("openvpn", "OpenVPN")], o.get("type", "wireguard"))
            if o["type"] == "wireguard":
                o["wg_key"] = ui.ask(t("WireGuard Private Key (verborgen; aus der Konfigurationsdatei des Anbieters)",
                                       "WireGuard private key (hidden; from the provider's config file)"), secret=True) or o.get("wg_key", "")
                o["wg_addr"] = ui.ask(t("WireGuard-Adresse (Address) aus der Konfigurationsdatei des Anbieters, z. B. 10.64.12.34/32.\nSie steht im Abschnitt [Interface]; "
                                  "bei manchen Anbietern auch mit IPv6, dann nur den IPv4-Teil.",
                                  "WireGuard address (Address) from the provider's config file, e.g. 10.64.12.34/32.\nIt is in the [Interface] section; some "
                                  "providers add an IPv6 one, then use only the IPv4 part."), o.get("wg_addr", ""))
            else:
                o["ovpn_user"] = ui.ask(t("OpenVPN-Benutzername. Bei vielen Anbietern ein eigener Zugang (nicht der Konto-Login); steht auf der "
                                          "OpenVPN-Seite des Anbieters.", "OpenVPN user name. With many providers a separate credential (not the account login); "
                                          "shown on the provider's OpenVPN page."), o.get("ovpn_user", ""))
                o["ovpn_pass"] = ui.ask(t("OpenVPN-Passwort (verborgen). Leer lassen = bisherigen Wert behalten.", "OpenVPN password (hidden). Leave empty to keep the "
                                          "current value."), secret=True) or o.get("ovpn_pass", "")
            o["countries"] = ui.ask(t("Server-Länder für das VPN, englische Namen mit Komma, z. B. Switzerland,Netherlands. Leer = der Anbieter wählt.\n\nNähere Länder sind schneller; "
                                       "Länder mit gutem Datenschutz und ohne Vorratsdatenspeicherung sind für Torrents vorzuziehen.",
                                       "Server countries for the VPN, English names separated by commas, e.g. Switzerland,Netherlands. Empty = the provider chooses.\n\n"
                                       "Nearer countries are faster; prefer countries with strong privacy law for torrents."),
                                    o.get("countries", ""))
            o["portforward"] = ui.yesno(t("Port-Forwarding des Anbieters nutzen (nur ProtonVPN/PIA; besser fürs Seeden)?",
                                          "Use the provider's port forwarding (ProtonVPN/PIA only; better for seeding)?"),
                                        o.get("portforward", o["provider"] in ("protonvpn", "private internet access")))


# ---------------------------------------------------------------------------- summary with edit loop
SECTIONS = [("lang", step_lang), ("usecases", step_usecases), ("apps", step_apps), ("access", step_access),
            ("domain", step_domain), ("security", step_security), ("network", step_network), ("groups", step_groups), ("users", step_users), ("settings", step_settings)]
TITLES = {"security": ("Sicherheit: zweiter Faktor (MFA)", "Security: second factor (MFA)"), "system": ("Systemprüfung", "System check"), "lang": ("Sprache", "Language"), "usecases": ("Use-Cases", "Use cases"), "apps": ("Apps", "Apps"),
          "domain": ("Domain und Namen", "Domain and names"), "access": ("Zugang von außen", "Access from outside"),
          "network": ("Netzwerk und Speicher", "Network and storage"), "groups": ("Gruppen: wer sieht welche App", "Groups: who sees which app"), "users": ("Personen", "People"),
          "settings": ("App-Einstellungen, VPN, Backup", "App settings, VPN, backup")}


def summary(A):
    acc = {"cloudflare": "Cloudflare Tunnel", "proxy": t("Eigener Reverse-Proxy", "Own reverse proxy"), "lan": t("Nur Heimnetz/VPN", "Home network/VPN only")}
    L = [f"{t('Domain', 'Domain')}: {A['domain']}   Portal: https://{A['portal_host']}.{A['domain']}",
         f"{t('Zugang', 'Access')}: {acc[A['access']]}" + (f", DynDNS: {A['ddns']}" if A["access"] == "proxy" else "")
         + (t(", Tunnel-Token: gesetzt", ", tunnel token: set") if A.get("cf_tunnel_token") else ""),
         f"LAN: {A['lan_ip']} ({A['lan_subnet']})", ""]
    for k in A["apps"]:
        a = APPS[k]
        host = f"{A['hosts'].get(k) or a['host']}.{A['domain']}" if a["host"] else "-"
        ex = A["exposure"].get(k, "lan")
        L.append(f"  {a['name']:<20} {host:<34} {'Internet' if ex == 'public' else t('Heimnetz', 'home')}  {a['integ']}")
    L.append("")
    L.append("MFA: " + (t("Pflicht für alle", "required for everyone") if A.get("mfa", "required") == "required"
                         else t("OPTIONAL (nicht erzwungen)", "OPTIONAL (not enforced)")))
    L.append(t("Gruppen (Admins sehen alles):", "Groups (admins see everything):"))
    L += ["  " + l for l in _group_lines(A).splitlines()]
    free = [APPS[k]["name"] for k in groups.unassigned(A)]
    if free:
        L.append(t("  In keiner Gruppe, nur Admins: ", "  In no group, admins only: ") + ", ".join(free))
    L.append(t("Personen: ", "People: ") + "; ".join(f"{u['username']} ({_who(A, u)})" for u in A["users"]))
    q = A.get("opts", {}).get("qbittorrent")
    if q:
        L.append("qBittorrent: " + ({"gluetun": f"VPN-Gate gluetun, {q.get('provider') or t('Anbieter fehlt noch', 'provider still missing')}",
                                     "none": t("OHNE VPN", "WITHOUT VPN")}[q.get("vpn", "gluetun")]))
    for app in ("sonarr", "radarr"):
        if app in A.get("opts", {}):
            L.append(f"{APPS[app]['name']}: {TRASH[app][A['opts'][app]['profile']][1]}")
    kk = A.get("opts", {}).get("kuma")
    if kk and "kuma" in A["apps"]:
        L.append("Uptime Kuma: " + {"all": t("alle Apps", "all apps"), "custom": t("eigene Auswahl", "own selection"), "none": t("keine Monitore", "no monitors")}[kk.get("monitors", "all")]
                 + (f", {t('Benachrichtigung', 'notification')}: {kk.get('notify', 'none')}" if kk.get("monitors") != "none" else ""))
    L.append(t("Backup: ", "Backup: ") + (f"{A['paths']['backup']}, {A['backup']['keep_days']} " + t("Tage", "days") if A["backup"]["enabled"] else t("aus", "off")))
    need = 1200 + sum(APPS[k]["ram"] for k in A["apps"])
    L.append(f"RAM: ~{need} MB / {A['ram']} MB")
    return "\n".join(L)


def run(args):
    F = facts()
    A = defaults(F)
    if os.path.exists(ANSWERS):
        with open(ANSWERS) as f:
            A.update(json.load(f))
    if args.answers:
        with open(args.answers) as f:
            B = json.load(f)
        A.update(B)
        if "groups" in B:          # groups given in the file are the owner's own: never replaced by the suggestions of a saved answers file
            A["groups_auto"] = bool(B.get("groups_auto", False))
    A["arch"], A["ram"] = F["arch"], F["ram"]
    groups.normalize(A)              # old role-based answers (admin/family/media) become groups; see kit/groups.py
    ui.set_lang(A["lang"])
    if args.answers and args.yes:
        problems = validate(A)
        if problems:
            sys.exit("answers file: " + "; ".join(problems))
        if not confirm_identity_change(A, False):
            sys.exit(t("Domain/Zugang/Namen wurden nach der Installation geändert. Das bricht Passkeys, Geräte und Apps; "
                       "mit \"accept_identity_change\": true in der Antwortdatei bestätigen.",
                       "Domain/access/names changed after the installation. This breaks passkeys, devices and apps; "
                       "confirm with \"accept_identity_change\": true in the answers file."))
        save(A)
        return A
    if not os.path.exists(ANSWERS) or not args.edit:     # first run: walk through every step once
        i = 0
        steps = [("lang", step_lang), ("system", step_system)] + SECTIONS[1:]
        while i < len(steps):
            try:
                ui.set_step(t(f"Schritt {i + 1}/{len(steps)}: ", f"Step {i + 1}/{len(steps)}: ")
                            + (TITLES[steps[i][0]][0] if ui.LANG == "de" else TITLES[steps[i][0]][1]))
                steps[i][1](A, F)
                i += 1
            except Back:
                i = max(0, i - 1)
    while True:                                               # final confirmation with edit loop
        problems = validate(A)
        items = [("install", t(">> Installieren", ">> Install"))] if not problems else []
        items += [(k, t("Ändern: ", "Change: ") + (TITLES[k][0] if ui.LANG == "de" else TITLES[k][1])) for k, _ in SECTIONS]
        items += [("save", t("Speichern und beenden (ohne Installation)", "Save and quit (no installation)")),
                  ("quit", t("Abbrechen ohne Speichern", "Cancel without saving"))]
        head = t("Zusammenfassung - bitte prüfen. Unten jeden Abschnitt ändern.\n\n", "Summary - please check. Change any section below.\n\n")
        if problems:
            head += "!! " + "\n!! ".join(problems) + "\n\n"
        ui.set_step(t("Zusammenfassung", "Summary"))
        try:
            act = ui.menu(head + summary(A), items, "install" if not problems else "apps")
        except Back:
            act = "quit"
        if act == "install" and not confirm_identity_change(A):
            continue
        if act == "install":
            if ui.yesno(t("Jetzt installieren? Ab hier wird das System verändert (Docker, Dateien unter /opt/portal und "
                          f"{os.path.dirname(A['paths']['appdata'])}, Container).", "Install now? From here on the system is changed "
                          f"(Docker, files under /opt/portal and {os.path.dirname(A['paths']['appdata'])}, containers)."), True):
                save(A)
                return A
        elif act == "save":
            save(A)
            print(t(f"Gespeichert in {ANSWERS}. Weiter mit: portal-setup --edit", f"Saved to {ANSWERS}. Continue with: portal-setup --edit"))
            sys.exit(0)
        elif act == "quit":
            sys.exit(1)
        else:
            try:
                ui.set_step(t("Ändern: ", "Change: ") + (TITLES[act][0] if ui.LANG == "de" else TITLES[act][1]))
                dict(SECTIONS)[act](A, F)
            except Back:
                pass


def identity(A):
    """What the installed portal is bound to. Changing any of it later is NOT a harmless edit (see change_warning)."""
    return {"domain": A.get("domain"), "portal_host": A.get("portal_host"), "access": A.get("access"), "hosts": A.get("hosts", {})}


def identity_changes(A):
    inst = A.get("installed")
    if not inst:
        return []
    cur = identity(A)
    return [k for k in cur if cur[k] != inst.get(k)]


def change_warning(A):
    ch = identity_changes(A)
    inst = A["installed"]
    what = ", ".join(f"{k}: {inst.get(k)} -> {identity(A)[k]}" for k in ch)
    return t(
        f"ACHTUNG: Du änderst, woran das laufende Portal gebunden ist ({what}).\n\n"
        "Das Kit richtet danach neu aus, was sich korrigieren lässt: Zertifikate, Caddy, die Anmelde-Adressen (Redirect-URIs) aller Apps, Nextcloud "
        "(vertrauenswürdige Domains), Immich, DNS-Einträge. NICHT korrigierbar:\n"
        " - Passkeys/Sicherheitsschlüssel gelten nur für die alte Domain: alle müssen einen neuen zweiten Faktor einrichten "
        "(portal-ctl recover <benutzer> gibt jedem einen neuen Link).\n"
        " - Alle Geräte und Handy-Apps (Nextcloud, Immich, Bitwarden, Jellyfin ...) müssen mit der neuen Adresse neu angemeldet werden; Lesezeichen sind ungültig.\n"
        " - Bei Heimnetz-Zugang (eigene CA) bleibt das Stammzertifikat gleich; bei einer neuen Zugangsart prüfe die Hinweise im Bericht.\n"
        " - Time-Machine- und andere Freigaben nutzen die IP, nicht den Namen.\n"
        " - Angemeldete Sitzungen laufen ab. Die alten Einträge (Zonen, Marke) bleiben stehen und stören nicht.\n\n"
        "Vorher wird ein Backup gemacht (portal-ctl backup). Wirklich fortfahren?",
        f"WARNING: you are changing what the running portal is bound to ({what}).\n\n"
        "Afterwards the kit re-aligns what can be corrected: certificates, Caddy, the sign-in addresses (redirect URIs) of every app, Nextcloud "
        "(trusted domains), Immich, DNS records. NOT correctable:\n"
        " - Passkeys/security keys only work for the old domain: everybody has to enrol a new second factor "
        "(portal-ctl recover <user> gives each person a new link).\n"
        " - All devices and phone apps (Nextcloud, Immich, Bitwarden, Jellyfin ...) must sign in again with the new address; bookmarks are void.\n"
        " - With home-network access (own CA) the root certificate stays the same; with a new access mode check the notes in the report.\n"
        " - Time Machine and other shares use the IP, not the name.\n"
        " - Signed-in sessions expire. The old entries (zones, brand) stay and do no harm.\n\n"
        "A backup is made first (portal-ctl backup). Really continue?")


def confirm_identity_change(A, interactive=True):
    """True when there is no change, or the person accepted it (dialog, default NO; unattended: needs "accept_identity_change": true in the answers)."""
    if not identity_changes(A):
        return True
    if interactive:
        return ui.yesno(change_warning(A), False)
    return bool(A.get("accept_identity_change"))


def validate(A):
    p = []
    if not RE_DOMAIN.match(A.get("domain", "")):
        p.append(t("Domain fehlt oder ist ungültig", "domain missing or invalid"))
    elif A.get("access") != "lan" and A["domain"].endswith(LOCAL_SUFFIXES):
        p.append(t("Für Zugang aus dem Internet ist eine echte Domain nötig", "internet access needs a real domain"))
    groups.normalize(A)
    p += groups.problems(A, t)
    if not A.get("lan_ip"):
        p.append(t("LAN-Adresse fehlt", "LAN address missing"))
    if sum(1 for a in A.get("apps", []) if a in DNS_APPS) > 1:
        p.append(t("Pi-hole und Technitium zusammen gehen nicht (beide brauchen Port 53): nur einen DNS-Dienst wählen",
                   "Pi-hole and Technitium cannot run together (both need port 53): choose one DNS service"))
    for k in A.get("apps", []):
        if k not in APPS:
            p.append(f"unknown app {k}")
        elif A["arch"] not in APPS[k]["arch"]:
            p.append(f"{k}: no image for {A['arch']}")
    if A.get("access") == "proxy" and not RE_MAIL.match(A.get("acme_email", "")):
        p.append(t("E-Mail für Let's Encrypt fehlt", "e-mail for Let's Encrypt missing"))
    hosts = [A["hosts"].get(k) or APPS[k]["host"] for k in A.get("apps", []) if k in APPS and APPS[k]["host"]] + [A["portal_host"]]
    if len(hosts) != len(set(hosts)):
        p.append(t("zwei Apps haben denselben Unternamen", "two apps share a sub-name"))
    return p


def save(A):
    os.makedirs(STACK, exist_ok=True)
    tmp = ANSWERS + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(A, f, indent=2, ensure_ascii=False)
    os.replace(tmp, ANSWERS)
