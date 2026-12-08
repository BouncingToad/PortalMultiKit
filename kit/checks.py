"""portal-ctl test [--deep]: after the installation, checks that the SETTINGS really took effect, not only that containers run.

Result classes:  PASS  works as configured
                 WARN  works, but something needs attention (an empty indexer list, a leftover health warning ...)
                 FAIL  configured but does not work (the portal or an app will misbehave)
                 INFO  a manual first-run step that the kit cannot do for you (Jellyfin wizard, Plex sign-in ...)
Nothing here changes the installation. --deep adds slower or more intrusive checks (runs a real backup, tests the home-network lock from a
throwaway network, restores nothing). No secret is ever printed: checks print states and counts only.
"""
import json
import os
import re
import socket
import struct
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

from . import groups, install
from .catalog import APPS
from .install import run, cip, http
from .render import ARR_PORTS, load_env, Ctx
from .ui import t
from .versions import IMG

R = []
GREEN, YELLOW, RED, BLUE, OFF = "\033[32m", "\033[33m", "\033[31m", "\033[36m", "\033[0m"


def add(status, group, name, detail=""):
    R.append((status, group, name, detail))


def PASS(g, n, d=""): add("PASS", g, n, d)
def WARN(g, n, d=""): add("WARN", g, n, d)
def FAIL(g, n, d=""): add("FAIL", g, n, d)
def INFO(g, n, d=""): add("INFO", g, n, d)


def guard(group):
    """A crashing check must show up as a FAIL of that group, not end the run."""
    def deco(fn):
        def w(*a, **k):
            try:
                fn(*a, **k)
            except Exception as e:      # noqa
                FAIL(group, t("Prüfung selbst fehlgeschlagen", "check itself failed"), f"{type(e).__name__}: {str(e)[:160]}")
        return w
    return deco


def sh(cmd, timeout=60):
    p = subprocess.run(cmd, shell=isinstance(cmd, str), capture_output=True, text=True, timeout=timeout)
    return (p.stdout + p.stderr).strip(), p.returncode


def dx(container, *cmd, user=None, timeout=60, env=None):
    a = ["docker", "exec"] + (["-u", user] if user else []) + [x for k, v in (env or {}).items() for x in ("-e", f"{k}={v}")] + [container] + list(cmd)
    return sh(a, timeout)


def running(name):
    """Up AND not reported unhealthy/restarting (a container in a restart loop is listed by docker ps too)."""
    out = run(["docker", "inspect", "-f", "{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}", name], check=False).strip()
    return out.startswith("running") and "unhealthy" not in out


def post_form(url, form, timeout=20):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(form).encode(), method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")


# ---------------------------------------------------------------------------- core
@guard("core")
def core(A, ctx, env):
    for attempt in range(7):      # slow starters (Paperless, Nextcloud) report "unhealthy" for a while after a (re)start: ask again before calling it a failure
        cs = [l.split("|") for l in run("docker ps -a --filter label=com.docker.compose.project=portal --format '{{.Names}}|{{.Status}}'").splitlines() if l]
        bad = [n for n, s in cs if "Restarting" in s or "Exited" in s or "unhealthy" in s]
        if not bad or attempt == 6:
            break
        time.sleep(20)
    has_vpn = bool(A.get("opts", {}).get("qbittorrent", {}).get("provider"))
    off = ({"gluetun", "qbittorrent"} if not has_vpn else set()) | ({"cloudflared"} if not env.get("CF_TUNNEL_TOKEN") else set())
    off &= set(bad)
    real = [n for n in bad if n not in off]
    (FAIL if real else PASS)("core", t("Alle Container laufen", "All containers run"), ", ".join(real) if real else f"{len(cs)}")
    for n in off:
        INFO("core", f"{n} " + t("ist aus: Zugangsdaten fehlen noch (portal-ctl vpn / tunnel)", "is off: credentials still missing (portal-ctl vpn / tunnel)"))
    compose = open(f"{install.STACK}/compose.yaml").read()
    lat = [l.split("image:")[1].strip().strip('"') for l in compose.splitlines() if "image:" in l and (l.strip().endswith(':latest"') or ":" not in l.split("image:")[1])]
    (FAIL if lat else PASS)("core", t("Alle Images auf feste Versionen gesetzt", "All images pinned to fixed versions"), ", ".join(lat))
    for label, path in (("appdata", ctx.appdata), ("files", ctx.files), ("data", ctx.data), ("backup", A["paths"]["backup"])):
        if os.path.isdir(path):
            st = os.statvfs(path)
            free = st.f_bavail / max(1, st.f_blocks) * 100
            (WARN if free < 10 else PASS)("core", t(f"Freier Platz {label}", f"Free space {label}"), f"{free:.0f}% ({st.f_bavail * st.f_frsize // 2**30} GB)")
    if A["access"] == "cloudflare":
        if env.get("CF_TUNNEL_TOKEN"):
            (PASS if running("cloudflared") else FAIL)("core", t("Cloudflare-Tunnel läuft", "Cloudflare tunnel runs"))
        else:
            INFO("core", t("Cloudflare-Tunnel-Token fehlt noch (portal-ctl tunnel)", "Cloudflare tunnel token still missing (portal-ctl tunnel)"))


# ---------------------------------------------------------------------------- Authentik
AK_CHECK = r'''
import json
from authentik.blueprints.models import BlueprintInstance
from authentik.core.models import User, Application, Group
from authentik.brands.models import Brand
from authentik.policies.models import PolicyBinding
from authentik.flows.models import Flow
from authentik.stages.authenticator_validate.models import AuthenticatorValidateStage
out = {}
out["blueprints"] = {b.path: b.status for b in BlueprintInstance.objects.filter(path__startswith="custom/")}
out["users"] = {u.username: {"active": u.is_active, "groups": sorted(g.name for g in u.ak_groups.all())} for u in User.objects.filter(type="internal")}
out["apps"] = sorted(Application.objects.values_list("slug", flat=True))
out["kit_groups"] = sorted(g.name for g in Group.objects.all() if g.name in ("portal-admins", "portal-family", "portal-media") or (g.attributes or {}).get("portal_kit") is True)
out["bind"] = {a.slug: sorted(b.group.name for b in PolicyBinding.objects.filter(target=a, group__isnull=False).select_related("group")) for a in Application.objects.all()}
flow = Flow.objects.filter(slug="default-authentication-flow").first()
out["rep"] = bool(flow and PolicyBinding.objects.filter(target=flow, policy__name="portal-reputation-ip").exists())
out["brands"] = {b.domain: (b.flow_recovery.slug if b.flow_recovery else None) for b in Brand.objects.all()}
out["mfa"] = {s.name: s.not_configured_action for s in AuthenticatorValidateStage.objects.all()}
print("RESULT " + json.dumps(out))
'''


@guard("authentik")
def authentik(A, ctx, env):
    g = "authentik"
    for i in range(5):
        r = install.ak_shell(AK_CHECK)
        bad = {k: v for k, v in r["blueprints"].items() if v != "successful"}
        if not bad:
            break
        time.sleep(15)
    (FAIL if bad else PASS)(g, t("Blueprints angewendet", "Blueprints applied"), f"{len(r['blueprints'])} " + (str(bad) if bad else ""))
    kit = set(r.get("kit_groups", []))
    for u in A["users"]:              # each person: exactly the kit groups the answers give them (other groups are not the kit's business)
        x = r["users"].get(u["username"])
        name = t(f"Benutzer {u['username']}: aktiv, Gruppen wie in den Antworten", f"User {u['username']}: active, groups as in the answers")
        want = set(groups.user_groups(u))
        have = set(x["groups"]) & kit if x else set()
        if not x or not x["active"] or want - have:
            FAIL(g, name, f"{t('fehlt', 'missing')}: {sorted(want - have)}" if x and x["active"] else str(x))
        elif have - want:
            WARN(g, name, t(f"zusätzlich: {sorted(have - want)} (portal-ctl apply nimmt sie heraus)", f"extra: {sorted(have - want)} (portal-ctl apply removes them)"))
        else:
            PASS(g, name, ", ".join(sorted(want)))
    bad = []                          # each app: opened by exactly the kit groups the answers give it (admins + the groups that have it)
    for k, want in groups.bindings(A).items():
        have = set(r.get("bind", {}).get(k, [])) & kit
        if k in r["apps"] and have != set(want):
            bad.append(f"{k}: +{sorted(have - set(want))} -{sorted(set(want) - have)}")
    (FAIL if bad else PASS)(g, t("Jede App ist genau für Admins und ihre Gruppen freigegeben", "Every app is open to exactly the admins and its groups"), "; ".join(bad))
    ak = r["users"].get("akadmin")
    (PASS if not ak or not ak["active"] else FAIL)(g, t("Standard-Konto akadmin ist deaktiviert", "Default account akadmin is disabled"))
    (PASS if r["rep"] else FAIL)(g, t("Login-Sperre nach Fehlversuchen aktiv", "Login lock after failed attempts is active"))
    fl = r["brands"].get(ctx.fqdn("portal"))
    (PASS if fl else FAIL)(g, t("Einrichtungs-/Wiederherstellungs-Ablauf an der Portal-Marke", "Onboarding/recovery flow on the portal brand"), fl or "none")
    want = "configure" if A.get("mfa", "required") == "required" else "skip"
    acts = set(r["mfa"].values())
    (PASS if want in acts else FAIL)(g, t(f"Zweiter Faktor: {want}", f"Second factor: {want}"), str(r["mfa"]))
    missing = [k for k in A["apps"] if APPS[k]["integ"] != "infra" and APPS[k]["host"] and k not in r["apps"]]
    (FAIL if missing else PASS)(g, t("Jede App hat ihre Kachel im Portal", "Every app has its tile in the portal"), ", ".join(missing))
    # OIDC: the right client id + secret? The token endpoint answers a bogus code differently: invalid_grant = client accepted, invalid_client = wrong secret
    ak_ip = cip("authentik-server")
    for k in A["apps"]:
        a = APPS[k]
        if a["integ"] != "oidc":
            continue
        red = (a.get("redirects") or ["/"])[0]
        st, body = post_form(f"http://{ak_ip}:9000/application/o/token/",
                             {"grant_type": "authorization_code", "code": "portal-test", "redirect_uri": f"https://{ctx.fqdn(k)}{red}",
                              "client_id": k, "client_secret": env.get(f"OIDC_SECRET_{k.upper().replace('-', '_')}", "")})
        err = ""
        try:
            err = json.loads(body).get("error", "")
        except ValueError:
            pass
        (PASS if err == "invalid_grant" else FAIL)(g, t(f"SSO-Schlüssel {a['name']} stimmt (Client-ID + Secret)", f"SSO key {a['name']} correct (client id + secret)"), err or f"HTTP {st}")


# ---------------------------------------------------------------------------- reachable as the apps see it
@guard("sso-path")
def back_channel(A, ctx, env):
    """The apps call the portal INSIDE Docker (name -> Caddy, own certificate). That is what keeps sign-in alive without internet or tunnel."""
    g = "sso-path"
    url = f"https://{ctx.fqdn('portal')}/application/o/%s/.well-known/openid-configuration"
    for k in A["apps"]:
        a = APPS[k]
        if a["integ"] != "oidc" or not running(k if k != "immich" else "immich-server"):
            continue
        c = k if k != "immich" else "immich-server"
        u = url % k
        py = ("import urllib.request;print(urllib.request.urlopen('%s',timeout=15).status)" % u)
        out, rc = dx(c, "python3", "-c", py, env={"SSL_CERT_FILE": "/portal-ca/bundle.crt"} if ctx.internal_ca else None)
        if rc != 0 and ("executable file not found" in out or "not found" in out[:80]):
            cacert = ["--cacert", "/portal-ca/bundle.crt"] if ctx.internal_ca else []
            out, rc = dx(c, "curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "-m", "15", *cacert, u)
            if rc != 0 and "not found" in out[:80]:
                out, rc = dx(c, "wget", "-q", "-O", "/dev/null", "-T", "15", *(["--ca-certificate=/portal-ca/bundle.crt"] if ctx.internal_ca else []), u)
                out = "200" if rc == 0 else out
        if "executable file not found" in out or "not found" in out[:60] or "OCI runtime" in out:
            INFO(g, t(f"{a['name']}: kein Werkzeug im Container zum Testen", f"{a['name']}: no tool in the container to test with"))
            continue
        (PASS if out.strip().endswith("200") else FAIL)(g, t(f"{a['name']} erreicht den Portal-Login von innen (Name + Zertifikat)", f"{a['name']} reaches the portal login from inside (name + certificate)"), out.strip()[-120:])


# ---------------------------------------------------------------------------- Nextcloud / Immich
@guard("nextcloud")
def nextcloud(A, ctx, env):
    g = "nextcloud"
    occ = lambda *a: dx("nextcloud", "php", "occ", *a, user="www-data")[0]
    (PASS if "installed: true" in occ("status") else FAIL)(g, t("Nextcloud ist installiert", "Nextcloud is installed"))
    mode = occ("config:app:get", "core", "backgroundjobs_mode").strip()
    (PASS if mode == "cron" else WARN)(g, t("Hintergrundjobs per Cron", "Background jobs via cron"), mode)
    prov = occ("user_oidc:provider")
    ok = "nextcloud" in prov and ctx.fqdn("portal") in prov
    (PASS if ok else FAIL)(g, t("SSO-Anbieter 'portal' eingetragen", "SSO provider 'portal' registered"), "" if ok else prov[-120:])
    lr = occ("config:system:get", "allow_local_remote_servers").strip()
    (PASS if lr in ("true", "1") else FAIL)(g, t("Nextcloud darf das Portal im Heimnetz erreichen (allow_local_remote_servers)", "Nextcloud may reach the portal on the home network (allow_local_remote_servers)"), lr)
    td = occ("config:system:get", "trusted_domains")
    (PASS if ctx.fqdn("nextcloud") in td.split() else FAIL)(g, t("Vertrauenswürdige Domain stimmt", "Trusted domain is right"), td.replace("\n", ","))
    ow = occ("config:system:get", "overwritehost").strip()
    (PASS if ow == ctx.fqdn("nextcloud") else FAIL)(g, t("overwritehost stimmt", "overwritehost is right"), ow)
    if ctx.internal_ca:
        certs = occ("security:certificates")
        (PASS if "root.crt" in certs else FAIL)(g, t("Portal-Stammzertifikat importiert", "Portal root certificate imported"))
    cap = occ("app:list", "--output=json")
    try:
        en = json.loads(cap).get("enabled", {})
        miss = [x for x in ("user_oidc", "twofactor_totp", "calendar", "contacts") if x not in en]
        (FAIL if miss else PASS)(g, t("Apps aktiviert (SSO, TOTP, Kalender, Kontakte)", "Apps enabled (SSO, TOTP, calendar, contacts)"), ", ".join(miss))
    except ValueError:
        WARN(g, t("App-Liste nicht lesbar", "app list unreadable"))


@guard("immich")
def immich(A, ctx, env):
    g = "immich"
    api = f"http://{cip('immich-server')}:2283/api"
    admin = groups.first_admin(A)
    tok = http(f"{api}/auth/login", {"email": admin["email"], "password": env["IMMICH_ADMIN_PASS"]})["accessToken"]
    H = {"Authorization": f"Bearer {tok}"}
    PASS(g, t("Admin-Login mit dem erzeugten Passwort", "Admin login with the generated password"))
    cfg = http(f"{api}/system-config", headers=H)
    o = cfg["oauth"]
    good = o["enabled"] and o["clientId"] == "immich" and o["issuerUrl"].startswith(f"https://{ctx.fqdn('portal')}/")
    (PASS if good else FAIL)(g, t("SSO eingeschaltet, Aussteller zeigt auf das Portal", "SSO on, issuer points at the portal"), o.get("issuerUrl", ""))
    (PASS if cfg["server"]["externalDomain"] == f"https://{ctx.fqdn('immich')}" else FAIL)(g, t("Externe Adresse stimmt", "External address is right"), cfg["server"]["externalDomain"])
    if running("immich-ml"):
        ml = cfg.get("machineLearning", {})
        (PASS if ml.get("enabled") and ml.get("urls") == ["http://immich-ml:3003"] else FAIL)(
            g, t("Immich kennt den ML-Container (sonst scheitern Smart-Suche und Gesichter)", "Immich knows the ML container (otherwise smart search and faces fail)"), str(ml.get("urls")))
        # through immich-server itself (name resolution and network as Immich sees them): a 500 here is what users get
        try:
            http(f"{api}/search/smart", {"query": "portal test"}, headers=H, timeout=180)
            PASS(g, t("Smart-Suche funktioniert (Immich erreicht den ML-Container)", "Smart search works (Immich reaches the ML container)"))
        except Exception as e:
            FAIL(g, t("Smart-Suche scheitert (Immich erreicht den ML-Container nicht)", "Smart search fails (Immich does not reach the ML container)"), str(e)[:120])
    try:
        r = http(f"{api}/oauth/authorize", {"redirectUri": f"https://{ctx.fqdn('immich')}/auth/login"}, timeout=30)
        u = r.get("url", "") if isinstance(r, dict) else ""
        (PASS if ctx.fqdn("portal") in u else FAIL)(g, t("Immich erreicht den Portal-Aussteller (SSO-Start)", "Immich reaches the portal issuer (SSO start)"), u[:80])
    except Exception as e:
        FAIL(g, t("Immich erreicht den Portal-Aussteller nicht (SSO-Start)", "Immich does not reach the portal issuer (SSO start)"), str(e)[:120])
    have = {u["email"] for u in http(f"{api}/admin/users", headers=H)}
    miss = [u["username"] for u in A["users"] if groups.has_access(A, u, "immich") and u["email"] not in have]
    (FAIL if miss else PASS)(g, t("Immich-Benutzer vorhanden (Zuordnung per E-Mail)", "Immich users exist (matched by e-mail)"), ", ".join(miss))


# ---------------------------------------------------------------------------- *arr, qBittorrent, VPN gate
@guard("arr")
def arr(A, ctx, env):
    g = "arr"
    present = [k for k in ARR_PORTS if k in A["apps"]]
    ver = {"sonarr": "v3", "radarr": "v3", "lidarr": "v1", "prowlarr": "v1"}
    key = {k: env[f"{k.upper()}_API_KEY"] for k in present}
    ip = {k: cip(k) for k in present}

    def api(k, path, data=None, method=None):
        return http(f"http://{ip[k]}:{ARR_PORTS[k]}/api/{ver[k]}/{path}", data, headers={"X-Api-Key": key[k]}, method=method)

    def testall(k, what):
        """The app's own connection test of every saved entry: [] when all pass, else the failures."""
        try:
            res = api(k, f"{what}/testall", {}, "POST")
        except urllib.error.HTTPError as e:
            return [str(e)[:160]]
        return [f"{x.get('id')}: " + "; ".join(v.get("errorMessage", "") for v in x.get("validationFailures", []))[:160]
                for x in (res or []) if not x.get("isValid", True)]
    roots = {"sonarr": "/data/media/tv", "radarr": "/data/media/movies", "lidarr": "/data/media/music"}
    for k in present:
        try:
            api(k, "system/status")
            PASS(g, t(f"{k}: API-Schlüssel aus .env gilt", f"{k}: API key from .env works"))
        except Exception as e:
            FAIL(g, t(f"{k}: API nicht erreichbar", f"{k}: API not reachable"), str(e)[:100])
            continue
        if k in roots:
            rf = [r["path"].rstrip("/") for r in api(k, "rootfolder")]
            (PASS if roots[k] in rf else FAIL)(g, f"{k}: " + t(f"Wurzelordner {roots[k]}", f"root folder {roots[k]}"), ",".join(rf))
            if "qbittorrent" in A["apps"]:
                dc = [d for d in api(k, "downloadclient") if d["implementation"] == "QBittorrent"]
                lbl = f"{k}: " + t("Download-Client qBittorrent verbunden", "download client qBittorrent connected")
                if dc and running("qbittorrent"):
                    bad = testall(k, "downloadclient")
                    (FAIL if bad else PASS)(g, lbl, "; ".join(bad) if bad else t("Verbindungstest ok", "connection test ok"))
                elif dc:
                    INFO(g, lbl, t("eingetragen, qBittorrent läuft nicht (VPN fehlt?)", "registered, qBittorrent not running (VPN missing?)"))
                elif not running("qbittorrent"):      # without a VPN provider the gate stays closed on purpose: not a failure, a to-do
                    INFO(g, lbl, t("noch nicht: VPN-Anbieter fehlt (portal-ctl vpn, dann portal-ctl apply)", "not yet: VPN provider missing (portal-ctl vpn, then portal-ctl apply)"))
                else:
                    FAIL(g, lbl, t("fehlt (portal-ctl apply)", "missing (portal-ctl apply)"))
        for h in api(k, "health"):
            if h.get("type") in ("warning", "error"):
                msg = h.get("message", "")[:140]
                # not-yet-done manual steps are INFO, everything else a warning of the app itself
                (INFO if any(x in msg.lower() for x in ("no indexers available", "no indexers enabled", "no download client", "root folder", "allowed hosts")) else WARN)(g, f"{k}: {msg}")
    if "prowlarr" in present:
        apps = {a["implementation"]: a.get("syncLevel") for a in api("prowlarr", "applications")}
        for k in ("sonarr", "radarr", "lidarr"):
            if k in present:
                (PASS if apps.get(k.capitalize()) == "fullSync" else FAIL)(g, f"prowlarr -> {k}", str(apps.get(k.capitalize())))
        if apps:
            bad = testall("prowlarr", "applications")
            (FAIL if bad else PASS)(g, t("Prowlarr erreicht die *arr-Apps (Verbindungstest)", "Prowlarr reaches the *arr apps (connection test)"), "; ".join(bad))
        n = len(api("prowlarr", "indexer"))
        (PASS if n else INFO)(g, t("Prowlarr: Indexer eingetragen", "Prowlarr: indexers added"),
                              str(n) if n else t("noch keine: bitte eigene Indexer eintragen", "none yet: please add your own indexers"))
        if "flaresolverr" in A["apps"]:
            px = api("prowlarr", "indexerProxy")
            bad = testall("prowlarr", "indexerProxy") if px else ["missing"]
            (FAIL if bad else PASS)(g, t("Prowlarr: FlareSolverr eingetragen und erreichbar", "Prowlarr: FlareSolverr registered and reachable"), "; ".join(bad))
    if "recyclarr" in A["apps"]:
        for k in ("sonarr", "radarr"):
            if k in present:
                n = len(api(k, "customformat"))
                (PASS if n > 0 else FAIL)(g, f"{k}: " + t("TRaSH-Formate (Recyclarr) angelegt", "TRaSH custom formats (Recyclarr) created"), str(n))
                ms = "plex" if "plex" in A["apps"] else ("jellyfin" if "jellyfin" in A["apps"] else None)
                if ms:
                    nm = api(k, "config/naming")
                    rn = nm.get("renameEpisodes") if k == "sonarr" else nm.get("renameMovies")
                    (PASS if rn else WARN)(g, f"{k}: " + t(f"Umbenennen aktiv (Namensschema für {ms})", f"renaming on (naming scheme for {ms})"))


@guard("vpn")
def vpn(A, ctx, env):
    g = "vpn"
    if "qbittorrent" not in A["apps"]:
        return
    mode = ctx.opt("qbittorrent", "vpn", "gluetun")
    host = "gluetun" if mode == "gluetun" else "qbittorrent"
    if not running("qbittorrent") or (mode == "gluetun" and not running("gluetun")):
        INFO(g, t("qBittorrent/gluetun sind aus: VPN-Anbieter fehlt noch (portal-ctl vpn). Kein Download ohne VPN: so gewollt.",
                  "qBittorrent/gluetun are off: VPN provider still missing (portal-ctl vpn). No downloads without VPN: by design."))
        return
    q = f"http://{cip(host)}:8080/api/v2"
    import tempfile
    fdj, cj = tempfile.mkstemp(prefix="pk-qb-")
    os.close(fdj)
    pwf = tempfile.mkstemp(prefix="pk-qbp-")
    with os.fdopen(pwf[0], "w") as f:       # the password goes into a 0600 file, not onto a command line visible in ps
        f.write(urllib.parse.urlencode({"username": "admin", "password": env["QBIT_PASS"]}))
    out, rc = sh(["curl", "-s", "-m", "15", "-w", " HTTP%{http_code}", "-c", cj, "--data", f"@{pwf[1]}", f"{q}/auth/login"])
    os.remove(pwf[1])
    if not ("Ok." in out or out.strip().endswith("HTTP204")):      # qBittorrent 5.x answers 204 No Content on success
        FAIL(g, t("qBittorrent-Anmeldung mit dem erzeugten Passwort", "qBittorrent login with the generated password"), out[:60])
        os.path.exists(cj) and os.remove(cj)
        return
    PASS(g, t("qBittorrent-Anmeldung mit dem erzeugten Passwort", "qBittorrent login with the generated password"))
    prefs = json.loads(sh(["curl", "-s", "-m", "15", "-b", cj, f"{q}/app/preferences"])[0])
    cats = json.loads(sh(["curl", "-s", "-m", "15", "-b", cj, f"{q}/torrents/categories"])[0])
    os.path.exists(cj) and os.remove(cj)
    from .render import MEDIA_SUBNET
    (PASS if prefs.get("bypass_auth_subnet_whitelist") == MEDIA_SUBNET else FAIL)(
        g, t("qBittorrent ohne Passwort nur aus dem Medien-Netz", "qBittorrent password-free only from the media network"), str(prefs.get("bypass_auth_subnet_whitelist")))
    if mode == "gluetun":
        (PASS if prefs.get("current_network_interface") == "tun0" else FAIL)(g, t("qBittorrent ist an die VPN-Schnittstelle tun0 gebunden", "qBittorrent is bound to the VPN interface tun0"),
                                                                           prefs.get("current_network_interface", ""))
    (PASS if prefs.get("save_path", "").startswith("/data/torrents") else FAIL)(g, t("Speicherort /data/torrents (TRaSH-Struktur)", "Save path /data/torrents (TRaSH layout)"), prefs.get("save_path", ""))
    need = [c for c in ("tv-sonarr", "radarr", "lidarr") if {"tv-sonarr": "sonarr", "radarr": "radarr", "lidarr": "lidarr"}[c] in A["apps"]]
    miss = [c for c in need if c not in cats]
    (FAIL if miss else PASS)(g, t("Kategorien für die *arr-Apps", "Categories for the *arr apps"), ",".join(miss))
    if mode == "gluetun":
        home = run("curl -s -m 10 https://ipinfo.io/ip", check=False).strip()
        inside = run(["docker", "exec", "qbittorrent", "curl", "-s", "-m", "10", "https://ipinfo.io/ip"], check=False).strip()
        v4 = re.compile(r"^\d+\.\d+\.\d+\.\d+$")
        if inside and v4.match(inside) and not v4.match(home):
            INFO(g, t("Leak-Test: Heim-IP nicht ermittelbar (ipinfo.io nicht erreichbar): kein Urteil", "Leak test: home IP could not be determined (ipinfo.io unreachable): no verdict"), inside)
        elif inside and inside == home:
            FAIL(g, t("IP-LEAK: qBittorrent nutzt die Heim-IP", "IP LEAK: qBittorrent uses the home IP"), home)
        elif inside and v4.match(inside):
            PASS(g, t("Leak-Test: qBittorrent erscheint mit anderer IP als das Heimnetz", "Leak test: qBittorrent appears with a different IP than home"), inside)
        else:
            INFO(g, t("Leak-Test: qBittorrent hat kein Internet (VPN nicht verbunden): das Gate sperrt", "Leak test: qBittorrent has no internet (VPN not connected): the gate blocks"))
    gl = run("docker logs gluetun 2>&1 | tail -200", check=False) if mode == "gluetun" else ""
    if "DNS over TLS" in gl and "enabled" in gl.lower() and "DOT=off" not in open(f"{install.STACK}/gluetun.env").read():
        INFO(g, t("gluetun: DNS-over-TLS aktiv; klappt es nicht, DOT=off setzen", "gluetun: DNS over TLS on; if it fails set DOT=off"))


# ---------------------------------------------------------------------------- media libraries and the shared /data layout
@guard("media")
def media(A, ctx, env):
    g = "media"
    arrs = [k for k in ("sonarr", "radarr", "lidarr") if k in A["apps"] and running(k)]
    servers = [k for k in ("jellyfin", "plex", "k7") if k in A["apps"] and running(k)]
    paths = {"sonarr": "tv", "radarr": "movies", "lidarr": "music"}
    # the real link between downloader, *arr and media server: a file the arr app writes must be at the same path in the media server
    for k in arrs:
        d = f"/data/media/{paths[k]}"
        out, rc = dx(k, "sh", "-c", f"touch {d}/.portal-test && echo ok")
        if "ok" not in out:
            FAIL(g, f"{k}: " + t(f"kann nicht nach {d} schreiben", f"cannot write to {d}"), out[:100])
            continue
        PASS(g, f"{k}: " + t(f"schreibt nach {d}", f"writes to {d}"))
        for s in servers:
            mount = {"k7": {"tv": "/media/series", "movies": "/media/movies", "music": "/media/music"}[paths[k]]}.get("k7") if s == "k7" else d
            o2, _ = dx(s, "sh", "-c", f"test -e {mount}/.portal-test && echo seen")
            (PASS if "seen" in o2 else FAIL)(g, f"{s}: " + t(f"sieht die Datei von {k} unter {mount}", f"sees the file from {k} at {mount}"), "" if "seen" in o2 else o2[:80])
        dx(k, "rm", "-f", f"{d}/.portal-test")
        if "qbittorrent" in A["apps"] and k != "lidarr":
            o3, _ = dx(k, "sh", "-c", "touch /data/torrents/.pt-hl && ln /data/torrents/.pt-hl /data/media/.pt-hl2 && stat -c %h /data/torrents/.pt-hl; rm -f /data/torrents/.pt-hl /data/media/.pt-hl2")
            (PASS if o3.strip().startswith("2") else FAIL)(g, f"{k}: " + t("Hardlink Download -> Mediathek (TRaSH: kein doppelter Platz)", "hardlink download -> library (TRaSH: no double space)"), o3[:80])
    if "jellyfin" in A["apps"] and running("jellyfin"):
        try:
            r = http(f"http://{cip('jellyfin')}:8096/System/Info/Public")
            if r.get("StartupWizardCompleted"):
                PASS(g, t("Jellyfin: Einrichtung abgeschlossen", "Jellyfin: setup completed"))
            else:
                INFO(g, t("Jellyfin: Einrichtungsassistent offen (Admin anlegen, Bibliotheken /data/media/movies und /data/media/tv)", "Jellyfin: setup wizard still open (create admin, libraries /data/media/movies and /data/media/tv)"))
        except Exception as e:
            FAIL(g, t("Jellyfin antwortet nicht", "Jellyfin does not answer"), str(e)[:80])
    if "plex" in A["apps"] and running("plex"):
        out, _ = sh(["curl", "-s", "-m", "10", "-o", "/dev/null", "-w", "%{http_code}", f"http://127.0.0.1:32400/identity"])
        (PASS if out.strip() == "200" else FAIL)(g, t("Plex antwortet", "Plex answers"), out)
        INFO(g, t("Plex: Konto anmelden und Bibliotheken /data/media/movies, /data/media/tv anlegen (manuell)", "Plex: sign in and add libraries /data/media/movies, /data/media/tv (manual)"))
    if "k7" in A["apps"] and running("k7"):
        out, _ = sh(["curl", "-s", "-m", "10", "-o", "/dev/null", "-w", "%{http_code}", f"http://{cip('k7')}:7080/"]) if True else ("", 0)
        (PASS if out.strip() in ("200", "302", "401", "503") else FAIL)(g, t("K7 antwortet", "K7 answers"), out)
        INFO(g, t("K7: Einrichtungs-Token auf /setup eingeben, Bibliotheken /media/movies, /media/series, /media/music anlegen (manuell)", "K7: enter the setup token on /setup, add libraries /media/movies, /media/series, /media/music (manual)"))
    if "seerr" in A["apps"]:
        INFO(g, t("Seerr: beim ersten Aufruf Medienserver + Sonarr/Radarr verbinden (manuell)", "Seerr: on first visit connect the media server + Sonarr/Radarr (manual)"))
    if "bazarr" in A["apps"]:
        INFO(g, t("Bazarr: Sonarr/Radarr und Sprachen eintragen (manuell)", "Bazarr: add Sonarr/Radarr and languages (manual)"))


# ---------------------------------------------------------------------------- DNS, VPN server, Time Machine, dashboard
def dns_query(server, name, qtype=1, timeout=4):
    tid = os.urandom(2)
    q = b"".join(struct.pack("B", len(p)) + p.encode() for p in name.split(".")) + b"\0"
    pkt = tid + b"\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00" + q + struct.pack(">HH", qtype, 1)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        s.sendto(pkt, (server, 53))
        data, _ = s.recvfrom(2048)
    finally:
        s.close()
    if data[:2] != tid:
        return []
    an = struct.unpack(">H", data[6:8])[0]
    i = 12
    while data[i] != 0:
        i += data[i] + 1
    i += 5
    ips = []
    for _ in range(an):
        if data[i] & 0xC0 == 0xC0:
            i += 2
        else:
            while data[i] != 0:
                i += data[i] + 1
            i += 1
        typ, _, _, ln = struct.unpack(">HHIH", data[i:i + 10])
        i += 10
        if typ == 1 and ln == 4:
            ips.append(socket.inet_ntoa(data[i:i + 4]))
        i += ln
    return ips


@guard("network")
def network(A, ctx, env):
    g = "network"
    dns = next((d for d in ("pihole", "technitium") if d in A["apps"]), None)
    if dns:
        name = ctx.fqdn("portal") if A["access"] != "cloudflare" else next((ctx.fqdn(k) for k in A["apps"] if APPS[k]["host"] and not ctx.public(k)), None)
        if name:
            try:
                ips = dns_query(A["lan_ip"], name)
                (PASS if A["lan_ip"] in ips else FAIL)(g, t(f"{dns}: {name} -> LAN-Adresse (Split-DNS)", f"{dns}: {name} -> LAN address (split DNS)"), ",".join(ips) or "no answer")
            except Exception as e:
                FAIL(g, t(f"{dns} antwortet nicht auf Port 53", f"{dns} does not answer on port 53"), str(e)[:80])
        try:
            ips = dns_query(A["lan_ip"], "example.com")
            (PASS if ips else FAIL)(g, t(f"{dns}: externe Namen werden aufgelöst (Weiterleitung)", f"{dns}: external names resolve (forwarder)"), ",".join(ips[:2]))
        except Exception as e:
            FAIL(g, t(f"{dns}: Weiterleitung ins Internet", f"{dns}: forwarding to the internet"), str(e)[:80])
        INFO(g, t(f"Router: {A['lan_ip']} als DNS-Server im DHCP eintragen (nicht prüfbar vom Server)", f"Router: set {A['lan_ip']} as DNS server in DHCP (not checkable from the server)"))
    if "wg-easy" in A["apps"]:
        pb = run("docker port wg-easy", check=False)
        (PASS if "51820/udp" in pb else FAIL)(g, t("WireGuard: UDP 51820 veröffentlicht", "WireGuard: UDP 51820 published"))
        INFO(g, t("WireGuard: Router muss UDP 51820 weiterleiten; in wg-easy als DNS " + A["lan_ip"] + " eintragen", "WireGuard: router must forward UDP 51820; set DNS " + A["lan_ip"] + " in wg-easy"))
    if "timemachine" in A["apps"]:
        try:
            socket.create_connection((A["lan_ip"], 445), 5).close()
            PASS(g, t("Time Machine: SMB-Port 445 erreichbar", "Time Machine: SMB port 445 reachable"))
        except OSError as e:
            FAIL(g, t("Time Machine: SMB-Port 445", "Time Machine: SMB port 445"), str(e)[:60])
    if "dashboard" in A["apps"] and running("dashboard"):
        out, _ = sh(["curl", "-s", "-m", "10", "-o", "/dev/null", "-w", "%{http_code}", f"http://{cip('dashboard')}:8080/healthz"])
        (PASS if out.strip() == "200" else FAIL)(g, t("Dashboard antwortet (/healthz)", "Dashboard answers (/healthz)"), out)
        api, _ = sh(["curl", "-s", "-m", "15", f"http://{cip('dashboard')}:8080/api"])
        try:
            n = len(json.loads(api).get("containers", []))
            (PASS if n else WARN)(g, t("Dashboard sieht die Container", "Dashboard sees the containers"), str(n))
        except ValueError:
            WARN(g, t("Dashboard-API nicht lesbar", "dashboard API unreadable"))
    if "kuma" in A["apps"]:
        from . import kuma
        kuma.check(A, ctx, env, PASS, WARN, FAIL, INFO)


# ---------------------------------------------------------------------------- Caddy: gate, lock, backup
@guard("web")
def web(A, ctx, env):
    g = "web"
    # published ports only on the LAN address (and loopback): "0.0.0.0" or "::" would open them on every interface, incl. IPv6 where the LAN-only
    # gate sees Docker's proxy address instead of the client
    for c in ("caddy", "timemachine"):
        if c == "timemachine" and "timemachine" not in A["apps"]:
            continue
        out, _ = sh(["docker", "port", c])
        wide = [l for l in out.splitlines() if "0.0.0.0:" in l or "[::]:" in l]
        (FAIL if wide or not out.strip() else PASS)(g, t(f"{c}: Ports nur auf der LAN-Adresse", f"{c}: ports only on the LAN address"),
                                                     "; ".join(wide) or out.replace(chr(10), "; ")[:120])
    for k in A["apps"]:
        a = APPS[k]
        if a["integ"] != "gate" or not a["host"]:
            continue
        h = ctx.fqdn(k)
        out, _ = sh(["curl", "-sk", "-o", "/dev/null", "-w", "%{http_code} %{redirect_url}", "-m", "20", "--resolve", f"{h}:443:127.0.0.1", f"https://{h}/"])
        code, _, loc = out.partition(" ")
        (PASS if code in ("302", "307") and ("outpost.goauthentik.io" in loc or ctx.fqdn("portal") in loc) else FAIL)(
            g, t(f"{a['name']}: ohne Anmeldung zum Portal-Login umgeleitet (Gate)", f"{a['name']}: sent to the portal login without a session (gate)"), code)
        up = a.get("upstream")
        if up and not up.startswith("host.") and running(up.split(":")[0]):
            hn, _, port = up.partition(":")
            o, _ = sh(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "-m", "20", f"http://{cip(hn)}:{port or 80}/"])
            (PASS if o.strip()[:1] in ("2", "3", "4") and o.strip() != "000" else FAIL)(
                g, t(f"{a['name']}: die App hinter dem Gate antwortet", f"{a['name']}: the app behind the gate answers"), o.strip())
    if A["access"] == "cloudflare":
        h = ctx.fqdn("portal")
        out, _ = sh(["curl", "-sk", "-o", "/dev/null", "-w", "%{http_code}", "-m", "20", "--resolve", f"{h}:443:127.0.0.1", f"https://{h}/"])
        (PASS if out.strip() in ("200", "302") else FAIL)(g, t("Portal auch intern per HTTPS erreichbar (SSO unabhängig vom Tunnel)", "Portal also reachable internally over HTTPS (SSO independent of the tunnel)"), out)


@guard("backup")
def backup(A, ctx, env, deep):
    g = "backup"
    if not A["backup"]["enabled"]:
        INFO(g, t("Backup ist ausgeschaltet", "Backup is switched off"))
        return
    ok = os.path.exists("/usr/local/sbin/portal-backup") and os.path.exists("/etc/cron.d/portal-backup")
    (PASS if ok else FAIL)(g, t("Backup-Skript und Cron-Eintrag vorhanden", "Backup script and cron entry exist"))
    INFO(g, t("Das Backup liegt auf DEMSELBEN Rechner, unverschlüsselt, und enthält .env mit allen Geheimnissen: Kopie außer Haus ist NICHT Teil des Kits (z. B. borg/restic).",
              "The backup sits on the SAME machine, unencrypted, and contains .env with every secret: an off-site copy is NOT part of the kit (e.g. borg/restic)."))
    bdir = A["paths"]["backup"]
    days = sorted(d for d in os.listdir(bdir)) if os.path.isdir(bdir) else []
    if deep:
        o, rc = sh("/usr/local/sbin/portal-backup", 900)
        run_line = next((l for l in reversed(o.splitlines()) if " backup " in l), "")
        (PASS if rc == 0 else FAIL)(g, t("Backup jetzt ausgeführt", "Backup run now"), o[-100:])
        days = sorted(os.listdir(bdir))
    if not days:
        INFO(g, t("Noch kein Backup gelaufen (erster Lauf 03:30)", "No backup has run yet (first run 03:30)"))
        return
    last = os.path.join(bdir, days[-1])
    age = (time.time() - os.path.getmtime(last)) / 86400
    (PASS if age < 2 else WARN)(g, t("Letztes Backup", "Last backup"), f"{days[-1]} ({age:.1f} d)")
    for f in sorted(os.listdir(last)):
        if f.endswith(".dump"):
            c = f[:-5]
            with open(os.path.join(last, f), "rb") as fh:
                p = subprocess.run(["docker", "exec", "-i", c, "pg_restore", "-l"], stdin=fh, capture_output=True, timeout=120)
            n = len(p.stdout.splitlines())
            (PASS if p.returncode == 0 and n > 10 else FAIL)(g, t(f"Dump {c} ist lesbar", f"Dump {c} is readable"), f"{n} entries")
    (PASS if os.path.exists(os.path.join(last, "appdata.tgz")) and os.path.getsize(os.path.join(last, "appdata.tgz")) > 1000 else FAIL)(g, t("appdata.tgz vorhanden", "appdata.tgz present"))
    miss = [c for c, _, _ in install.db_list(A) if not os.path.exists(os.path.join(last, f"{c}.dump"))]
    miss += [f for f in (".env", "answers.json") if not os.path.exists(os.path.join(last, f))]
    (FAIL if miss else PASS)(g, t("Alle Datenbanken und Einstellungen im letzten Backup", "Every database and the settings are in the last backup"), ", ".join(miss))
    lg = open("/var/log/portal-backup.log").read().strip().splitlines() if os.path.exists("/var/log/portal-backup.log") else []
    tail = next((l for l in reversed(lg) if " backup " in l), "")
    if deep and run_line:
        tail = run_line
    (FAIL if "FAILED" in tail else PASS)(g, t("Letzter Backup-Lauf ohne Fehler", "Last backup run without errors"), tail[:120])


@guard("lock")
def lock(A, ctx, env):
    """Deep: the home-network lock from the outside. A throwaway network in a PUBLIC address range plays the stranger."""
    g = "lock"
    names = [ctx.fqdn(k) for k in A["apps"] if APPS[k]["host"] and not ctx.public(k)]
    if not names:
        INFO(g, t("Keine reinen Heimnetz-Seiten zu prüfen", "No home-network-only sites to check"))
        return
    net = "pk-lock-test"
    run(["docker", "network", "rm", net], check=False)
    run(["docker", "network", "create", "--subnet", "198.51.100.0/24", net])
    try:
        run(["docker", "network", "connect", "--ip", "198.51.100.10", net, "caddy"])
        bad = []
        for h in names[:6]:
            out = run(["docker", "run", "--rm", "--network", net, IMG["curl"], "-sk", "-o", "/dev/null", "-w", "%{http_code}",
                       "-m", "15", "--resolve", f"{h}:443:198.51.100.10", f"https://{h}/"], check=False, timeout=180).strip()[-3:]
            if out != "403":
                bad.append(f"{h}={out}")
        (FAIL if bad else PASS)(g, t("Heimnetz-Sperre: Fremde (öffentliche Adresse) bekommen 403", "Home-network lock: strangers (public address) get 403"), ", ".join(bad) or f"{min(6, len(names))} sites")
    finally:
        run(["docker", "network", "disconnect", net, "caddy"], check=False)
        run(["docker", "network", "rm", net], check=False)


# ---------------------------------------------------------------------------- run
def main(A, deep=False, quiet=False):
    del R[:]
    groups.normalize(A)
    ctx = Ctx(A, install.STACK, (0, 0))
    env = load_env(f"{install.STACK}/.env")
    start = time.time()
    core(A, ctx, env)
    authentik(A, ctx, env)
    back_channel(A, ctx, env)
    if "nextcloud" in A["apps"]:
        nextcloud(A, ctx, env)
    if "immich" in A["apps"]:
        immich(A, ctx, env)
    arr(A, ctx, env) if any(k in A["apps"] for k in ARR_PORTS) else None
    vpn(A, ctx, env)
    media(A, ctx, env)
    network(A, ctx, env)
    web(A, ctx, env)
    backup(A, ctx, env, deep)
    if deep:
        lock(A, ctx, env)
    else:
        INFO("lock", t("Heimnetz-Sperre von außen: nur mit --deep geprüft", "Home-network lock from outside: only checked with --deep"))
    col = {"PASS": GREEN, "WARN": YELLOW, "FAIL": RED, "INFO": BLUE}
    lines, last = [], None
    for st, g, n, d in R:
        if g != last:
            lines.append(f"\n[{g}]")
            last = g
        lines.append(f"  {st:<4} {n}" + (f"  ({d})" if d else ""))
    cnt = {s: sum(1 for r in R if r[0] == s) for s in ("PASS", "WARN", "FAIL", "INFO")}
    summ = t(f"\nErgebnis: {cnt['PASS']} in Ordnung, {cnt['WARN']} Hinweise, {cnt['FAIL']} FEHLER, {cnt['INFO']} manuelle Schritte  ({time.time() - start:.0f}s)",
             f"\nResult: {cnt['PASS']} ok, {cnt['WARN']} warnings, {cnt['FAIL']} FAILED, {cnt['INFO']} manual steps  ({time.time() - start:.0f}s)")
    plain = "\n".join(lines) + "\n" + summ + "\n"
    path = os.path.join(install.STACK, "test-report.txt")
    with open(path, "w") as f:
        f.write(time.strftime("%F %T") + (" (deep)" if deep else "") + "\n" + plain)
    os.chmod(path, 0o600)
    json.dump([list(r) for r in R], os.fdopen(os.open(os.path.join(install.STACK, "test-report.json"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w"))
    if not quiet:
        out = plain
        for s, c in col.items():
            out = out.replace(f"  {s:<4} ", f"  {c}{s:<4}{OFF} ")
        print(out + t(f"Bericht: {path}\n", f"Report: {path}\n"))
    return 1 if cnt["FAIL"] else 0
