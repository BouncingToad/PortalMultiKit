"""Renders everything the stack needs from answers.json: .env (secrets, created once), compose.yaml, Caddyfile,
Authentik blueprints, gluetun.env and the first-start configs of the *arr apps and qBittorrent.

Re-running keeps every secret and API key (they live in .env); only files derived from the answers are rewritten.
"""
import base64
import hashlib
import json
import os
import re
import secrets
import shutil

from . import groups
from .catalog import APPS, TRASH
from .versions import IMG

KIT = os.path.dirname(os.path.abspath(__file__))
PORTAL_SUBNET = "172.30.0.0/16"
MEDIA_SUBNET = "172.31.0.0/16"
MEDIA_SVCS = ("sonarr", "radarr", "lidarr", "prowlarr", "bazarr", "flaresolverr", "recyclarr", "seerr", "gluetun", "qbittorrent", "jellyfin")
from .versions import TAGS as VERSIONS
ARR_PORTS = {"sonarr": 8989, "radarr": 7878, "lidarr": 8686, "prowlarr": 9696}


class Ctx:
    def __init__(self, A, stack, ids):
        self.A, self.stack = A, stack
        self.appdata, self.files, self.data = A["paths"]["appdata"], A["paths"]["files"], A["paths"]["data"]
        self.puid, self.pgid = str(ids[0]), str(ids[1])
        self.tz, self.domain = A["tz"], A["domain"]
        self.lan_ip, self.lan_subnet = A["lan_ip"], A["lan_subnet"]
        self.portal_subnet = PORTAL_SUBNET
        # own CA for the home-network names; with a Cloudflare tunnel also for the INTERNAL portal name (see caddyfile): the apps reach the login
        # through Caddy inside Docker, so single sign-on keeps working when the tunnel or the internet is down
        self.internal_ca = A["access"] in ("lan", "cloudflare")

    def host(self, app):
        if app == "portal":
            return self.A["portal_host"]
        return self.A["hosts"].get(app) or APPS[app]["host"]

    def fqdn(self, app):
        return f"{self.host(app)}.{self.domain}"

    def opt(self, app, key, default=None):
        return self.A.get("opts", {}).get(app, {}).get(key, default)

    def public(self, app):
        return self.A["access"] != "lan" and self.A["exposure"].get(app) == "public" and not APPS[app].get("lan_only")


# ---------------------------------------------------------------------------- secrets
def rand(n=40):
    return secrets.token_urlsafe(n)[:n].replace("-", "x").replace("_", "y")


def load_env(path):
    env = {}
    if os.path.exists(path):
        for l in open(path):
            if "=" in l and not l.startswith("#"):
                k, v = l.rstrip("\n").split("=", 1)
                env[k] = v
    return env


def write_env(path, env, header):
    fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(header + "\n" + "".join(f"{k}={v}\n" for k, v in env.items()))
    os.replace(path + ".tmp", path)


KIT_IMG = dict(IMG)
LOCK = "versions.lock.json"


def versions_lock(stack, refresh=False):
    """The versions this installation runs. Written at the first install; afterwards a newer kit (git pull) changes nothing until
    'portal-ctl update' (refresh=True). Images the kit added since are taken from the kit. IMG is updated in place: the catalog reads it."""
    p = os.path.join(stack, LOCK)
    lock = {}
    if os.path.exists(p) and not refresh:
        lock = json.load(open(p))
    lock = {"tags": dict(VERSIONS, **lock.get("tags", {})), "img": dict(KIT_IMG, **lock.get("img", {}))}
    IMG.clear()
    IMG.update(lock["img"])
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(lock, f, indent=1, sort_keys=True)
    return lock


def secrets_env(A, stack, refresh_versions=False):
    path = os.path.join(stack, ".env")
    env = load_env(path)

    def need(k, v):
        if not env.get(k):
            env[k] = v
    lock = versions_lock(stack, refresh_versions)
    for k, v in VERSIONS.items():
        env[k] = lock["tags"].get(k, v)      # frozen at install; only portal-ctl update/rollback move them
    for k in ("AK_PG_PASS", "AK_BOOTSTRAP_PASS", "NC_DB_PASS", "NC_ADMIN_PASS", "IMMICH_DB_PASS", "IMMICH_ADMIN_PASS",
              "PAPERLESS_DB_PASS", "PAPERLESS_ADMIN_PASS", "PIHOLE_PASS", "TECH_ADMIN_PASS", "K7_DB_PASS", "K7_HASH_SECRET", "TM_PASS", "QBIT_PASS", "KUMA_PASS", "BACKUP_NOTE"):
        need(k, rand(32))
    need("AK_SECRET_KEY", rand(60))
    need("PAPERLESS_SECRET", rand(50))
    need("VW_ADMIN_TOKEN", rand(48))
    need("KUMA_PUSH_TOKEN", rand(24))
    need("ARCANE_ENC_KEY", secrets.token_hex(32))
    need("ARCANE_ADMIN_PASS", rand(28) + "A-1a")      # upper, lower, digit and symbol: passes Arcane's password policy
    for k in A["apps"]:
        if APPS[k]["integ"] == "oidc":
            need(f"OIDC_SECRET_{k.upper().replace('-', '_')}", secrets.token_hex(32))
    for k in ARR_PORTS:
        need(f"{k.upper()}_API_KEY", secrets.token_hex(16))
    env["CF_TUNNEL_TOKEN"] = A.get("cf_tunnel_token") or env.get("CF_TUNNEL_TOKEN", "")
    env["DDNS_TOKEN"] = A.get("ddns_token") or env.get("DDNS_TOKEN", "")
    env["PLEX_CLAIM"] = A.get("opts", {}).get("plex", {}).get("claim", "") or env.get("PLEX_CLAIM", "")
    write_env(path, env, "# Generated by portal-setup. Secrets: keep a copy in a password manager. Mode 600.")
    keys = {f"{k.upper()}_API_KEY": env[f"{k.upper()}_API_KEY"] for k in ARR_PORTS}
    write_env(os.path.join(stack, "arr-keys.env"), keys, "# API keys of the *arr apps (for Recyclarr).")
    return env


# ---------------------------------------------------------------------------- tiny YAML writer (dicts, lists, scalars)
def yaml(o, ind=0):
    sp = "  " * ind
    out = []
    if isinstance(o, dict):
        for k, v in o.items():
            if isinstance(v, (dict, list)) and v:
                out.append(f"{sp}{k}:")
                out.append(yaml(v, ind + 1))
            else:
                out.append(f"{sp}{k}: {scalar(v)}")
    elif isinstance(o, list):
        for v in o:
            if isinstance(v, (dict, list)) and v:
                inner = yaml(v, ind + 1).lstrip()
                out.append(f"{sp}- {inner}")
            else:
                out.append(f"{sp}- {scalar(v)}")
    return "\n".join(out)


def scalar(v):
    if v == {} or v == []:
        return "{}" if v == {} else "[]"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    return json.dumps(str(v), ensure_ascii=False)


# ---------------------------------------------------------------------------- compose
def _tag_pattern(tag):
    """Regex that matches the tags of the SAME kind as `tag` (same prefix and suffix), with the first x.y.z as the version.

    Arcane compares only that captured version. Pinned tags like 1.34.0-alpine, v3.31.0 or 4.0.20.3014-ls8 get a pattern, so Arcane lists the newer
    version that exists. Tags without a complete x.y.z (34-apache, 7-alpine, 12.4ubu2604-ls62, latest) return None: they float or cannot be compared,
    and Arcane then watches the digest of the tag instead (an update of the same tag shows as "update available" too).
    """
    m = re.match(r"^(?P<pre>v?)(?P<ver>\d+\.\d+\.\d+)(?P<rest>.*)$", tag)
    if not m:
        return None
    rest = []
    for tok in re.split(r"([-_.])", m.group("rest")):
        if tok in ("-", "_", "."):
            rest.append(re.escape(tok))
        elif re.fullmatch(r"[0-9a-f]{7,}", tok) and re.search(r"\d", tok):      # a commit hash (plex, it-tools)
            rest.append("[0-9a-f]{7,}")
        else:      # digits may change (build numbers), letters must stay: -ls8 -> -ls\d+, -alpine stays -alpine
            rest.append("".join(r"\d+" if part.isdigit() else re.escape(part) for part in re.split(r"(\d+)", tok) if part))
    pat = "^" + re.escape(m.group("pre")) + r"(?P<version>\d+\.\d+\.\d+)" + "".join(rest) + "$"
    return pat if re.match(pat, tag) else None


def update_labels(S, env):
    """Tell Arcane how to look for newer versions of each service (labels com.getarcaneapp.arcane.updater.*). Nothing here changes a container:
    the labels only steer what the Docker manager SHOWS. Floating tags keep Arcane's default (digest of the tag)."""
    for svc in S.values():
        img = svc.get("image", "")
        for k, v in env.items():                     # ${IMMICH_VERSION}-style tags
            img = img.replace("${%s}" % k, v)
        last = img.rsplit("/", 1)[-1]
        tag = last.rsplit(":", 1)[1] if ":" in last else ""
        labels = svc.setdefault("labels", {})
        if not isinstance(labels, dict):
            continue
        # Arcane may list updates but never install them on its own: updates are made with portal-ctl update (backup, restore point, test, rollback)
        labels["com.getarcaneapp.arcane.updater"] = "false"
        pat = _tag_pattern(tag) if tag else None
        if pat:
            labels["com.getarcaneapp.arcane.updater.strategy"] = "tag"
            labels["com.getarcaneapp.arcane.updater.tag-pattern"] = pat.replace("$", "$$")      # compose: $$ is a literal $


def compose(A, ctx, env):
    S = {}
    ak_env = {"AUTHENTIK_SECRET_KEY": "${AK_SECRET_KEY}", "AUTHENTIK_POSTGRESQL__HOST": "authentik-db",
              "AUTHENTIK_POSTGRESQL__USER": "authentik", "AUTHENTIK_POSTGRESQL__NAME": "authentik",
              "AUTHENTIK_POSTGRESQL__PASSWORD": "${AK_PG_PASS}", "AUTHENTIK_DISABLE_UPDATE_CHECK": "true",
              "AUTHENTIK_ERROR_REPORTING__ENABLED": "false", "AUTHENTIK_REPUTATION__EXPIRY": "3600",
              "AUTHENTIK_LISTEN__TRUSTED_PROXY_CIDRS": PORTAL_SUBNET,
              }
    if not A.get("installed"):      # only for the very first start (akadmin is disabled right after); not kept in the container env for life
        ak_env.update({"AUTHENTIK_BOOTSTRAP_PASSWORD": "${AK_BOOTSTRAP_PASS}",
                       "AUTHENTIK_BOOTSTRAP_EMAIL": A["users"][0]["email"] if A["users"] else "admin@example.com"})
    secrets_vars = [k for k in env if k.startswith("OIDC_SECRET_")]
    ak_env.update({k: "${%s}" % k for k in secrets_vars})       # blueprints read them with !Env
    S["authentik-db"] = {"image": IMG["postgres16"], "container_name": "authentik-db", "restart": "unless-stopped",
                         "command": ["postgres", "-c", "jit=off"],
                         "environment": {"POSTGRES_DB": "authentik", "POSTGRES_USER": "authentik", "POSTGRES_PASSWORD": "${AK_PG_PASS}"},
                         "volumes": [f"{ctx.appdata}/authentik-db:/var/lib/postgresql/data"],
                         "healthcheck": {"test": ["CMD-SHELL", "pg_isready -U authentik -d authentik"], "interval": "10s", "timeout": "5s", "retries": 10},
                         "networks": ["backend"]}
    for role in ("server", "worker"):
        S[f"authentik-{role}"] = {"image": "ghcr.io/goauthentik/server:${AUTHENTIK_TAG}", "container_name": f"authentik-{role}",
                                  "restart": "unless-stopped", "command": role, "environment": ak_env,
                                  "volumes": [f"{ctx.stack}/blueprints:/blueprints/custom:ro", f"{ctx.appdata}/authentik/media:/media"],
                                  "depends_on": {"authentik-db": {"condition": "service_healthy"}},
                                  "networks": ["portal", "backend"]}
    # Containers resolve the portal names to Caddy itself (never out to the internet and back). With a Cloudflare tunnel only the names that are
    # not public: the public sites are plain HTTP for the tunnel, but the portal name is ALSO served as internal HTTPS (see caddyfile).
    al = all_hosts(A, ctx) if A["access"] != "cloudflare" else [ctx.fqdn("portal")] + [ctx.fqdn(k) for k in A["apps"] if APPS[k]["host"] and not ctx.public(k)]
    caddy_net = {"portal": {"aliases": al}}
    S["caddy"] = {"image": IMG["caddy"], "container_name": "caddy", "restart": "unless-stopped",
                  # explicit addresses: LAN + loopback only. "80:80" binds every interface incl. IPv6, where Docker's userland proxy makes every
                  # client look like a private address to the LAN-only gate.
                  "ports": [f"{A['lan_ip']}:80:80", f"{A['lan_ip']}:443:443", "127.0.0.1:80:80", "127.0.0.1:443:443"],
                  "extra_hosts": ["host.docker.internal:host-gateway"],
                  "volumes": [f"{ctx.stack}/Caddyfile:/etc/caddy/Caddyfile:ro", f"{ctx.appdata}/caddy/data:/data",
                              f"{ctx.appdata}/caddy/config:/config", f"{ctx.appdata}/caddy/logs:/var/log/caddy"],
                  "networks": caddy_net}
    if A["access"] == "cloudflare":
        S["cloudflared"] = {"image": IMG["cloudflared"], "container_name": "cloudflared", "restart": "unless-stopped",
                            "command": "tunnel --no-autoupdate run", "environment": {"TUNNEL_TOKEN": "${CF_TUNNEL_TOKEN}"},
                            "depends_on": ["caddy"], "networks": ["portal"]}
        if not env.get("CF_TUNNEL_TOKEN"):
            S["cloudflared"]["profiles"] = ["tunnel"]     # starts once the token is set (portal-ctl tunnel)
    if A["access"] == "proxy" and A["ddns"] == "cloudflare":
        S["ddns"] = {"image": IMG["cloudflare-ddns"], "container_name": "ddns", "restart": "unless-stopped",
                     "environment": {"CLOUDFLARE_API_TOKEN": "${DDNS_TOKEN}", "DOMAINS": ",".join(all_hosts(A, ctx, public_only=True)),
                                     "PROXIED": "false", "IP6_PROVIDER": "none"}, "networks": ["portal"]}
    if A["access"] == "proxy" and A["ddns"] == "duckdns":
        S["ddns"] = {"image": IMG["duckdns"], "container_name": "ddns", "restart": "unless-stopped",
                     "environment": {"SUBDOMAINS": ctx.opt("ddns", "duckdns_sub", ""), "TOKEN": "${DDNS_TOKEN}", "TZ": ctx.tz},
                     "networks": ["portal"]}
    for k in A["apps"]:
        S.update(APPS[k]["svc"](ctx))
    q = A.get("opts", {}).get("qbittorrent", {})
    if "qbittorrent" in A["apps"] and q.get("vpn", "gluetun") == "gluetun":
        S["qbittorrent"]["depends_on"] = {"gluetun": {"condition": "service_started"}}
        if not (q.get("provider") or q.get("extra_env")):
            for s in ("gluetun", "qbittorrent"):
                S[s]["profiles"] = ["vpn"]          # stay off until a VPN provider is entered (portal-ctl vpn)
    # media/*arr apps on their own network (with Caddy and Kuma): they trust their network (External auth, qBittorrent subnet whitelist),
    # so the rest of the portal (Nextcloud apps, Stirling, the dashboard ...) must not be on it.
    media = [n for n in S if n in MEDIA_SVCS and "network_mode" not in S[n]]
    for n in media:
        S[n]["networks"] = ["media"] + (["portal"] if n in ("jellyfin",) else [])
    if media:
        S["caddy"]["networks"]["media"] = {}
        if "kuma" in S:
            S["kuma"]["networks"] = list(S["kuma"].get("networks", ["portal"])) + ["media"]
    slow = A.get("arch") in ("arm64", "aarch64") or os.uname().machine in ("aarch64", "armv7l")
    sp = "600s" if slow else "300s"
    # health: "running" says nothing about an app stuck in a migration; these are what update/rollback/staged start wait for
    hc = {"nextcloud": ["CMD-SHELL", "curl -fs http://localhost/status.php | grep -q '\"maintenance\":false'"],
          "nextcloud-redis": ["CMD", "redis-cli", "ping"], "immich-redis": ["CMD", "redis-cli", "ping"], "paperless-redis": ["CMD", "redis-cli", "ping"]}
    hc.update({k: ["CMD-SHELL", f"curl -fs http://localhost:{p}/ping >/dev/null"] for k, p in ARR_PORTS.items()})
    for n, test in hc.items():
        if n in S and "healthcheck" not in S[n]:
            S[n]["healthcheck"] = {"test": test, "interval": "30s", "timeout": "10s", "retries": 5, "start_period": sp}
    if "nextcloud-cron" in S and "nextcloud" in S:
        S["nextcloud-cron"]["depends_on"] = {"nextcloud": {"condition": "service_healthy"}}      # no cron run in the middle of an upgrade
    if "qbittorrent" in S and S["qbittorrent"].get("network_mode") == "service:gluetun":
        # after a gluetun restart qBittorrent keeps a dead network namespace: unhealthy -> the VPN watchdog restarts it
        S["qbittorrent"]["healthcheck"] = {"test": ["CMD-SHELL", "[ -e /sys/class/net/tun0 ]"], "interval": "60s", "timeout": "5s", "retries": 3, "start_period": "120s"}
    # memory: the big, spiky ones get a ceiling; databases are the last thing the kernel may kill
    lim = {"immich-ml": "3g", "stirling": "1536m", "flaresolverr": "1g", "paperless": "2g"}
    for n, m in lim.items():
        if n in S:
            S[n].setdefault("mem_limit", m)
    if slow and "paperless" in S:
        S["paperless"].setdefault("environment", {}).update({"PAPERLESS_TASK_WORKERS": "1", "PAPERLESS_THREADS_PER_WORKER": "1"})
    for n, s in S.items():
        if n.endswith("-db"):
            s.setdefault("oom_score_adj", -500)
    for n, s in S.items():
        # bounded logs (about 29 containers on a microSD would otherwise fill it) and time for a clean shutdown of databases
        s.setdefault("logging", {"driver": "json-file", "options": {"max-size": "10m", "max-file": "3"}})
        if n.endswith("-db"):
            s.setdefault("stop_grace_period", "60s")
        elif n in ("authentik-server", "authentik-worker", "immich-server", "nextcloud", "paperless"):
            s.setdefault("stop_grace_period", "30s")
    if "arcane" in S:          # labels change the container config (recreate on apply): only for installs that have the manager
        update_labels(S, env)
    doc = {"name": "portal", "services": S,
           "networks": {"portal": {"ipam": {"config": [{"subnet": PORTAL_SUBNET}]}}, "backend": {"internal": True},
                        # only the dashboard and its read-only Docker proxy: no other container can reach the proxy
                        "dashnet": {"internal": True}}}
    if media:
        doc["networks"]["media"] = {"ipam": {"config": [{"subnet": MEDIA_SUBNET}]}}
    if "dozzle" in S:
        doc["networks"]["dozzlenet"] = {"internal": True}
    if "arcane" in S:
        doc["networks"]["arcanenet"] = {"internal": True}       # only Arcane and its Docker proxy
    if "timemachine" in S:
        doc["networks"]["tmnet"] = {}
    return "# Generated by portal-setup from answers.json. Do not edit by hand: change answers with portal-setup --edit.\n" + yaml(doc) + "\n"


def all_hosts(A, ctx, public_only=False):
    hs = [ctx.fqdn("portal")]
    for k in A["apps"]:
        if APPS[k]["host"] and (not public_only or ctx.public(k)):
            hs.append(ctx.fqdn(k))
    return hs


def gluetun_env(A, stack):
    q = A.get("opts", {}).get("qbittorrent", {})
    env = {}
    if q.get("provider"):
        env["VPN_SERVICE_PROVIDER"] = q["provider"]
        env["VPN_TYPE"] = q.get("type", "wireguard")
        if env["VPN_TYPE"] == "wireguard":
            env["WIREGUARD_PRIVATE_KEY"] = q.get("wg_key", "")
            if q.get("wg_addr"):
                env["WIREGUARD_ADDRESSES"] = q["wg_addr"]
        else:
            env["OPENVPN_USER"], env["OPENVPN_PASSWORD"] = q.get("ovpn_user", ""), q.get("ovpn_pass", "")
        if q.get("countries"):
            env["SERVER_COUNTRIES"] = q["countries"]
    env.update(q.get("extra_env", {}))
    write_env(os.path.join(stack, "gluetun.env"), env, "# VPN settings for gluetun (secret). Change with portal-ctl vpn.")


# ---------------------------------------------------------------------------- Caddy
def caddyfile(A, ctx):
    acc = A["access"]
    g = ["{"]
    if acc == "proxy":
        g.append(f"\temail {A['acme_email']}")
    g += ["\tservers {", "\t\ttrusted_proxies static private_ranges", "\t}", "}", "",
          "(gate) {",
          "\t# Login redirects and callbacks go to the embedded outpost inside the Authentik server.",
          "\treverse_proxy /outpost.goauthentik.io/* authentik-server:9000 {",
          "\t\theader_up Host {http.reverse_proxy.upstream.hostport}", "\t}",
          "\t# Every other request is checked first; copy_headers overwrites client-sent copies (no forged identities).",
          "\tforward_auth authentik-server:9000 {", "\t\turi /outpost.goauthentik.io/auth/caddy",
          "\t\tcopy_headers X-Authentik-Username X-Authentik-Groups X-Authentik-Email X-Authentik-Name X-Authentik-Uid",
          "\t\ttrusted_proxies private_ranges", "\t}", "}", "",
          "(lanonly) {",
          "\t# Home network only: connections that do not come from a private address are refused.",
          "\t@outside not remote_ip private_ranges",
          "\trespond @outside \"Nur im Heimnetz oder per VPN erreichbar / home network or VPN only\" 403", "}", "",
          "(common) {", "\theader {", "\t\t?X-Content-Type-Options nosniff", "\t\t?Referrer-Policy strict-origin-when-cross-origin",
          "\t\t-Server", "\t\t-X-Powered-By", "\t}", "\tlog {", "\t\toutput file /var/log/caddy/access.log {", "\t\t\troll_size 20MiB",
          "\t\t\troll_keep 10", "\t\t}", "\t\tformat filter {", "\t\t\twrap json", "\t\t\tfields {", "\t\t\t\trequest>headers delete",
          "\t\t\t\trequest>uri regexp \\?.* \"\"", "\t\t\t}", "\t\t}", "\t}", "}", ""]

    def site(host, public, body):
        # lan: own CA (tls internal). proxy: Let's Encrypt. cloudflare: public sites as plain HTTP for the tunnel,
        # home-network sites on HTTPS with the own CA.
        if acc == "lan" or (acc == "cloudflare" and not public):
            head, tls = f"https://{host}", ["\ttls internal"]
        elif acc == "cloudflare":
            head, tls = f"http://{host}", []
        else:
            head, tls = host, []
        # A route block keeps the written order. Without it Caddy's fixed directive order runs forward_auth BEFORE respond, so a stranger would get the
        # login redirect (and learn the site exists) instead of the 403 of the home-network lock.
        inner = (["\t\timport lanonly"] if not public else []) + ["\t" + l for l in body]
        return [f"{head} {{"] + tls + ["\timport common", "\troute {"] + inner + ["\t}", "}", ""]

    out = g
    out += site(ctx.fqdn("portal"), acc != "lan", ["\treverse_proxy authentik-server:9000"])
    if acc == "cloudflare":
        # Same name, second door: HTTPS with the own CA, reachable only from private addresses (the apps' back channel, home devices).
        out += site(ctx.fqdn("portal"), False, ["\treverse_proxy authentik-server:9000"])
    for k in A["apps"]:
        a = APPS[k]
        if not a["host"]:
            continue
        up = a.get("upstream") or f"{k}:{a['port']}"
        if k == "qbittorrent" and ctx.opt("qbittorrent", "vpn", "gluetun") != "gluetun":
            up = "qbittorrent:8080"
        body = []
        if a["integ"] == "gate":
            body.append("\timport gate")
        if k == "nextcloud":
            body += ["\tredir /.well-known/carddav /remote.php/dav 301", "\tredir /.well-known/caldav /remote.php/dav 301"]
        body.append(f"\treverse_proxy {up}")
        out += site(ctx.fqdn(k), ctx.public(k), body)
    out += ["# Anything else: nothing.", ":80 {", "\trespond \"Not found\" 404", "}", ""]
    return "\n".join(out)


# ---------------------------------------------------------------------------- Authentik blueprints
FLOW_AUTH = "!Find [authentik_flows.flow, [slug, default-provider-authorization-implicit-consent]]"
FLOW_INVAL = "!Find [authentik_flows.flow, [slug, default-provider-invalidation-flow]]"


def q(s):
    return json.dumps(str(s), ensure_ascii=False)


def head(name):
    return ["version: 1", "metadata:", f"  name: {q(name)}", "entries:"]


def _put(path, text):
    """Write only when the content changed: Authentik's worker re-applies a blueprint whenever its file changes, so rewriting unchanged files on
    every apply/update/kuma races the installer's own apply (the 'blueprint status' race seen on the Pi)."""
    if os.path.exists(path) and open(path).read() == text:
        return
    with open(path, "w") as f:
        f.write(text)


def blueprints(A, ctx, outdir):
    os.makedirs(outdir, exist_ok=True)
    for f in os.listdir(os.path.join(KIT, "blueprints")):
        # mfa "required": users without a second factor must enrol one (at first login and at every login until they did).
        # mfa "optional": users without one go straight through; anyone who enrolled a factor (profile > MFA devices) is still asked.
        action = "configure" if A.get("mfa", "required") == "required" else "skip"
        txt = (open(os.path.join(KIT, "blueprints", f)).read().replace("@@PORTAL_HOST@@", ctx.fqdn("portal"))
               .replace("@@MFA_ACTION@@", action))
        _put(os.path.join(outdir, f), txt)
    g = head("Portal groups and brand")
    # portal_kit marks the groups the kit manages (memberships synced from the answers, removed when the group is removed; install.AK_BOOT)
    # portal-admins is recognised by its name; no attributes here (a blueprint replaces the whole field, an admin may have set some)
    g += ["  - model: authentik_core.group", "    identifiers:", f"      name: {groups.ADMIN_GROUP}", "    attrs:", "      is_superuser: true"]
    for x in A["groups"]:
        g += ["  - model: authentik_core.group", "    identifiers:", f"      name: {groups.ak_name(x['id'])}", "    attrs:", "      is_superuser: false",
              "      attributes:", "        portal_kit: true", f"        portal_name: {q(x['name'])}"]
    g += ["  - model: authentik_brands.brand", "    identifiers:", f"      domain: {ctx.fqdn('portal')}", "    attrs:",
          "      branding_title: Portal", "      default: false"]
    _put(os.path.join(outdir, "10-groups.yaml"), "\n".join(g) + "\n")
    BIND = groups.bindings(A)

    def application(k, prov=None, url=None):
        a = APPS[k]
        l = ["  - model: authentik_core.application", f"    id: app-{k}", "    identifiers:", f"      slug: {k}", "    attrs:",
             f"      name: {q(a['name'])}", f"      group: {q(a['cat'])}"]
        if prov:
            l.append(f"      provider: !KeyOf {prov}")
        l += [f"      meta_launch_url: {url or 'https://' + ctx.fqdn(k)}", f"      meta_description: {q(a['desc'][A['lang']])}",
              "      open_in_new_tab: true", "      policy_engine_mode: any"]
        # identified by app + group only (order is an attribute): adding or removing a group never duplicates a binding.
        # Bindings of groups that lost the app are deleted by install.AK_BOOT (a blueprint only adds and updates).
        for i, grp in enumerate(BIND[k]):
            l += ["  - model: authentik_policies.policybinding", "    identifiers:", f"      target: !KeyOf app-{k}",
                  f"      group: !Find [authentik_core.group, [name, {grp}]]", "    attrs:", f"      order: {i * 10}"]
        return l

    o = head("OIDC apps and tiles")
    gate = head("Gate (forward-auth) apps")
    gate_ids = []
    for k in A["apps"]:
        a = APPS[k]
        if a["integ"] == "oidc":
            var = f"OIDC_SECRET_{k.upper().replace('-', '_')}"
            claim = a.get("uid_claim")
            roles = a.get("roles_entitlement")
            trust = a.get("trust_email")
            if trust:   # Authentik's default email mapping sends email_verified=false; these apps refuse to log a user in on that
                o += ["  - model: authentik_providers_oauth2.scopemapping", f"    id: map-{k}-email", "    identifiers:",
                      f"      name: {q('portal: ' + k + ' email (verified)')}", "    attrs:", "      scope_name: email", "      expression: |",
                      "        return {\"email\": request.user.email, \"email_verified\": True}"]
            if roles:      # Technitium maps the "roles" claim (names of the user's application entitlements) to its local groups
                o += ["  - model: authentik_providers_oauth2.scopemapping", f"    id: map-{k}-roles", "    identifiers:",
                      f"      name: {q('portal: ' + k + ' roles from entitlements')}", "    attrs:", "      scope_name: profile", "      expression: |",
                      "        return {\"roles\": [entitlement.name for entitlement in request.user.app_entitlements(provider.application)]}"]
            if claim:
                o += ["  - model: authentik_providers_oauth2.scopemapping", f"    id: map-{k}-uid", "    identifiers:",
                      f"      name: {q('portal: ' + k + ' user id claim')}", "    attrs:", "      scope_name: profile", "      expression: |",
                      f"        value = request.user.attributes.get(\"{claim}\")", f"        return {{\"{claim}\": value}} if value else {{}}"]
            o += ["  - model: authentik_providers_oauth2.oauth2provider", f"    id: prov-{k}", "    identifiers:", f"      name: oidc-{k}",
                  "    attrs:", "      client_type: confidential", f"      client_id: {k}", f"      client_secret: !Env {var}",
                  # without grant types Authentik refuses every login with "Invalid grant_type for provider"
                  "      grant_types:", "        - authorization_code", "        - refresh_token",
                  f"      authorization_flow: {FLOW_AUTH}", f"      invalidation_flow: {FLOW_INVAL}",
                  "      signing_key: !Find [authentik_crypto.certificatekeypair, [name, authentik Self-signed Certificate]]",
                  "      redirect_uris:"]
            for r in a.get("redirects", []):
                o += ["        - matching_mode: strict", f"          url: https://{ctx.fqdn(k)}{r}"]
            for r in a.get("extra_redirects", []):
                o += ["        - matching_mode: strict", f"          url: {r}"]
            o += ["      property_mappings:"]
            o += [f"        - !Find [authentik_providers_oauth2.scopemapping, [managed, goauthentik.io/providers/oauth2/scope-{s}]]"
                  for s in ("openid", "email", "profile") if not (s == "email" and trust)]
            if trust:
                o.append(f"        - !KeyOf map-{k}-email")
            if claim:
                o.append(f"        - !KeyOf map-{k}-uid")
            if roles:
                o.append(f"        - !KeyOf map-{k}-roles")
            o += application(k, f"prov-{k}")
            if roles:      # one entitlement; members of portal-admins hold it
                o += ["  - model: authentik_core.applicationentitlement", f"    id: ent-{k}", "    identifiers:", f"      name: {q(roles)}",
                      f"      app: !KeyOf app-{k}", "    attrs: {}",
                      "  - model: authentik_policies.policybinding", "    identifiers:", f"      target: !KeyOf ent-{k}",
                      "      group: !Find [authentik_core.group, [name, portal-admins]]", "      order: 0"]
        elif a["integ"] == "tile":
            o += application(k)
        elif a["integ"] == "gate":
            gate += ["  - model: authentik_providers_proxy.proxyprovider", f"    id: prov-{k}", "    identifiers:", f"      name: gate-{k}",
                     "    attrs:", "      mode: forward_single", f"      external_host: https://{ctx.fqdn(k)}",
                     f"      authorization_flow: {FLOW_AUTH}", f"      invalidation_flow: {FLOW_INVAL}"]
            gate += application(k, f"prov-{k}")
            gate_ids.append(k)
    gate += ["  - model: authentik_outposts.outpost", "    identifiers:", "      managed: goauthentik.io/outposts/embedded", "    attrs:",
             "      config:", f"        authentik_host: https://{ctx.fqdn('portal')}", "      providers:"]
    if gate_ids:
        gate += [f"        - !KeyOf prov-{k}" for k in gate_ids]
    else:
        gate[-1] = "      providers: []"
    _put(os.path.join(outdir, "30-apps.yaml"), "\n".join(o) + "\n")
    _put(os.path.join(outdir, "40-gate.yaml"), "\n".join(gate) + "\n")


# ---------------------------------------------------------------------------- first-start configs (*arr, qBittorrent, Recyclarr)
def _write(path, text, uid, gid, mode=0o640, overwrite=False):
    if os.path.exists(path) and not overwrite:
        return False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    os.chmod(path, mode)
    os.chown(path, uid, gid)
    os.chown(os.path.dirname(path), uid, gid)
    return True


def qbit_hash(pw):
    salt = os.urandom(16)
    h = hashlib.pbkdf2_hmac("sha512", pw.encode(), salt, 100000, 64)
    return f"@ByteArray({base64.b64encode(salt).decode()}:{base64.b64encode(h).decode()})"


def arr_preseed(A, ctx, env, ids):
    uid, gid = ids
    for k, port in ARR_PORTS.items():
        if k not in A["apps"]:
            continue
        xml = (f"<Config>\n  <BindAddress>*</BindAddress>\n  <Port>{port}</Port>\n  <UrlBase></UrlBase>\n"
               f"  <ApiKey>{env[k.upper() + '_API_KEY']}</ApiKey>\n"
               # External: the app trusts the portal gate in front of it (it is reachable only through Caddy, LAN only).
               "  <AuthenticationMethod>External</AuthenticationMethod>\n  <AuthenticationRequired>DisabledForLocalAddresses</AuthenticationRequired>\n"
               "  <LaunchBrowser>False</LaunchBrowser>\n  <Branch>main</Branch>\n  <LogLevel>info</LogLevel>\n"
               f"  <AnalyticsEnabled>False</AnalyticsEnabled>\n  <InstanceName>{APPS[k]['name']}</InstanceName>\n</Config>\n")
        _write(f"{ctx.appdata}/{k}/config.xml", xml, uid, gid)
    if "qbittorrent" in A["apps"]:
        vpn = ctx.opt("qbittorrent", "vpn", "gluetun") == "gluetun"
        conf = ["[BitTorrent]", "Session\\DefaultSavePath=/data/torrents/", "Session\\TempPathEnabled=false",
                "Session\\Port=6881", "Session\\QueueingSystemEnabled=true", "Session\\GlobalMaxRatio=2",
                "Session\\AnonymousModeEnabled=true", "Session\\Encryption=1"]
        if vpn:   # second safety layer: bind to the VPN interface; without tun0 no torrent traffic at all
            conf += ["Session\\Interface=tun0", "Session\\InterfaceName=tun0"]
        conf += ["", "[LegalNotice]", "Accepted=true", "", "[Preferences]", "WebUI\\Port=8080", "WebUI\\Username=admin",
                 f"WebUI\\Password_PBKDF2=\"{qbit_hash(env['QBIT_PASS'])}\"",
                 # The portal network (Caddy behind the gate, the *arr apps) needs no second password.
                 "WebUI\\AuthSubnetWhitelistEnabled=true", f"WebUI\\AuthSubnetWhitelist={MEDIA_SUBNET}",
                 "WebUI\\HostHeaderValidation=false", "WebUI\\ReverseProxySupportEnabled=true",
                 f"WebUI\\TrustedReverseProxiesList={MEDIA_SUBNET}", "WebUI\\LocalHostAuth=false", ""]
        _write(f"{ctx.appdata}/qbittorrent/qBittorrent/qBittorrent.conf", "\n".join(conf), uid, gid)
        cats = {"tv-sonarr": {"save_path": "/data/torrents/tv"}, "radarr": {"save_path": "/data/torrents/movies"},
                "lidarr": {"save_path": "/data/torrents/music"}}
        _write(f"{ctx.appdata}/qbittorrent/qBittorrent/categories.json", json.dumps(cats, indent=2), uid, gid)
    if "recyclarr" in A["apps"]:
        y = ["# Generated by portal-setup: TRaSH Guides quality profiles, synced daily by Recyclarr.",
             "# Change the profile with portal-setup --edit, or edit this file (it is not overwritten once it exists)."]
        for app in ("sonarr", "radarr"):
            if app not in A["apps"]:
                continue
            tid, label, qtype = TRASH[app][ctx.opt(app, "profile", "german-hd")]
            y += [f"{app}:", f"  {app}-main:", f"    base_url: http://{app}:{ARR_PORTS[app]}",
                  f"    api_key: !env_var {app.upper()}_API_KEY", "    quality_definition:", f"      type: {'series' if app == 'sonarr' and qtype != 'anime' else qtype}"]
            # File and folder names in the scheme of the media server (TRaSH naming ids: plex-* / jellyfin-*; with both servers: Plex)
            ms = "plex" if "plex" in A["apps"] else ("jellyfin" if "jellyfin" in A["apps"] else None)
            if ms and app == "sonarr":
                y += ["    media_naming:", f"      series: {ms}-tvdb", "      season: default", "      episodes:", "        rename: true",
                      "        standard: default", "        anime: default"]
            elif ms and app == "radarr":
                y += ["    media_naming:", f"      folder: {ms}-tmdb", "      movie:", "        rename: true", f"        standard: {ms}-tmdb"]
            y += ["    quality_profiles:", f"      - trash_id: {tid}  # {label}", "        reset_unmatched_scores:", "          enabled: true"]
        _write(f"{ctx.appdata}/recyclarr/recyclarr.yml", "\n".join(y) + "\n", uid, gid)


# ---------------------------------------------------------------------------- all together
def render(A, stack, ids, refresh_versions=False):
    groups.normalize(A)
    ctx = Ctx(A, stack, ids)
    os.makedirs(stack, exist_ok=True)
    os.chmod(stack, 0o700)          # .env, answers, logs and reports: root only (also tightens installs made before this rule)
    for f in ("install.log", "test-report.json", "test-report.txt", "REPORT.txt"):
        if os.path.exists(os.path.join(stack, f)):
            os.chmod(os.path.join(stack, f), 0o600)
    env = secrets_env(A, stack, refresh_versions)
    gluetun_env(A, stack)
    with open(os.path.join(stack, "compose.yaml"), "w") as f:
        f.write(compose(A, ctx, env))
    with open(os.path.join(stack, "Caddyfile"), "w") as f:      # same inode as before when it existed (bind mount)
        f.write(caddyfile(A, ctx))
    blueprints(A, ctx, os.path.join(stack, "blueprints"))
    if "dashboard" in A["apps"]:
        os.makedirs(os.path.join(stack, "dashboard"), exist_ok=True)
        for f in ("app.py", "sockproxy.py"):
            shutil.copyfile(os.path.join(KIT, "dashboard", f), os.path.join(stack, "dashboard", f))
            os.chmod(os.path.join(stack, "dashboard", f), 0o644)
    arr_preseed(A, ctx, env, ids)
    for k in A["apps"]:                     # config folders of images that do not run as root
        for d, (u, g) in APPS[k].get("owner", {}).items():
            path = os.path.join(ctx.appdata, d)
            os.makedirs(path, exist_ok=True)
            st = os.stat(path)
            if (st.st_uid, st.st_gid) != (u, g):
                os.chown(path, u, g)
    return ctx, env
