"""App catalog: one entry per app. The wizard offers, the renderer builds and the installer wires what is listed here.

Fields:
  name, cat (category), desc/notes {de, en}, usecases: keys from USECASES
  arch:   architectures with images ("amd64", "arm64")
  ram:    rough RAM need in MB while idle/normal use (shown to the user, summed up against the machine's RAM)
  integ:  "oidc"  the app logs users in through the portal (OpenID Connect, one login for everything)
          "gate"  the app has no (good) login of its own; the portal gate (forward-auth) sits in front of it
          "tile"  the app keeps its own accounts; the portal shows only a tile (link)
          "infra" no web login (DNS, VPN, backups, Time Machine)
  expose: default reach: "public" (internet allowed) or "lan" (home network / VPN only); lan_only: True = never public
  host:   default subdomain;  port: the app's web port inside its container (Caddy target)
  suggest: ids of the wizard's suggested groups that get this app ("family" = everyday apps, "media" = media).
          [] = admin-only app: only portal admins ever see it (*arr, downloads, DNS/VPN admin, logs, monitoring, dashboard). The wizard does
          not offer these for user groups on purpose: they control the server, other people's downloads or the network (see kit/groups.py).
  svc(ctx): compose services of the app (dict);  needs: apps it requires
"""

# ---------------------------------------------------------------------------- use cases (wizard step "use cases")
USECASES = {
    "photos":  ("Fotos und Videos sichern und teilen", "Back up and share photos and videos"),
    "files":   ("Dateien, Kalender, Kontakte (Cloud-Ersatz)", "Files, calendar, contacts (cloud replacement)"),
    "pw":      ("Passwörter gemeinsam verwalten", "Shared password manager"),
    "docs":    ("Papierdokumente scannen und durchsuchen", "Scan and search paper documents"),
    "media":   ("Filme, Serien, Musik streamen", "Stream movies, shows, music"),
    "arr":     ("Medien automatisch verwalten (*arr nach TRaSH Guides)", "Manage media automatically (*arr per TRaSH Guides)"),
    "music":   ("Musik sammeln und streamen (Lidarr + Mediaserver)", "Collect and stream music (Lidarr + media server)"),
    "home":    ("Haushalt: Rezepte, Werkzeuge", "Household: recipes, tools"),
    "lab":     ("Homelab: Überwachung, Werkzeuge", "Homelab: monitoring, tools"),
    "net":     ("Netzwerk: Werbeblocker/DNS, VPN von unterwegs", "Network: ad blocker/DNS, VPN on the go"),
    "backup":  ("Mac-Backup (Time Machine) im Heimnetz", "Mac backup (Time Machine) at home"),
}

PROFILES = {
    "family-basic": (("Alltag Basis", "Everyday basic"), ["nextcloud", "immich", "vaultwarden"]),
    "family-plus":  (("Alltag Plus", "Everyday plus"), ["nextcloud", "immich", "vaultwarden", "paperless", "mealie", "stirling", "kuma"]),
    "media":        (("Medien", "Media"), ["jellyfin", "seerr", "prowlarr", "sonarr", "radarr", "bazarr", "recyclarr", "qbittorrent", "kuma"]),
    "homelab":      (("Homelab", "Homelab"), ["kuma", "dozzle", "arcane", "it-tools", "stirling", "pihole", "wg-easy"]),
}

from .versions import IMG

AMD, ARM = "amd64", "arm64"
BOTH = [AMD, ARM]


def _pg(name, db, user, pwvar, ctx, image=IMG["postgres16"]):
    return {name: {
        "image": image, "container_name": name, "restart": "unless-stopped",
        "environment": {"POSTGRES_DB": db, "POSTGRES_USER": user, "POSTGRES_PASSWORD": "${%s}" % pwvar},
        "volumes": [f"{ctx.appdata}/{name}:/var/lib/postgresql/data"],
        "healthcheck": {"test": ["CMD-SHELL", f"pg_isready -U {user} -d {db}"], "interval": "10s", "timeout": "5s", "retries": 10},
        "networks": ["backend"]}}


def _redis(name):
    return {name: {"image": IMG["redis"], "container_name": name, "restart": "unless-stopped",
                   "command": ["redis-server", "--save", "", "--appendonly", "no"], "networks": ["backend"]}}


def _lsio(ctx, name, image, extra_vol=None, port=None):
    """linuxserver.io image with the TRaSH layout: one /data mount (torrents + media on the same file system = hardlinks)."""
    s = {"image": image, "container_name": name, "restart": "unless-stopped",
         "environment": {"PUID": ctx.puid, "PGID": ctx.pgid, "UMASK": "002", "TZ": ctx.tz},
         "volumes": [f"{ctx.appdata}/{name}:/config"] + (extra_vol if extra_vol is not None else [f"{ctx.data}:/data"]),
         "networks": ["portal"]}
    return {name: s}


def _ca(ctx):
    """Containers that call the portal over HTTPS must trust Caddy's own CA when it issues the certificates (LAN mode)."""
    return [f"{ctx.stack}/ca:/portal-ca:ro"] if ctx.internal_ca else []


# ---------------------------------------------------------------------------- services per app
def svc_nextcloud(ctx):
    env = {"POSTGRES_HOST": "nextcloud-db", "POSTGRES_DB": "nextcloud", "POSTGRES_USER": "nextcloud",
           "POSTGRES_PASSWORD": "${NC_DB_PASS}", "REDIS_HOST": "nextcloud-redis",
           "NEXTCLOUD_ADMIN_USER": "ncadmin", "NEXTCLOUD_ADMIN_PASSWORD": "${NC_ADMIN_PASS}",
           "NEXTCLOUD_TRUSTED_DOMAINS": ctx.fqdn("nextcloud"), "TRUSTED_PROXIES": ctx.portal_subnet,
           "OVERWRITEHOST": ctx.fqdn("nextcloud"), "OVERWRITEPROTOCOL": "https",
           "OVERWRITECLIURL": "https://" + ctx.fqdn("nextcloud"),
           "PHP_MEMORY_LIMIT": "1024M", "PHP_UPLOAD_LIMIT": ctx.opt("nextcloud", "upload", "16G"), "APACHE_BODY_LIMIT": "0",
           "TZ": ctx.tz}
    vols = [f"{ctx.appdata}/nextcloud:/var/www/html", f"{ctx.files}/nextcloud:/var/www/html/data"] + _ca(ctx)
    s = {"nextcloud": {"image": "docker.io/library/nextcloud:${NEXTCLOUD_TAG}", "container_name": "nextcloud",
                       "restart": "unless-stopped", "environment": env, "volumes": vols,
                       "depends_on": {"nextcloud-db": {"condition": "service_healthy"}, "nextcloud-redis": {"condition": "service_started"}},
                       "networks": ["portal", "backend"]},
         "nextcloud-cron": {"image": "docker.io/library/nextcloud:${NEXTCLOUD_TAG}", "container_name": "nextcloud-cron",
                            "restart": "unless-stopped", "entrypoint": "/cron.sh", "environment": env, "volumes": vols,
                            "depends_on": ["nextcloud"], "networks": ["portal", "backend"]}}
    s.update(_pg("nextcloud-db", "nextcloud", "nextcloud", "NC_DB_PASS", ctx))
    s.update(_redis("nextcloud-redis"))
    return s


def svc_immich(ctx):
    env = {"DB_HOSTNAME": "immich-db", "DB_USERNAME": "immich", "DB_PASSWORD": "${IMMICH_DB_PASS}", "DB_DATABASE_NAME": "immich",
           "REDIS_HOSTNAME": "immich-redis", "TZ": ctx.tz}
    if ctx.internal_ca:
        env["NODE_EXTRA_CA_CERTS"] = "/portal-ca/root.crt"
    s = {"immich-server": {"image": "ghcr.io/immich-app/immich-server:${IMMICH_VERSION}", "container_name": "immich-server",
                           "restart": "unless-stopped", "environment": env,
                           "volumes": [f"{ctx.files}/immich:/data", "/etc/localtime:/etc/localtime:ro"] + _ca(ctx),
                           "depends_on": {"immich-db": {"condition": "service_healthy"}, "immich-redis": {"condition": "service_started"}},
                           "networks": ["portal", "backend"]}}
    if ctx.opt("immich", "ml", True):
        s["immich-ml"] = {"image": "ghcr.io/immich-app/immich-machine-learning:${IMMICH_VERSION}", "container_name": "immich-ml",
                          "restart": "unless-stopped", "volumes": [f"{ctx.appdata}/immich-ml:/cache"], "networks": ["portal"]}
    s.update(_pg("immich-db", "immich", "immich", "IMMICH_DB_PASS", ctx,
                 image=IMG["immich-postgres"]))
    s["immich-db"]["environment"]["POSTGRES_INITDB_ARGS"] = "--data-checksums"
    s["immich-db"]["shm_size"] = "128mb"
    s.update(_redis("immich-redis"))
    return s


def svc_vaultwarden(ctx):
    return {"vaultwarden": {"image": IMG["vaultwarden"], "container_name": "vaultwarden",
                            "restart": "unless-stopped",
                            "environment": {"DOMAIN": "https://" + ctx.fqdn("vaultwarden"), "SIGNUPS_ALLOWED": "false",
                                            "INVITATIONS_ALLOWED": "true", "SHOW_PASSWORD_HINT": "false",
                                            "ADMIN_TOKEN": "${VW_ADMIN_TOKEN}", "TZ": ctx.tz},
                            "volumes": [f"{ctx.appdata}/vaultwarden:/data"], "networks": ["portal"]}}


def svc_paperless(ctx):
    prov = ('{"openid_connect":{"OAUTH_PKCE_ENABLED":true,"APPS":[{"provider_id":"portal","name":"Portal",'
            '"client_id":"paperless","secret":"${OIDC_SECRET_PAPERLESS}","settings":{"server_url":"https://%s/application/o/paperless/.well-known/openid-configuration"}}]}}'
            % ctx.fqdn("portal"))
    env = {"PAPERLESS_DBHOST": "paperless-db", "PAPERLESS_DBPASS": "${PAPERLESS_DB_PASS}", "PAPERLESS_REDIS": "redis://paperless-redis:6379",
           "PAPERLESS_URL": "https://" + ctx.fqdn("paperless"), "PAPERLESS_SECRET_KEY": "${PAPERLESS_SECRET}",
           "PAPERLESS_TIME_ZONE": ctx.tz, "PAPERLESS_OCR_LANGUAGE": "deu+eng",
           "PAPERLESS_APPS": "allauth.socialaccount.providers.openid_connect", "PAPERLESS_SOCIALACCOUNT_PROVIDERS": prov,
           "PAPERLESS_SOCIAL_AUTO_SIGNUP": "true", "PAPERLESS_SOCIALACCOUNT_ALLOW_SIGNUPS": "true",
           "PAPERLESS_DISABLE_REGULAR_LOGIN": "false", "PAPERLESS_REDIRECT_LOGIN_TO_SSO": "true",
           "PAPERLESS_ADMIN_USER": "paperlessadmin", "PAPERLESS_ADMIN_PASSWORD": "${PAPERLESS_ADMIN_PASS}",
           "USERMAP_UID": ctx.puid, "USERMAP_GID": ctx.pgid}
    if ctx.internal_ca:
        env["REQUESTS_CA_BUNDLE"] = env["SSL_CERT_FILE"] = "/portal-ca/bundle.crt"
    s = {"paperless": {"image": IMG["paperless"], "container_name": "paperless", "restart": "unless-stopped",
                       "environment": env,
                       "volumes": [f"{ctx.appdata}/paperless/data:/usr/src/paperless/data", f"{ctx.files}/paperless/media:/usr/src/paperless/media",
                                   f"{ctx.files}/paperless/consume:/usr/src/paperless/consume"] + _ca(ctx),
                       "depends_on": {"paperless-db": {"condition": "service_healthy"}}, "networks": ["portal", "backend"]}}
    s.update(_pg("paperless-db", "paperless", "paperless", "PAPERLESS_DB_PASS", ctx))
    s.update(_redis("paperless-redis"))
    return s


def svc_mealie(ctx):
    env = {"BASE_URL": "https://" + ctx.fqdn("mealie"), "ALLOW_SIGNUP": "false", "TZ": ctx.tz, "PUID": ctx.puid, "PGID": ctx.pgid,
           "OIDC_AUTH_ENABLED": "true", "OIDC_SIGNUP_ENABLED": "true",
           "OIDC_CONFIGURATION_URL": f"https://{ctx.fqdn('portal')}/application/o/mealie/.well-known/openid-configuration",
           "OIDC_CLIENT_ID": "mealie", "OIDC_CLIENT_SECRET": "${OIDC_SECRET_MEALIE}", "OIDC_AUTO_REDIRECT": "true",
           "OIDC_PROVIDER_NAME": "Portal", "OIDC_ADMIN_GROUP": "portal-admins", "OIDC_USER_GROUP": "",
           "OIDC_REMEMBER_ME": "true"}
    if ctx.internal_ca:
        env["REQUESTS_CA_BUNDLE"] = env["SSL_CERT_FILE"] = "/portal-ca/bundle.crt"
    return {"mealie": {"image": IMG["mealie"], "container_name": "mealie", "restart": "unless-stopped",
                       "environment": env, "volumes": [f"{ctx.appdata}/mealie:/app/data"] + _ca(ctx), "networks": ["portal"]}}


def svc_arcane(ctx):
    # Arcane: Docker manager with portal login. It lists every container with the image tag that runs and (through the update labels the kit puts on
    # each service, see render.update_labels) the newer version that exists. By default it can only READ Docker (proxy without POST): nothing can be
    # started, stopped or updated from the browser, so it cannot bypass `portal-ctl update` (backup + restore point + test). answers.json
    # opts.arcane.manage=true opens the proxy for start/stop/restart/update: that is root on the host for everyone who may log in (admins only).
    manage = bool(ctx.opt("arcane", "manage", False))
    proxy = {"CONTAINERS": "1", "IMAGES": "1", "NETWORKS": "1", "VOLUMES": "1", "INFO": "1", "EVENTS": "1", "VERSION": "1", "PING": "1",
             "DISTRIBUTION": "1", "SYSTEM": "1", "POST": "1" if manage else "0"}
    env = {"DOCKER_HOST": "tcp://arcaneproxy:2375", "ARCANE_ENCRYPTION_KEY": "${ARCANE_ENC_KEY}", "ARCANE_APP_URL": "https://" + ctx.fqdn("arcane"),
           "ARCANE_ANALYTICS_ENABLED": "false", "TZ": ctx.tz,
           # break-glass account (local login stays on: when the portal is down it is the only way in); its password is in `portal-ctl secrets`
           "ARCANE_DEFAULT_ADMIN_PASSWORD": "${ARCANE_ADMIN_PASS}",
           "ARCANE_OIDC_ENABLED": "true", "ARCANE_OIDC_CLIENT_ID": "arcane", "ARCANE_OIDC_CLIENT_SECRET": "${OIDC_SECRET_ARCANE}",
           "ARCANE_OIDC_ISSUER_URL": f"https://{ctx.fqdn('portal')}/application/o/arcane",
           "ARCANE_OIDC_SCOPES": "openid email profile", "ARCANE_OIDC_GROUPS_CLAIM": "groups",
           "ARCANE_OIDC_ROLE_MAPPINGS": '[{"claimValue":"portal-admins","roleId":"role_admin"}]',
           "ARCANE_OIDC_AUTO_REDIRECT_TO_PROVIDER": "true", "ARCANE_OIDC_PROVIDER_NAME": "Portal"}
    if ctx.internal_ca:
        env["SSL_CERT_FILE"] = "/portal-ca/bundle.crt"
    return {"arcane": {"image": IMG["arcane"], "container_name": "arcane", "restart": "unless-stopped", "environment": env,
                       "volumes": [f"{ctx.appdata}/arcane:/app/data"] + _ca(ctx), "depends_on": ["arcaneproxy"], "networks": ["portal", "arcanenet"],
                       "healthcheck": {"test": ["CMD", "./arcane", "health", "--timeout", "2s"], "interval": "30s", "timeout": "5s", "retries": 5,
                                       "start_period": "30s"}},
            "arcaneproxy": {"image": IMG["dockerproxy"], "container_name": "arcaneproxy", "restart": "unless-stopped", "environment": proxy,
                            "volumes": ["/var/run/docker.sock:/var/run/docker.sock:ro"], "networks": ["arcanenet"]}}


def svc_simple(name, image, port_env=None, vols=None, env=None):
    def f(ctx):
        return {name: {"image": image, "container_name": name, "restart": "unless-stopped", "environment": env or {},
                       "volumes": [v.format(appdata=ctx.appdata) for v in (vols or [])], "networks": ["portal"]}}
    return f


def svc_dozzle(ctx):
    # Dozzle reads logs (which may contain secrets: hence admins + LAN only). It no longer gets the raw Docker socket (= root on the host):
    # a proxy without POST lets it read, never start/stop/exec.
    return {"dozzle": {"image": IMG["dozzle"], "container_name": "dozzle", "restart": "unless-stopped",
                       "environment": {"DOZZLE_NO_ANALYTICS": "true", "DOCKER_HOST": "tcp://dozzleproxy:2375"},
                       "depends_on": ["dozzleproxy"], "networks": ["portal", "dozzlenet"]},
            "dozzleproxy": {"image": IMG["dockerproxy"], "container_name": "dozzleproxy", "restart": "unless-stopped",
                            "environment": {"CONTAINERS": "1", "INFO": "1", "EVENTS": "1", "VERSION": "1", "POST": "0", "PING": "1"},
                            "volumes": ["/var/run/docker.sock:/var/run/docker.sock:ro"], "networks": ["dozzlenet"]}}


def _dns_lines(ctx):
    """Split DNS: the portal names answer with this server's LAN address. With a Cloudflare tunnel only the home-network names
    (the public ones keep resolving to Cloudflare, so their certificates stay valid); otherwise the whole domain."""
    if ctx.A["access"] != "cloudflare":
        return f"address=/{ctx.domain}/{ctx.lan_ip}"
    hosts = [ctx.fqdn(k) for k in ctx.A["apps"] if APPS[k]["host"] and not ctx.public(k)]
    return ";".join(f"address=/{h}/{ctx.lan_ip}" for h in hosts)


def svc_dashboard(ctx):
    # Read-only view of host and app health. The Docker API is reached only through a socket proxy that allows listing and stats
    # (no start/stop/exec, no secrets) and sits on its own internal network together with the dashboard, so no other container can use it.
    disks = [("appdata", ctx.appdata), ("files", ctx.files), ("data", ctx.data), ("backup", ctx.A["paths"]["backup"])]
    seen, mounts, labels = set(), [], []
    for label, path in disks:
        if path in seen:
            continue
        seen.add(path)
        mounts.append(f"{path}:/mnt/{label}:ro")
        labels.append(f"{label}=/mnt/{label}")
    tight = {"read_only": True, "cap_drop": ["ALL"], "security_opt": ["no-new-privileges:true"]}
    return {"dashboard": {"image": IMG["python"], "container_name": "dashboard", "restart": "unless-stopped",
                          "command": ["python", "/app/app.py"], "user": "65534:65534", **tight,
                          "environment": {"DOCKER_URL": "http://dockerproxy:2375", "DISKS": ",".join(labels), "LANG_UI": ctx.A["lang"], "INTERVAL": "10", "TZ": ctx.tz,
                                          "MANAGER_URL": ("https://" + ctx.fqdn("arcane")) if "arcane" in ctx.A["apps"] else ""},
                          "volumes": [f"{ctx.stack}/dashboard/app.py:/app/app.py:ro"] + mounts,
                          "depends_on": ["dockerproxy"], "networks": ["portal", "dashnet"]},
            # allow-list: GET /containers/json and /containers/<id>/stats only (a general proxy with CONTAINERS=1 would also hand out every
            # container's environment = all secrets, and files via /archive)
            "dockerproxy": {"image": IMG["python"], "container_name": "dockerproxy", "restart": "unless-stopped", **tight,
                            "command": ["python", "/app/sockproxy.py"], "environment": {"PYTHONDONTWRITEBYTECODE": "1"},
                            "volumes": ["/var/run/docker.sock:/var/run/docker.sock", f"{ctx.stack}/dashboard/sockproxy.py:/app/sockproxy.py:ro"],
                            "networks": ["dashnet"]}}


def svc_pihole(ctx):
    # Local DNS: every portal name resolves to this server inside the home network (split DNS). Needs port 53 on the LAN address.
    return {"pihole": {"image": IMG["pihole"], "container_name": "pihole", "restart": "unless-stopped",
                       "environment": {"TZ": ctx.tz, "FTLCONF_webserver_api_password": "${PIHOLE_PASS}",
                                       "FTLCONF_dns_listeningMode": "ALL",
                                       "FTLCONF_misc_dnsmasq_lines": _dns_lines(ctx)},
                       "ports": [f"{ctx.lan_ip}:53:53/tcp", f"{ctx.lan_ip}:53:53/udp"],
                       "volumes": [f"{ctx.appdata}/pihole:/etc/pihole"], "networks": ["portal"]}}


def svc_technitium(ctx):
    # Full DNS server with a web console. Port 53 on the LAN address; the console (5380) is reachable only through Caddy.
    # The first start reads the admin password from the environment; afterwards it lives in the data folder. Native OIDC (v15+).
    env = {"DNS_SERVER_DOMAIN": ctx.fqdn("technitium"), "DNS_SERVER_ADMIN_PASSWORD": "${TECH_ADMIN_PASS}", "TZ": ctx.tz}
    if ctx.internal_ca:     # the SSO back channel calls https://portal.<domain>, signed by Caddy's own CA
        env["SSL_CERT_FILE"] = "/portal-ca/bundle.crt"
    return {"technitium": {"image": IMG["technitium"], "container_name": "technitium", "restart": "unless-stopped",
                           "environment": env, "ports": [f"{ctx.lan_ip}:53:53/tcp", f"{ctx.lan_ip}:53:53/udp"],
                           "volumes": [f"{ctx.appdata}/technitium:/etc/dns"] + _ca(ctx), "networks": ["portal"]}}


def svc_wgeasy(ctx):
    # WireGuard VPN with a web UI. The first visit of the web UI runs its own setup (admin account, endpoint).
    return {"wg-easy": {"image": IMG["wg-easy"], "container_name": "wg-easy", "restart": "unless-stopped",
                        "environment": {"INSECURE": "false"},
                        "cap_add": ["NET_ADMIN"],          # WireGuard is in the kernel (>= 5.6): no module loading from a container
                        "sysctls": {"net.ipv4.ip_forward": "1", "net.ipv4.conf.all.src_valid_mark": "1"},
                        "ports": ["51820:51820/udp"], "volumes": [f"{ctx.appdata}/wg-easy:/etc/wireguard"],
                        "networks": ["portal"]}}


def svc_timemachine(ctx):
    # SMB share for Time Machine (macOS). LAN only: SMB never belongs on the internet; use the VPN when away.
    return {"timemachine": {"image": IMG["timemachine"], "container_name": "timemachine", "restart": "unless-stopped",
                            # design choice: published on the LAN address only (host networking opened SMB on every interface);
                            # Macs connect once with Finder > Connect to Server: smb://<server-ip>/ (no Bonjour discovery across the bridge)
                            "ports": [f"{ctx.lan_ip}:445:445/tcp"], "networks": ["tmnet"],
                            "environment": {"TM_USERNAME": "timemachine", "PASSWORD": "${TM_PASS}", "TM_UID": ctx.puid, "TM_GID": ctx.pgid,
                                            "VOLUME_SIZE_LIMIT": ctx.opt("timemachine", "size", "1 T"), "SET_PERMISSIONS": "false"},
                            "volumes": [f"{ctx.files}/timemachine:/opt/timemachine", f"{ctx.appdata}/timemachine-var:/var/lib/samba"],
                            "tmpfs": ["/run/samba"]}}


# --- media / *arr (TRaSH Guides layout) ---
def svc_qbittorrent(ctx):
    mode = ctx.opt("qbittorrent", "vpn", "gluetun")
    s = _lsio(ctx, "qbittorrent", IMG["qbittorrent"])
    q = s["qbittorrent"]
    q["environment"]["WEBUI_PORT"] = "8080"
    q["environment"]["TORRENTING_PORT"] = "6881"
    if mode == "gluetun":
        # Kill switch by design: qBittorrent has NO network of its own, it lives in gluetun's network namespace.
        # If the VPN is down, gluetun's firewall drops everything: no traffic leaves with the home IP.
        q.pop("networks")
        q["network_mode"] = "service:gluetun"
        # (render.compose sets service_started: with service_healthy "up -d" fails while the VPN is not connected)
        g = {"image": IMG["gluetun"], "container_name": "gluetun", "restart": "unless-stopped",
             "cap_add": ["NET_ADMIN"], "devices": ["/dev/net/tun:/dev/net/tun"],
             "env_file": ["gluetun.env"],
             "environment": {"TZ": ctx.tz, "FIREWALL_OUTBOUND_SUBNETS": ctx.lan_subnet, "HTTP_CONTROL_SERVER_LOG": "off"},
             "volumes": [f"{ctx.appdata}/gluetun:/gluetun"], "networks": ["portal"]}
        if ctx.opt("qbittorrent", "portforward", False):
            # The provider gives us a forwarded port; gluetun writes it into qBittorrent (better seeding/connectability).
            g["environment"]["VPN_PORT_FORWARDING"] = "on"
            g["environment"]["VPN_PORT_FORWARDING_UP_COMMAND"] = (
                "/bin/sh -c 'wget -O- -nv --retry-connrefused --post-data "
                "\"json={\\\"listen_port\\\":{{PORTS}}}\" http://127.0.0.1:8080/api/v2/app/setPreferences 2>&1'")
        s["gluetun"] = g
    return s


def arr(name, image, port):
    def f(ctx):
        return _lsio(ctx, name, image)
    return f


def svc_bazarr(ctx):
    return _lsio(ctx, "bazarr", IMG["bazarr"], extra_vol=[f"{ctx.data}/media:/data/media"])


def svc_recyclarr(ctx):
    return {"recyclarr": {"image": IMG["recyclarr"], "container_name": "recyclarr", "restart": "unless-stopped",
                          "user": f"{ctx.puid}:{ctx.pgid}",
                          "environment": {"TZ": ctx.tz, "CRON_SCHEDULE": "@daily", "RECYCLARR_CREATE_CONFIG": "false"},
                          "env_file": ["arr-keys.env"],
                          "volumes": [f"{ctx.appdata}/recyclarr:/config"], "networks": ["portal"]}}


def svc_jellyfin(ctx):
    s = _lsio(ctx, "jellyfin", IMG["jellyfin"], extra_vol=[f"{ctx.data}/media:/data/media"])
    if ctx.opt("jellyfin", "hwaccel", False):
        s["jellyfin"]["devices"] = ["/dev/dri:/dev/dri"]
    return s


def svc_k7(ctx):
    # K7: movies, shows and music in one server with native OIDC. Needs PostgreSQL (v18 keeps its data one level higher: /var/lib/postgresql).
    env = {"Database__Provider": "Postgres", "Database__Server": "k7-db", "Database__Port": "5432", "Database__UserID": "k7",
           "Database__Password": "${K7_DB_PASS}", "Database__Name": "K7", "SECURITY__APIKEYS__HASHSECRET": "${K7_HASH_SECRET}",
           "SECURITY__FORCEHTTPS": "true", "BaseUrl": "https://" + ctx.fqdn("k7"), "Server__Name": "Portal",
           "Paths__Config": "/data/config", "Paths__Metadatas": "/data/metadatas", "Paths__Logs": "/data/logs", "Paths__Transcoding": "/data/transcoding",
           "PUID": ctx.puid, "PGID": ctx.pgid, "TZ": ctx.tz,
           "Authentication__Oidc__Enabled": "true", "Authentication__Oidc__Authority": f"https://{ctx.fqdn('portal')}/application/o/k7/",
           "Authentication__Oidc__ClientId": "k7", "Authentication__Oidc__ClientSecret": "${OIDC_SECRET_K7}",
           "Authentication__Oidc__Scopes": "openid,profile,email", "Authentication__Oidc__DisplayName": "Portal",
           "Authentication__Oidc__AutomaticAccountCreation": "true"}
    if ctx.internal_ca:
        env["SSL_CERT_FILE"] = "/portal-ca/bundle.crt"
    vols = [f"{ctx.appdata}/k7:/data", f"{ctx.data}/media/movies:/media/movies:ro", f"{ctx.data}/media/tv:/media/series:ro",
            f"{ctx.data}/media/music:/media/music:ro"] + _ca(ctx)
    s = {"k7": {"image": IMG["k7"], "container_name": "k7", "restart": "unless-stopped", "environment": env, "volumes": vols,
                "depends_on": {"k7-db": {"condition": "service_healthy"}}, "networks": ["portal", "backend"]}}
    if ctx.opt("k7", "hwaccel", False):
        s["k7"]["devices"] = ["/dev/dri:/dev/dri"]
    s["k7-db"] = {"image": IMG["postgres18"], "container_name": "k7-db", "restart": "unless-stopped",
                  "environment": {"POSTGRES_DB": "K7", "POSTGRES_USER": "k7", "POSTGRES_PASSWORD": "${K7_DB_PASS}"},
                  "volumes": [f"{ctx.appdata}/k7-db:/var/lib/postgresql"],
                  "healthcheck": {"test": ["CMD-SHELL", "pg_isready -U k7 -d K7"], "interval": "10s", "timeout": "5s", "retries": 10},
                  "networks": ["backend"]}
    return s


def svc_plex(ctx):
    s = _lsio(ctx, "plex", IMG["plex"], extra_vol=[f"{ctx.data}/media:/data/media"])
    p = s["plex"]
    p.pop("networks")
    p["network_mode"] = "host"    # Plex finds clients on the LAN (GDM) only with host networking
    p["environment"]["VERSION"] = "docker"
    p["environment"]["PLEX_CLAIM"] = "${PLEX_CLAIM}"
    if ctx.opt("plex", "hwaccel", False):
        p["devices"] = ["/dev/dri:/dev/dri"]
    return s


# ---------------------------------------------------------------------------- the catalog
def D(de, en):
    return {"de": de, "en": en}


APPS = {
    # ---- core apps with automatic SSO wiring
    "nextcloud": dict(name="Nextcloud", cat="cloud", usecases=["files"], arch=BOTH, ram=800, integ="oidc", expose="public", host="cloud",
                      port=80, suggest=["family"], svc=svc_nextcloud, redirects=["/apps/user_oidc/code"], uid_claim="nextcloud_uid",
                      desc=D("Dateien, Kalender, Kontakte, Desktop- und Handy-Sync.", "Files, calendar, contacts, desktop and phone sync."),
                      notes=D("Uploads über einen Cloudflare-Tunnel sind auf 100 MB pro Anfrage begrenzt; die Nextcloud-Clients teilen große Dateien automatisch.",
                              "Uploads through a Cloudflare tunnel are limited to 100 MB per request; the Nextcloud clients split large files on their own.")),
    "immich": dict(name="Immich", cat="cloud", usecases=["photos"], arch=BOTH, ram=1500, integ="oidc", expose="public", host="photos",
                   port=2283, upstream="immich-server:2283", suggest=["family"], svc=svc_immich,
                   redirects=["/auth/login", "/user-settings"], extra_redirects=["app.immich:///oauth-callback"],
                   desc=D("Fotos und Videos wie Google Fotos: Handy-Backup, Alben, Teilen, Suche.", "Photos and videos like Google Photos: phone backup, albums, sharing, search."),
                   notes=D("Gesichts- und Objekterkennung (ML) braucht etwa 1 GB RAM extra; auf ARM nur mit der CPU, also langsam. Über einen Cloudflare-Tunnel scheitern Videos über 100 MB: Handy-Backup dann im Heimnetz oder per VPN.",
                           "Face and object recognition (ML) needs about 1 GB extra RAM; on ARM CPU only, so slow. Through a Cloudflare tunnel videos over 100 MB fail: back up phones at home or over the VPN.")),
    "vaultwarden": dict(name="Vaultwarden", cat="cloud", usecases=["pw"], arch=BOTH, ram=60, integ="tile", expose="lan", host="vault",
                        port=80, suggest=["family"], svc=svc_vaultwarden,
                        desc=D("Passwort-Manager, kompatibel mit den Bitwarden-Apps.", "Password manager, works with the Bitwarden apps."),
                        notes=D("Eigene Konten (Master-Passwort), kein Portal-Login. Empfehlung: nur Heimnetz/VPN; die Apps synchronisieren unterwegs beim nächsten Kontakt.",
                                "Own accounts (master password), no portal login. Recommended: home network/VPN only; the apps sync when back in reach.")),
    "paperless": dict(name="Paperless-ngx", cat="cloud", usecases=["docs"], arch=BOTH, ram=700, integ="oidc", expose="public", host="docs",
                      port=8000, suggest=["family"], svc=svc_paperless, redirects=["/accounts/oidc/portal/login/callback/"],
                      desc=D("Dokumente scannen, Texterkennung (OCR), Volltextsuche.", "Scan documents, OCR, full-text search."), notes=D("", "")),
    "mealie": dict(name="Mealie", cat="home", usecases=["home"], arch=BOTH, ram=250, integ="oidc", expose="public", host="recipes",
                   port=9000, suggest=["family"], svc=svc_mealie, redirects=["/login"], trust_email=True,
                   desc=D("Rezepte, Wochenplan, Einkaufsliste.", "Recipes, meal plan, shopping list."), notes=D("", "")),
    # ---- gate apps (forward-auth)
    "kuma": dict(name="Uptime Kuma", cat="lab", usecases=["lab"], arch=BOTH, ram=150, integ="gate", expose="lan", host="status",
                 port=3001, upstream="kuma:3001", suggest=[], svc=svc_simple("kuma", IMG["kuma"], vols=["{appdata}/kuma:/app/data"], env={"UPTIME_KUMA_DB_TYPE": "sqlite"}),
                 desc=D("Überwacht, ob alle Dienste laufen; Statusseite.", "Watches whether all services run; status page."),
                 notes=D("Beim ersten Aufruf legt man ein Kuma-Konto an (zusätzlich zum Gate).", "On first visit you create a Kuma account (in addition to the gate).")),
    "dozzle": dict(name="Dozzle", cat="lab", usecases=["lab"], arch=BOTH, ram=40, integ="gate", expose="lan", lan_only=True, host="logs",
                   port=8080, upstream="dozzle:8080", suggest=[], svc=svc_dozzle,
                   desc=D("Container-Logs im Browser.", "Container logs in the browser."),
                   notes=D("Liest den Docker-Socket: nur für Admins, nur im Heimnetz.", "Reads the Docker socket: admins only, home network only.")),
    "arcane": dict(name="Arcane", cat="lab", usecases=["lab"], arch=BOTH, ram=120, integ="oidc", expose="lan", lan_only=True, host="docker",
                   port=3552, suggest=[], svc=svc_arcane, redirects=["/auth/oidc/callback"], trust_email=True,
                   desc=D("Docker-Verwaltung mit Portal-Login: zeigt je App die installierte Version und welche neuere es gibt.",
                          "Docker manager with portal login: shows each app's installed version and which newer one exists."),
                   notes=D("Nur im Heimnetz und nur für Admins. Standardmäßig nur lesend (kein Starten, Stoppen oder Aktualisieren im Browser): Aktualisiert wird mit "
                           "portal-ctl update (mit Sicherung und Rückweg). Wer es anders will: opts.arcane.manage=true in answers.json, dann ist jeder Admin dort root auf dem Server.",
                           "Home network only and admins only. Read-only by default (no start, stop or update from the browser): updates go through portal-ctl update "
                           "(with backup and a way back). To change that: opts.arcane.manage=true in answers.json; then every admin there is root on the server.")),
    "stirling": dict(name="Stirling PDF", cat="tools", usecases=["docs", "lab"], arch=BOTH, ram=500, integ="gate", expose="public", host="pdf",
                     port=8080, upstream="stirling:8080", suggest=["family"],
                     svc=svc_simple("stirling", IMG["stirling"], env={"SECURITY_ENABLELOGIN": "false"},
                                    vols=["{appdata}/stirling:/configs"]),
                     desc=D("PDFs zusammenfügen, teilen, umwandeln, OCR.", "Merge, split, convert PDFs, OCR."), notes=D("", "")),
    "it-tools": dict(name="IT-Tools", cat="tools", usecases=["lab"], arch=BOTH, ram=20, integ="gate", expose="public", host="tools",
                     port=80, upstream="it-tools:80", suggest=["family"], svc=svc_simple("it-tools", IMG["it-tools"]),
                     desc=D("Kleine Helfer: Passwort-Generator, QR-Codes, Umrechner.", "Small helpers: password generator, QR codes, converters."), notes=D("", "")),
    # ---- network
    "dashboard": dict(name="Dashboard", cat="lab", usecases=["lab"], arch=BOTH, ram=60, integ="gate", expose="lan", lan_only=True, host="dash",
                      port=8080, upstream="dashboard:8080", suggest=[], svc=svc_dashboard,
                      desc=D("Übersicht über den Server und die Apps: CPU, Arbeitsspeicher, Speicherplatz, Laufzeit und je App CPU/RAM und Zustand.",
                             "Overview of the server and the apps: CPU, memory, storage, uptime and per app CPU/RAM and state."),
                      notes=D("Nur im Heimnetz und nur für Admins, auch wenn das Portal eine öffentliche Domain hat. Nur lesend: Der Docker-Zugriff läuft über einen "
                              "Proxy, der nur Auflisten und Statistiken erlaubt. Ohne Verlauf (zeigt den aktuellen Wert alle 10 s).",
                              "Home network only and admins only, even if the portal has a public domain. Read-only: Docker access goes through a proxy that allows "
                              "only listing and stats. No history (shows the current value every 10 s).")),
    "pihole": dict(name="Pi-hole", cat="net", usecases=["net"], arch=BOTH, ram=100, integ="gate", expose="lan", lan_only=True, host="dns",
                   port=80, upstream="pihole:80", suggest=[], svc=svc_pihole,
                   desc=D("Werbeblocker und lokaler DNS: alle Portal-Namen zeigen im Heimnetz direkt auf diesen Server.",
                          "Ad blocker and local DNS: all portal names point straight to this server at home."),
                   notes=D("Danach im Router diesen Server als DNS-Server eintragen (DHCP-Einstellungen).", "Afterwards set this server as DNS server in the router (DHCP settings).")),
    "technitium": dict(name="Technitium DNS", cat="net", usecases=["net"], arch=BOTH, ram=200, integ="oidc", expose="lan", lan_only=True, host="dns",
                       port=5380, upstream="technitium:5380", suggest=[], svc=svc_technitium, redirects=["/sso/callback"], roles_entitlement="Technitium Admins",
                       desc=D("Vollwertiger DNS-Server mit Weboberfläche: eigene Zonen, Werbeblocker-Listen, verschlüsseltes DNS. Anmeldung per Portal (SSO).",
                              "Full DNS server with a web console: own zones, ad block lists, encrypted DNS. Login through the portal (SSO)."),
                       notes=D("Alternative zu Pi-hole (nur eines von beiden). Echtes Single Sign-On: Mitglieder von portal-admins werden Technitium-Administratoren; "
                               "das lokale Konto 'admin' (Passwort in .env, TECH_ADMIN_PASS) bleibt als Notzugang, falls DNS oder SSO ausfällt.",
                               "Alternative to Pi-hole (only one of the two). Real single sign-on: members of portal-admins become Technitium administrators; "
                               "the local account 'admin' (password in .env, TECH_ADMIN_PASS) stays as a fallback in case DNS or SSO fails.")),
    "wg-easy": dict(name="WireGuard (wg-easy)", cat="net", usecases=["net", "backup"], arch=BOTH, ram=50, integ="gate", expose="lan", lan_only=True,
                    host="vpn", port=51821, upstream="wg-easy:51821", suggest=[], svc=svc_wgeasy,
                    desc=D("VPN für unterwegs: Handy und Laptop sind wie zu Hause im Heimnetz.", "VPN on the go: phone and laptop are on the home network as if at home."),
                    notes=D("Braucht eine Portfreigabe UDP 51820 im Router zu diesem Server und (bei wechselnder IP) DynDNS. Hinter CGNAT/DS-Lite ohne öffentliche IPv4 geht es nur per IPv6. "
                            "Im VPN den Pi-hole dieses Servers als DNS eintragen, damit die Portal-Namen auch unterwegs gefunden werden.",
                            "Needs a port forward UDP 51820 in the router to this server and (with a changing IP) dynamic DNS. Behind CGNAT/DS-Lite without public IPv4 only over IPv6. "
                            "In the VPN set this server's Pi-hole as DNS so the portal names resolve on the go.")),
    "timemachine": dict(name="Time Machine", cat="net", usecases=["backup"], arch=BOTH, ram=60, integ="infra", expose="lan", lan_only=True, host=None,
                        port=None, suggest=[], svc=svc_timemachine,
                        desc=D("Netzlaufwerk für Mac-Backups mit Time Machine.", "Network drive for Mac backups with Time Machine."),
                        notes=D("Nur im Heimnetz (SMB gehört nie ins Internet und geht auch nicht durch einen Cloudflare-Tunnel). Unterwegs: über das VPN. Belegt die SMB-Ports 445/137-139 des Servers.",
                                "Home network only (SMB never belongs on the internet and does not pass a Cloudflare tunnel). Away: over the VPN. Uses the server's SMB ports 445/137-139.")),
    # ---- media server
    "jellyfin": dict(name="Jellyfin", cat="media", usecases=["media"], arch=BOTH, ram=600, integ="tile", expose="lan", host="tv",
                     port=8096, upstream="jellyfin:8096", suggest=["family", "media"], svc=svc_jellyfin,
                     desc=D("Mediaserver (frei, ohne Konto beim Hersteller).", "Media server (free, no vendor account)."),
                     notes=D("Eigene Konten. Streaming über einen Cloudflare-Tunnel ist laut Cloudflare-Bedingungen nicht erlaubt: dafür eigener Reverse-Proxy oder VPN.",
                             "Own accounts. Streaming through a Cloudflare tunnel is not allowed by Cloudflare's terms: use your own reverse proxy or the VPN.")),
    "k7": dict(name="K7", cat="media", usecases=["media", "music"], arch=BOTH, ram=700, integ="oidc", expose="lan", host="k7",
               port=7080, upstream="k7:7080", suggest=["family", "media"], svc=svc_k7,
               redirects=["/api/authentication/callback/login/oidc", "/api/authentication/callback/logout/oidc"],
               desc=D("Mediaserver für Filme, Serien und Musik mit Portal-SSO, Apps für Handy/TV/PC und OpenSubsonic (Musik-Apps).",
                      "Media server for movies, shows and music with portal SSO, apps for phone/TV/PC and OpenSubsonic (music apps)."),
               notes=D("Junges Projekt (seit Juli 2026, ein Entwickler), schnelle Releases, AGPL-3.0. Eigene Datenbank (PostgreSQL). Liest die Medienordner nur lesend. "
                       "Beim ersten Start gibt K7 ein Einrichtungs-Token aus (steht im Abschlussbericht); wer es auf /setup eingibt und 'Create admin account with Portal' wählt, wird Administrator.",
                       "Young project (since July 2026, one developer), fast releases, AGPL-3.0. Own database (PostgreSQL). Reads the media folders read-only. "
                       "On first start K7 prints a setup token (it is in the final report); whoever enters it on /setup and chooses 'Create admin account with Portal' becomes administrator.")),
    "plex": dict(name="Plex", cat="media", usecases=["media"], arch=BOTH, ram=600, integ="tile", expose="lan", host="plex",
                 port=32400, upstream="host.docker.internal:32400", suggest=["family", "media"], svc=svc_plex,
                 desc=D("Mediaserver mit sehr guten Apps (Plex-Konto nötig).", "Media server with very good apps (Plex account needed)."),
                 notes=D("Plex bringt eigenen Fernzugriff mit (Port 32400); Hardware-Transcoding braucht Plex Pass und meist eine Intel-GPU (x86).",
                         "Plex has its own remote access (port 32400); hardware transcoding needs Plex Pass and usually an Intel GPU (x86).")),
    "seerr": dict(name="Seerr", cat="media", usecases=["media", "arr"], arch=BOTH, ram=250, integ="gate", expose="public", host="requests",
                  port=5055, upstream="seerr:5055", suggest=["family", "media"],
                  svc=svc_simple("seerr", IMG["seerr"], vols=["{appdata}/seerr:/app/config"]),
                  owner={"seerr": (1000, 1000)},     # the image runs as user node (1000), not root
                  desc=D("Wunschliste für Filme und Serien; gibt Wünsche an Sonarr/Radarr weiter.", "Wish list for movies and shows; hands requests to Sonarr/Radarr."),
                  notes=D("Die einzige *arr-nahe App, die öffentlich sein darf: Nutzer wünschen sich von unterwegs etwas, ohne an die Verwaltung zu kommen.",
                          "The only *arr-related app that may be public: users can request from anywhere without reaching the management apps.")),
    # ---- *arr (TRaSH Guides)
    "prowlarr": dict(name="Prowlarr", cat="arr", usecases=["arr"], arch=BOTH, ram=200, integ="gate", expose="lan", lan_only=True, host="prowlarr",
                     port=9696, upstream="prowlarr:9696", suggest=[], svc=arr("prowlarr", IMG["prowlarr"], 9696),
                     desc=D("Verwaltet Indexer zentral und verteilt sie an Sonarr/Radarr/Lidarr.", "Manages indexers once and hands them to Sonarr/Radarr/Lidarr."),
                     notes=D("Indexer trägst du selbst ein; der Installer fügt keine hinzu.", "You add indexers yourself; the installer adds none.")),
    "sonarr": dict(name="Sonarr", cat="arr", usecases=["arr"], arch=BOTH, ram=250, integ="gate", expose="lan", lan_only=True, host="sonarr",
                   port=8989, upstream="sonarr:8989", suggest=[], svc=arr("sonarr", IMG["sonarr"], 8989), needs=["prowlarr"],
                   desc=D("Serien.", "TV shows."), notes=D("", "")),
    "radarr": dict(name="Radarr", cat="arr", usecases=["arr"], arch=BOTH, ram=250, integ="gate", expose="lan", lan_only=True, host="radarr",
                   port=7878, upstream="radarr:7878", suggest=[], svc=arr("radarr", IMG["radarr"], 7878), needs=["prowlarr"],
                   desc=D("Filme.", "Movies."), notes=D("", "")),
    "lidarr": dict(name="Lidarr", cat="arr", usecases=["music"], arch=BOTH, ram=250, integ="gate", expose="lan", lan_only=True, host="lidarr",
                   port=8686, upstream="lidarr:8686", suggest=[], svc=arr("lidarr", IMG["lidarr"], 8686), needs=["prowlarr"],
                   desc=D("Musik.", "Music."), notes=D("", "")),
    "bazarr": dict(name="Bazarr", cat="arr", usecases=["arr"], arch=BOTH, ram=200, integ="gate", expose="lan", lan_only=True, host="subtitles",
                   port=6767, upstream="bazarr:6767", suggest=[], svc=svc_bazarr, needs=["sonarr", "radarr"],
                   desc=D("Untertitel automatisch.", "Subtitles automatically."), notes=D("", "")),
    "recyclarr": dict(name="Recyclarr", cat="arr", usecases=["arr"], arch=BOTH, ram=50, integ="infra", expose="lan", lan_only=True, host=None,
                      port=None, suggest=[], svc=svc_recyclarr, needs=["sonarr", "radarr"],
                      desc=D("Übernimmt täglich die TRaSH-Qualitätsprofile und Custom Formats in Sonarr/Radarr.",
                             "Syncs the TRaSH quality profiles and custom formats into Sonarr/Radarr every day."), notes=D("", "")),
    "flaresolverr": dict(name="FlareSolverr", cat="arr", usecases=[], arch=BOTH, ram=300, integ="infra", expose="lan", lan_only=True, host=None,
                         port=None, suggest=[], svc=svc_simple("flaresolverr", IMG["flaresolverr"], env={"LOG_LEVEL": "info"}),
                         needs=["prowlarr"],
                         desc=D("Hilft Prowlarr bei Indexern hinter Cloudflare-Schutz.", "Helps Prowlarr with indexers behind Cloudflare protection."), notes=D("", "")),
    "qbittorrent": dict(name="qBittorrent", cat="arr", usecases=["arr"], arch=BOTH, ram=300, integ="gate", expose="lan", lan_only=True, host="torrent",
                        port=8080, upstream="gluetun:8080", suggest=[], svc=svc_qbittorrent,
                        desc=D("Download-Client für Sonarr/Radarr, standardmäßig hinter einem VPN-Gate (gluetun).",
                               "Download client for Sonarr/Radarr, behind a VPN gate (gluetun) by default."),
                        notes=D("Siehe Abschnitt VPN-Gate: ohne VPN sieht jeder Tracker und jeder Peer deine Heim-IP.",
                                "See the VPN gate section: without a VPN every tracker and peer sees your home IP.")),
}

ORDER = ["dashboard", "nextcloud", "immich", "vaultwarden", "paperless", "mealie", "stirling", "it-tools", "kuma", "dozzle", "arcane",
         "jellyfin", "plex", "k7", "seerr", "prowlarr", "sonarr", "radarr", "lidarr", "bazarr", "recyclarr", "flaresolverr",
         "qbittorrent", "pihole", "technitium", "wg-easy", "timemachine"]
assert set(ORDER) == set(APPS)

CATS = {"cloud": ("Cloud und Alltag", "Cloud and everyday"), "home": ("Haushalt", "Household"), "tools": ("Werkzeuge", "Tools"),
        "lab": ("Homelab", "Homelab"), "media": ("Medien", "Media"), "arr": ("*arr (TRaSH Guides)", "*arr (TRaSH Guides)"),
        "net": ("Netzwerk", "Network")}

# Recyclarr quality profiles (trash_id of the TRaSH profile; from the official recyclarr config templates, v8)
TRASH = {
    "sonarr": {"web-1080p": ("72dae194fc92bf828f32cde7744e51a1", "WEB-1080p", "series"),
               "web-2160p": ("d1498e7d189fbe6c7110ceaabb7473e6", "WEB-2160p", "series"),
               "german-hd": ("dca7e5e9e99c703bcbdaaa471dd40e98", "[German] HD Bluray + WEB", "series"),
               "german-uhd": ("3b0fa37fddaaefc931b75f2889d4b4f5", "[German] UHD Bluray + WEB", "series"),
               "anime": ("20e0fc959f1f1704bed501f23bdae76f", "[Anime] Remux-1080p", "anime")},
    "radarr": {"hd": ("d1d67249d3890e49bc12e275d989a7e9", "HD Bluray + WEB", "movie"),
               "uhd": ("64fb5f9858489bdac2af690e27c8f42f", "UHD Bluray + WEB", "movie"),
               "german-hd": ("2b90e905c99490edc7c7a5787443748b", "[German] HD Bluray + WEB", "movie"),
               "german-uhd": ("27cc3d153c0a799fd139ef1ff4c4cc42", "[German] UHD Bluray + WEB", "movie"),
               "anime": ("722b624f9af1e492284c4bc842153a38", "[Anime] Remux-1080p", "anime")},
}
