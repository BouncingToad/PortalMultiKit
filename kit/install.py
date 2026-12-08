"""Installs and wires the stack: Docker, folders, render, start in a safe order, Authentik users, SSO in the apps,
the *arr apps (TRaSH layout), the VPN leak check, backups. Every step is safe to run again.
"""
import json
import os
import re
import pwd
import grp
import shutil
import subprocess
import sys
import time
import urllib.request
import urllib.error

from . import groups, ui
from .ui import t
from .catalog import APPS
from .render import render, ARR_PORTS, load_env

STACK = os.environ.get("PORTAL_STACK", "/opt/portal")
LOG = os.path.join(STACK, "install.log")
REPORT = []


def log(msg, level="  "):
    line = f"{time.strftime('%H:%M:%S')} {level}{msg}"
    print(line, flush=True)
    with os.fdopen(os.open(LOG, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a") as f:     # may contain command output: root only
        f.write(line + "\n")


def run(cmd, check=True, capture=True, inp=None, timeout=None):
    r = subprocess.run(cmd, shell=isinstance(cmd, str), text=True, input=inp, timeout=timeout,
                       stdout=subprocess.PIPE if capture else None, stderr=subprocess.STDOUT if capture else None)
    if check and r.returncode != 0:
        raise RuntimeError(f"{cmd if isinstance(cmd, str) else ' '.join(cmd)} -> {r.returncode}\n{(r.stdout or '')[-1500:]}")
    return r.stdout or ""


def dc(*args, check=True, capture=True, timeout=None):
    return run(["docker", "compose", "--project-directory", STACK, "-f", f"{STACK}/compose.yaml"] + list(args),
               check=check, capture=capture, timeout=timeout)


def _slow_factor():
    """First starts take about twice as long on arm64 and on small machines (a Pi 4 needed about 7 min for Authentik alone)."""
    try:
        ram = int(open("/proc/meminfo").readline().split()[1]) // 1024
    except Exception:
        ram = 99999
    return 2 if (os.uname().machine in ("aarch64", "armv7l") or ram < 6000) else 1


SLOW = _slow_factor()


def wait(desc, fn, timeout=300, every=5):
    end = time.time() + timeout * SLOW
    last = None
    while time.time() < end:
        try:
            if fn():
                return True
        except Exception as e:        # keep the cause: "timeout" alone hides a wrong key, a 400 or a renamed field
            last = e
        time.sleep(every)
    raise RuntimeError(f"timeout: {desc}" + (f" (last error: {str(last)[:300]})" if last else ""))


def running_c(name):
    return run(["docker", "inspect", "-f", "{{.State.Running}}", name], check=False).strip() == "true"


def set_fields(sch, vals):
    """Fill an *arr provider schema. A field that is not in the schema (renamed in a newer app version) is an error, not a silent default."""
    names = {f["name"] for f in sch["fields"]}
    missing = [k for k in vals if k not in names]
    if missing:
        raise RuntimeError(f"{sch.get('implementation')}: schema has no field(s) {missing}")
    for f in sch["fields"]:
        if f["name"] in vals:
            f["value"] = vals[f["name"]]


def http(url, data=None, headers=None, method=None, timeout=20, ctx=None):
    body = json.dumps(data).encode() if isinstance(data, (dict, list)) else data
    h = {"Content-Type": "application/json", "Accept": "application/json"} if isinstance(data, (dict, list)) else {}
    h.update(headers or {})
    req = urllib.request.Request(url, data=body, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            txt = r.read().decode()
            return json.loads(txt) if txt.strip().startswith(("{", "[")) else txt
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:500]
        # never the query string: it may carry a password or client secret
        raise urllib.error.HTTPError(e.url, e.code, f"{e.reason}: {url.split('?')[0].split('/api/')[-1]} -> {detail}", e.headers, None) from None


def cip(name):
    """IP of a container on the portal network (the host reaches containers by IP; no ports are published)."""
    out = run(["docker", "inspect", "-f", '{{range $k, $v := .NetworkSettings.Networks}}{{$k}}={{$v.IPAddress}} {{end}}', name]).split()
    ips = dict(x.split("=", 1) for x in out if "=" in x)
    return ips.get("portal_portal") or ips.get("portal_media") or next((v for v in ips.values() if v), "")


# ---------------------------------------------------------------------------- 1. host preparation
def ensure_host(A):
    log(t("Host vorbereiten (Docker, Werkzeuge)", "Preparing the host (Docker, tools)"), "== ")
    if not shutil.which("docker") or run("docker compose version", check=False).find("version") < 0:
        # packages are installed only by kit/deps.sh, with the person's consent (portal-setup runs it before the wizard)
        raise RuntimeError(t("Docker oder docker compose v2 fehlt: ./portal-setup --check zeigt, was fehlt und wie man es installiert.",
                             "Docker or docker compose v2 is missing: ./portal-setup --check shows what is missing and how to install it."))
    info = run("docker info 2>&1")
    if "No memory limit support" in info:
        log(t("Der Kernel hat keine Speicher-Begrenzung für Container (Raspberry Pi: 'cgroup_enable=memory cgroup_memory=1' in /boot/firmware/cmdline.txt, "
              "dann neu starten). Ohne sie gelten die Speichergrenzen der großen Apps nicht.",
              "The kernel has no memory limits for containers (Raspberry Pi: add 'cgroup_enable=memory cgroup_memory=1' to /boot/firmware/cmdline.txt and "
              "reboot). Without it the memory ceilings of the big apps do not apply."), "!! ")
    # the account that owns media and downloads (PUID/PGID for the linuxserver images, TRaSH guide)
    try:
        u = pwd.getpwnam("portal")
    except KeyError:
        run("useradd --system --uid 1500 --user-group --no-create-home --shell /usr/sbin/nologin portal")
        u = pwd.getpwnam("portal")
    ids = (u.pw_uid, u.pw_gid)
    P = A["paths"]
    for d in [P["appdata"], P["files"], P["backup"]] + [f"{P['data']}/{a}/{b}" for a in ("torrents", "media") for b in ("tv", "movies", "music")]:
        os.makedirs(d, exist_ok=True)
    run(["chown", f"{ids[0]}:{ids[1]}", P["data"]])          # the media user must be able to enter /data itself
    # only what is wrong: a recursive chown/chmod of a multi-TB library takes hours on a Pi and rewrites what other services set
    for a in ("torrents", "media"):
        run(["find", f"{P['data']}/{a}", "!", "-uid", str(ids[0]), "-exec", "chown", f"{ids[0]}:{ids[1]}", "{}", "+"])
    run(["find", P["data"], "(", "-perm", "/o+rwx", "-o", "!", "-perm", "-g+rw", ")", "-exec", "chmod", "u+rwX,g+rwX,o-rwx", "{}", "+"])
    os.makedirs(f"{P['files']}/nextcloud", exist_ok=True)
    os.chown(f"{P['files']}/nextcloud", 33, 33)              # www-data inside the Nextcloud image
    for d in ("paperless/media", "paperless/consume", "timemachine"):
        os.makedirs(f"{P['files']}/{d}", exist_ok=True)
        if not d.startswith("timemachine"):       # Time Machine bundles keep their own owner
            run(["find", f"{P['files']}/{d.split('/')[0]}", "!", "-uid", str(ids[0]), "-exec", "chown", f"{ids[0]}:{ids[1]}", "{}", "+"])
        else:
            os.chown(f"{P['files']}/{d}", ids[0], ids[1])
    os.chmod(P["appdata"], 0o750)
    return ids


# ---------------------------------------------------------------------------- 2. bring-up
MIRROR = "mirror.gcr.io"


def ensure_images(profiles=()):
    """After `docker compose pull`: every image of the stack must exist locally. Docker Hub limits anonymous pulls (HTTP 429, 100 per 6 hours per public IP;
    found on a Raspberry Pi test when three test machines shared one address). Official images (docker.io/library/...) are then fetched from Google's public
    Docker Hub mirror and tagged with the name the stack uses. Anything else that is still missing is reported with the way out."""
    imgs = sorted(set(dc(*profiles, "config", "--images").split()))
    if not imgs:
        raise RuntimeError("docker compose config --images returned nothing (broken compose.yaml?)")
    missing = [i for i in imgs if subprocess.run(["docker", "image", "inspect", i], capture_output=True).returncode != 0]
    still = []
    for i in missing:
        got = False
        if i.startswith("docker.io/"):          # mirror.gcr.io mirrors popular Docker Hub repositories, not only the official ones
            m = f"{MIRROR}/{i[len('docker.io/'):]}"
            if subprocess.run(["docker", "pull", "-q", m], capture_output=True).returncode == 0:
                got = subprocess.run(["docker", "tag", m, i], capture_output=True).returncode == 0
            if got:
                log(t(f"{i} über den Docker-Hub-Spiegel geladen (Anonym-Limit erreicht?)", f"{i} fetched from the Docker Hub mirror (anonymous limit reached?)"), "!! ")
        if not got:
            r = subprocess.run(["docker", "pull", "-q", i], capture_output=True, text=True)
            got = r.returncode == 0
            if not got:
                still.append((i, "429" in r.stderr or "toomanyrequests" in r.stderr.lower()))
    if still:
        names = ", ".join(i for i, _ in still)
        if any(l for _, l in still):
            raise RuntimeError(t(f"Docker Hub erlaubt anonym nur 100 Downloads pro 6 Stunden und IP-Adresse (HTTP 429): {names}. Mit 'docker login' (kostenloses Konto) "
                                 "hebst du das Limit an, oder in einigen Stunden erneut starten (jeder Schritt ist wiederholbar).",
                                 f"Docker Hub allows only 100 anonymous pulls per 6 hours per IP address (HTTP 429): {names}. 'docker login' (free account) raises the limit, "
                                 "or run again in a few hours (every step can be repeated)."))
        raise RuntimeError(t(f"Images fehlen und lassen sich nicht laden: {names}", f"Images missing and cannot be pulled: {names}"))


def staged_up():
    """Start in stages, each waited for (healthchecks): databases, then the apps that migrate or install on first start one after the other,
    then the rest, the ML model download last. All at once drove a Pi 4 to load 20 and deep into swap."""
    svcs = dc("config", "--services").split()
    first = [s for s in svcs if s.endswith("-db") or s.endswith("-redis")]
    order = [first, ["nextcloud"], ["immich-server"], ["paperless"], [s for s in svcs if s not in first + ["nextcloud", "immich-server", "paperless", "immich-ml"]], ["immich-ml"]]
    for st in order:
        st = [s for s in st if s in svcs]
        if not st:
            continue
        dc("up", "-d", "--no-deps", *st, timeout=1800)

        def settled(st=st):
            out = run(["docker", "inspect", "-f", "{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}"] + st, check=False)
            return "starting" not in out and "restarting" not in out
        try:
            wait("start " + ",".join(st), settled, 900, 10)
        except RuntimeError as e:
            log(str(e)[:200], "!! ")
    dc("up", "-d", "--remove-orphans", timeout=1800)


def vpn_watchdog(A):
    """qBittorrent shares gluetun's network: after a gluetun restart it sits in a dead namespace (healthcheck: no tun0). Docker does not restart
    unhealthy containers by itself; this cron job does (every 2 minutes, logged)."""
    path, cron = "/usr/local/sbin/portal-vpn-watchdog", "/etc/cron.d/portal-vpn-watchdog"
    q = A.get("opts", {}).get("qbittorrent", {})
    if "qbittorrent" not in A["apps"] or q.get("vpn", "gluetun") != "gluetun":
        for f in (path, cron):
            os.path.exists(f) and os.remove(f)
        return
    with open(path, "w") as f:
        f.write("#!/bin/sh\n# Generated by portal-setup\n"
                "[ \"$(docker inspect -f '{{.State.Health.Status}}' qbittorrent 2>/dev/null)\" = unhealthy ] || exit 0\n"
                "[ \"$(docker inspect -f '{{.State.Health.Status}}' gluetun 2>/dev/null)\" = healthy ] || exit 0\n"
                "docker restart qbittorrent >/dev/null && echo \"$(date '+%F %T') qbittorrent restarted (stale VPN namespace)\"\n")
    os.chmod(path, 0o700)
    with open(cron, "w") as f:
        f.write(f"*/2 * * * * root {path} >> /var/log/portal-vpn-watchdog.log 2>&1\n")


def _mem_avail_mb():
    try:
        for line in open("/proc/meminfo"):
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except Exception:
        pass
    return None


def pull_with_progress(timeout=3600, every=60):
    """`docker compose pull --quiet` with a heartbeat: every minute, how many of the stack's images are present and how much RAM is free.
    A silent 60-minute pull once hid the real cause (the host ran out of memory and stalled). Same timeout and error as before."""
    imgs = sorted(set(dc("config", "--images", check=False).split()))
    def present():
        return sum(subprocess.run(["docker", "image", "inspect", i], capture_output=True).returncode == 0 for i in imgs)
    cmd = ["docker", "compose", "--project-directory", STACK, "-f", f"{STACK}/compose.yaml", "pull", "--quiet", "--ignore-pull-failures"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    start = time.time()
    while True:
        try:
            out, _ = p.communicate(timeout=every)
            break
        except subprocess.TimeoutExpired:
            mins = int((time.time() - start) // 60)
            mem = _mem_avail_mb()
            memtxt = "" if mem is None else t(f", freier Speicher {mem} MB", f", free memory {mem} MB")
            log(t(f"... {mins} min: {present()} von {len(imgs)} Images da{memtxt}", f"... {mins} min: {present()} of {len(imgs)} images present{memtxt}"))
            if mem is not None and mem < 300:
                log(t("Sehr wenig freier Speicher: der Download kann den Rechner ausbremsen. Andere Programme beenden oder mehr RAM geben.",
                      "Very little free memory: the download can stall the machine. Stop other programs or give it more RAM."), "!! ")
            if time.time() - start > timeout:
                p.kill()
                p.communicate()
                raise RuntimeError(t(f"Images laden: nach {timeout // 60} min abgebrochen ({present()} von {len(imgs)} Images da).",
                                     f"Pulling images: aborted after {timeout // 60} min ({present()} of {len(imgs)} images present)."))
    if p.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} -> {p.returncode}\n{(out or '')[-1500:]}")


def bring_up(A, ctx):
    log(t("Images laden (beim ersten Mal einige GB)", "Pulling images (a few GB the first time)"), "== ")
    pull_with_progress()
    ensure_images()
    log(t("Authentik und Caddy starten", "Starting Authentik and Caddy"), "== ")
    dc("up", "-d", "authentik-db", "authentik-server", "authentik-worker", "caddy")
    wait("authentik", lambda: "200" in run(["docker", "exec", "authentik-server", "python3", "-c",
                                              "import urllib.request;print(urllib.request.urlopen('http://localhost:9000/-/health/ready/').status)"],
                                             check=False), 600, 10)
    if ctx.internal_ca:
        ca_dir = os.path.join(STACK, "ca")
        os.makedirs(ca_dir, exist_ok=True)
        root = f"{A['paths']['appdata']}/caddy/data/caddy/pki/authorities/local/root.crt"
        wait("caddy root CA", lambda: os.path.exists(root), 120, 3)
        shutil.copy(root, f"{ca_dir}/root.crt")
        sysb = "/etc/ssl/certs/ca-certificates.crt"
        with open(f"{ca_dir}/bundle.crt", "w") as f:
            f.write((open(sysb).read() if os.path.exists(sysb) else "") + "\n" + open(root).read())
        os.chmod(ca_dir, 0o755)
        for n in ("root.crt", "bundle.crt"):
            os.chmod(f"{ca_dir}/{n}", 0o644)
        REPORT.append(("ca", f"{ca_dir}/root.crt"))


# ---------------------------------------------------------------------------- 3. Authentik
AK_BOOT = r'''
import json, os, secrets
from authentik.core.models import User, Group, Application
from authentik.blueprints.models import BlueprintInstance
from authentik.policies.models import PolicyBinding
from authentik.policies.reputation.models import ReputationPolicy
from authentik.flows.models import Flow
res = {b.path: b.status for b in BlueprintInstance.objects.filter(path__startswith="custom/")}
# login lock after failed attempts (bound here: a blueprint cannot express this binding)
pol = ReputationPolicy.objects.filter(name="portal-reputation-ip").first()
flow = Flow.objects.filter(slug="default-authentication-flow").first()
if pol and flow and not PolicyBinding.objects.filter(target=flow, policy=pol).exists():
    PolicyBinding.objects.create(target=flow, policy=pol, order=0, negate=True)
res["reputation_binding"] = bool(pol and flow and PolicyBinding.objects.filter(target=flow, policy=pol).exists())
# Groups and access (kit/groups.py). Kit-managed groups: attribute portal_kit (set by the blueprint) or one of the names older kits created.
# Only the people listed in the answers are touched; anyone else (added in the Authentik admin UI) keeps every membership.
spec = json.loads(os.environ["KIT"])
LEGACY = ("portal-admins", "portal-family", "portal-media")
def kit_group(g):
    return g.name in LEGACY or (g.attributes or {}).get("portal_kit") is True
want_groups = set(spec["groups"]) | {"portal-admins"}
USERS = json.loads(os.environ["USERS"])
listed = {x["username"] for x in USERS}
adopt = spec["adopt"]              # first run after an old role-based kit: add only, delete nothing, report what is there
res["bindings_removed"], res["groups_removed"], res["groups_kept"] = [], [], []
res["missing_groups"] = sorted(n for n in want_groups if not Group.objects.filter(name=n).exists())
if res["missing_groups"]:          # blueprint not applied: change nothing (the caller stops with an error)
    USERS = []
else:
    for slug, names in spec["bind"].items():        # a blueprint never deletes: drop bindings of kit groups that no longer have the app
        app = Application.objects.filter(slug=slug).first()
        for b in (PolicyBinding.objects.filter(target=app, group__isnull=False).select_related("group") if app else []):
            if kit_group(b.group) and b.group.name not in names:
                res["bindings_removed"].append(f"{slug}:{b.group.name}" + (" (adopt: kept)" if adopt else ""))
                if not adopt:
                    b.delete()
    for g in Group.objects.all():                    # groups removed from the answers (only ones the kit created, with the marker)
        if (g.attributes or {}).get("portal_kit") is True and g.name not in want_groups:
            others = sorted(set(g.users.values_list("username", flat=True)) - listed)
            if adopt or others:      # someone the kit does not manage is still in it: keep the group (without app access) for an admin to decide
                res["groups_kept"].append(g.name + (f" (members not in the answers: {', '.join(others)})" if others else ""))
            else:
                res["groups_removed"].append(g.name)
                g.delete()
kit = [g for g in Group.objects.all() if kit_group(g)]
su = Group.objects.filter(name="authentik Admins").first()
res["members"] = {}
for x in USERS:
    u = User.objects.filter(username=x["username"]).first()
    if u is None:
        u = User.objects.create(username=x["username"], name=x["name"], email=x["email"], type="internal", is_active=True, path="users")
        u.set_unusable_password()
    u.name, u.email = x["name"], x["email"]          # is_active stays as an admin set it (offboarding must survive portal-ctl apply)
    u.attributes = {**(u.attributes or {}), "nextcloud_uid": x["username"], "created_by": "portal-setup"}
    u.save()
    want = set(x["groups"])
    was_admin = u.ak_groups.filter(name="portal-admins").exists()
    sync = not adopt or x["username"] in spec.get("sync_users", [])     # edited in the wizard during the migration: the answers win
    for g in kit:
        if g.name in want:
            g.users.add(u)
        elif sync:
            g.users.remove(u)
    if su:
        if "portal-admins" in want:
            su.users.add(u)
        elif was_admin and sync:                     # taken out of the portal admins by the answers: also no Authentik superuser any more
            su.users.remove(u)
    res["members"][u.username] = sorted(g.name for g in u.ak_groups.all() if kit_group(g))
a = User.objects.filter(username="akadmin").first()
if a is not None and a.is_active:
    a.set_password(secrets.token_urlsafe(48)); a.is_active = False; a.save()
try:
    from authentik.core.apps import Setup
    Setup.set(True)
    res["setup_done"] = bool(Setup.get())
except Exception as e:
    res["setup_done"] = "error: " + str(e)[:120]
print("RESULT " + json.dumps(res))
'''

AK_FIXSTATUS = r'''
# On slow hardware the worker applies a blueprint on its own (file changed) while the installer applies it too; the later run can leave the instance
# marked "error" although the content is applied (found on a Raspberry Pi 4). Ask the worker to apply again and wait for the verdict.
import json, time
from authentik.blueprints.models import BlueprintInstance
from authentik.blueprints.v1 import tasks
bad = list(BlueprintInstance.objects.filter(path__startswith="custom/").exclude(status="successful"))
for b in bad:
    tasks.apply_blueprint.send(str(b.pk))
end = time.time() + 120
while time.time() < end:
    time.sleep(3)
    left = [b.path for b in BlueprintInstance.objects.filter(path__startswith="custom/").exclude(status="successful")]
    if not left:
        break
print("RESULT " + json.dumps({"retried": len(bad), "still_bad": left if bad else []}))
'''

AK_LINK = r'''
import json, os
from importlib import import_module
from django.conf import settings
from datetime import timedelta
from urllib.parse import urlencode
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory
from django.utils.timezone import now
from authentik.brands.models import Brand
from authentik.core.models import User
from authentik.flows.models import FlowToken
from authentik.flows.planner import PLAN_CONTEXT_PENDING_USER, FlowPlanner
from authentik.flows.views.executor import QS_KEY_TOKEN
HOST = os.environ["HOST"]
u = User.objects.filter(username=os.environ["USERNAME"], is_active=True).first()
brand = Brand.objects.filter(domain=HOST).first()
flow = brand.flow_recovery if brand else None
if u is None or flow is None:
    print("RESULT " + json.dumps({"ok": False, "error": "no user" if u is None else "no recovery flow on the brand"}))
else:
    req = RequestFactory().get("/", HTTP_HOST=HOST, secure=True)
    req.user = AnonymousUser(); req.brand = brand
    req.session = import_module(settings.SESSION_ENGINE).SessionStore()
    planner = FlowPlanner(flow); planner.allow_empty_flows = True
    plan = planner.plan(req, {PLAN_CONTEXT_PENDING_USER: u})
    token, _ = FlowToken.objects.update_or_create(identifier=f"{u.uid}-password-reset",
        defaults={"user": u, "flow": flow, "_plan": FlowToken.pickle(plan), "revoke_on_execution": True,
                  "expires": now() + timedelta(minutes=int(os.environ.get("MINUTES", "1440")))})
    print("RESULT " + json.dumps({"ok": True, "link": f"https://{HOST}/if/flow/{flow.slug}/?" + urlencode({QS_KEY_TOKEN: token.key}),
                                  "expires": token.expires.isoformat()}))
'''


AK_RECOVER = r'''
import json, os
from authentik.core.models import User
from authentik.stages.authenticator.models import Device
from authentik.policies.reputation.models import Reputation
u = User.objects.filter(username=os.environ["USERNAME"]).first()
if u is None:
    print("RESULT " + json.dumps({"ok": False, "error": "no such user"}))
elif u.username == "akadmin":
    print("RESULT " + json.dumps({"ok": False, "error": "akadmin is disabled on purpose; recover a named admin instead"}))
elif not u.is_active and os.environ.get("REACTIVATE") != "1":
    print("RESULT " + json.dumps({"ok": False, "error": "account is deactivated (offboarded?); add --reactivate if that is really wanted"}))
else:
    def subs(c):
        for k in c.__subclasses__():
            yield k
            yield from subs(k)
    removed = {}
    for m in set(subs(Device)):
        if m._meta.abstract:
            continue
        try:
            n, _ = m.objects.filter(user=u).delete()
            if n:
                removed[m._meta.label] = n
        except Exception as e:
            removed[m._meta.label] = "error: " + str(e)[:80]
    # the lock entries of this person only (rows with their username). The IP lock sums all rows of an IP, so other names tried from the same
    # IP (an attacker on the same network) still count until they expire (AUTHENTIK_REPUTATION__EXPIRY, 1 h).
    rep, _ = Reputation.objects.filter(identifier=u.username).delete()
    if not u.is_active:
        u.is_active = True
        u.save()
    errs = [k for k, v in removed.items() if isinstance(v, str)]
    print("RESULT " + json.dumps({"ok": not errs, "error": ("device removal failed: " + ", ".join(errs)) if errs else "", "removed": removed,
                                  "reputation_cleared": rep, "active": u.is_active}))
'''

def ak_shell(code, env=None):
    args = ["docker", "exec", "-i"]
    for k, v in (env or {}).items():
        args += ["-e", f"{k}={v}"]
    out = run(args + ["authentik-server", "ak", "shell"], inp=code, timeout=600)
    for l in out.splitlines():
        if l.startswith("RESULT "):
            return json.loads(l[7:])
    raise RuntimeError("ak shell gave no result: " + out[-800:])


def authentik(A, ctx):
    log(t("Authentik einrichten: Blueprints, Gruppen, Benutzer, Login-Sperre", "Setting up Authentik: blueprints, groups, users, login lock"), "== ")
    files = sorted(f for f in os.listdir(os.path.join(STACK, "blueprints")) if f.endswith(".yaml"))
    for attempt in range(4):       # first start: the worker may still be importing the default flows that !Find refers to
        failed = []
        for f in files:
            out = run(["docker", "exec", "authentik-worker", "ak", "apply_blueprint", f"/blueprints/custom/{f}"], check=False, timeout=300)
            if "error" in out.lower() or "Traceback" in out:
                failed.append((f, out.strip()[-300:]))
        if not failed:
            break
        time.sleep(30)
    for f, out in failed:
        log(f"blueprint {f}: {out}", "!! ")
    if failed:
        raise RuntimeError("blueprints failed")
    log(t(f"{len(files)} Blueprints angewendet", f"{len(files)} blueprints applied"))
    fx = ak_shell(AK_FIXSTATUS)
    if fx["retried"]:
        log(t(f"{fx['retried']} Blueprint-Status neu angewendet; noch fehlerhaft: {fx['still_bad'] or 'keine'}", f"{fx['retried']} blueprint status re-applied; still failing: {fx['still_bad'] or 'none'}"),
            "!! " if fx["still_bad"] else "  ")
    adopt = bool(A.get("groups_adopt"))
    spec = {"groups": [groups.ak_name(g["id"]) for g in A["groups"]], "bind": groups.bindings(A), "adopt": adopt,
            "sync_users": A.get("groups_adopt_skip", [])}
    users = [{"username": u["username"], "name": u["name"], "email": u["email"], "groups": groups.user_groups(u)} for u in A["users"]]
    res = ak_shell(AK_BOOT, {"USERS": json.dumps(users), "KIT": json.dumps(spec)})
    log(t("Benutzer angelegt, akadmin deaktiviert, Login-Sperre: ", "users created, akadmin disabled, login lock: ") + str(res.get("reputation_binding")))
    if res.get("missing_groups"):
        raise RuntimeError("groups missing in Authentik (blueprint 10-groups.yaml not applied?): " + ", ".join(res["missing_groups"]))
    for k, what in (("bindings_removed", t("Zugriff entfernt (Gruppe hat die App nicht mehr)", "access removed (group no longer has the app)")),
                    ("groups_removed", t("Gruppen entfernt", "groups removed")),
                    ("groups_kept", t("Gruppe nicht mehr in den Antworten, aber behalten", "group no longer in the answers, but kept"))):
        if res.get(k):
            log(f"{what}: {', '.join(res[k])}", "!! " if k == "groups_kept" else "  ")
    if adopt:       # old role-based answers: keep every membership people already have, and write it into the answers
        changed = groups.adopt(A, res.get("members", {}))
        wizard_save(A)
        log(t("Gruppen aus der bisherigen Rollen-Einteilung übernommen", "groups taken over from the previous role setup")
            + (": " + ", ".join(changed) if changed else ""))
    if res.get("setup_done") is not True:
        log(t(f"Authentik: Ersteinrichtungs-Flag nicht gesetzt ({res.get('setup_done')})", f"Authentik: initial-setup flag not set ({res.get('setup_done')})"), "!! ")


def link(A, username, minutes=1440):
    r = ak_shell(AK_LINK, {"HOST": f"{A['portal_host']}.{A['domain']}", "USERNAME": username, "MINUTES": str(minutes)})
    return r.get("link") if r.get("ok") else None


def recover(A, username, minutes=60, reactivate=False):
    """Break-glass for a person locked out (lost phone/key, IP lock): removes ALL their second-factor devices, clears the login lock, makes sure the
    account is active and prints a one-time link (password + new second factor). Needs root on the server, which is the point: it works without any login."""
    r = ak_shell(AK_RECOVER, {"USERNAME": username, "REACTIVATE": "1" if reactivate else "0"})
    with os.fdopen(os.open(os.path.join(STACK, "recover.log"), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a") as f:     # audit trail
        f.write(f"{time.strftime('%F %T')} recover {username} by uid {os.getuid()} sudo_user={os.environ.get('SUDO_USER', '-')} "
                f"ok={r.get('ok')} removed={r.get('removed')} error={r.get('error', '')}\n")
    if not r.get("ok"):
        raise RuntimeError(r.get("error", "failed"))
    log(t(f"Entfernte Geräte: {r['removed'] or 'keine'}; Login-Sperre gelöscht: {r['reputation_cleared']}; Konto aktiv: {r['active']}",
          f"Removed devices: {r['removed'] or 'none'}; login lock cleared: {r['reputation_cleared']}; account active: {r['active']}"))
    return link(A, username, minutes)


# ---------------------------------------------------------------------------- 4. the apps
def country_of(tz):
    """Two-letter country code for an IANA time zone (from the host's zone.tab), '' if unknown (UTC, missing file)."""
    try:
        with open("/usr/share/zoneinfo/zone.tab") as f:
            for line in f:
                p = line.rstrip("\n").split("\t")
                if not line.startswith("#") and len(p) > 2 and p[2] == tz:
                    return p[0]
    except OSError:
        pass
    return ""


def nextcloud(A, ctx, env):
    log("Nextcloud: SSO, Hintergrundjobs, Apps", "== ")
    occ = lambda *a: run(["docker", "exec", "-u", "www-data", "nextcloud", "php", "occ"] + list(a), check=False)
    wait("nextcloud installed", lambda: "installed: true" in occ("status"), 900, 10)
    occ("background:cron")
    region = country_of(A["tz"])
    if region:                                    # ISO country of the server's time zone; left unset if unknown
        occ("config:system:set", "default_phone_region", "--value=" + region)
    occ("config:system:set", "maintenance_window_start", "--type=integer", "--value=1")
    occ("db:add-missing-indices")
    for app in ("user_oidc", "twofactor_totp", "calendar", "contacts"):
        if "already installed" not in occ("app:install", app):
            occ("app:enable", app)
    if ctx.internal_ca:
        occ("security:certificates:import", "/portal-ca/root.crt")
    # the portal name resolves to Caddy on the internal network (private address): allow it
    occ("config:system:set", "allow_local_remote_servers", "--type=boolean", "--value=true")
    # the first start takes these from the environment only; after a domain change they must be corrected here
    fq = ctx.fqdn("nextcloud")
    occ("config:system:set", "trusted_domains", "1", f"--value={fq}")
    occ("config:system:set", "overwritehost", f"--value={fq}")
    occ("config:system:set", "overwrite.cli.url", f"--value=https://{fq}")
    occ("config:system:set", "overwriteprotocol", "--value=https")
    portal = f"https://{ctx.fqdn('portal')}"
    out = occ("user_oidc:provider", "portal", "--clientid=nextcloud", f"--clientsecret={env['OIDC_SECRET_NEXTCLOUD']}",
              f"--discoveryuri={portal}/application/o/nextcloud/.well-known/openid-configuration",
              "--unique-uid=0", "--mapping-uid=nextcloud_uid", "--mapping-display-name=name", "--mapping-email=email",
              "--scope=openid email profile", "--send-id-token-hint=1")
    occ("config:app:set", "user_oidc", "allow_multiple_user_backends", "--value=0")
    log("user_oidc provider: " + ("ok" if "error" not in out.lower() else out.strip()[-200:]))


def immich(A, ctx, env):
    log("Immich: Admin, SSO, Benutzer", "== ")
    api = f"http://{cip('immich-server')}:2283/api"
    wait("immich", lambda: http(f"{api}/server/ping").get("res") == "pong", 600, 5)
    admin = groups.first_admin(A)
    try:
        http(f"{api}/auth/admin-sign-up", {"email": admin["email"], "password": env["IMMICH_ADMIN_PASS"], "name": admin["name"]})
    except urllib.error.HTTPError as e:
        if e.code != 400:      # 400 = admin exists already (re-run)
            raise
    tok = http(f"{api}/auth/login", {"email": admin["email"], "password": env["IMMICH_ADMIN_PASS"]})["accessToken"]
    H = {"Authorization": f"Bearer {tok}"}
    cfg = http(f"{api}/system-config", headers=H)
    cfg["oauth"].update({"enabled": True, "issuerUrl": f"https://{ctx.fqdn('portal')}/application/o/immich/", "clientId": "immich",
                         "clientSecret": env["OIDC_SECRET_IMMICH"], "scope": "openid email profile",
                         "buttonText": "Login mit dem Portal" if A["lang"] == "de" else "Login with the portal",
                         "autoRegister": False, "autoLaunch": True, "mobileOverrideEnabled": False})
    cfg["server"]["externalDomain"] = f"https://{ctx.fqdn('immich')}"
    # The kit names the ML container "immich-ml"; Immich's default address is "immich-machine-learning" and then every smart search/face job fails
    # with ENOTFOUND (found on the Raspberry Pi test: ML had never been exercised before). Point Immich at it, or switch ML off when not installed.
    ml = bool(ctx.opt("immich", "ml", True))
    cfg.setdefault("machineLearning", {}).update({"enabled": ml, "urls": ["http://immich-ml:3003"]})
    http(f"{api}/system-config", cfg, H, "PUT")
    have = {u["email"] for u in http(f"{api}/admin/users", headers=H)}
    import secrets as _s
    for u in A["users"]:
        if groups.has_access(A, u, "immich") and u["email"] not in have:       # everyone who may open Immich, whatever the group
            # Immich links an SSO login to the account with the same e-mail. The password is random and never used.
            http(f"{api}/admin/users", {"email": u["email"], "name": u["name"], "password": _s.token_urlsafe(24),
                                         "storageLabel": u["username"], "shouldChangePassword": False}, H)
    log(t("Immich: SSO an, Benutzer angelegt (Zuordnung über die E-Mail)", "Immich: SSO on, users created (matched by e-mail)"))


def technitium(A, ctx, env):
    """Zones and records for the portal names, forwarders, ad block list, and single sign-on with Authentik (OIDC, Technitium v15+)."""
    import urllib.parse
    log("Technitium DNS: Zonen, Weiterleitungen, Blocklisten, SSO mit Authentik", "== ")
    base = f"http://{cip('technitium')}:5380"

    def get(path, token=None, **params):
        h = {"Authorization": f"Bearer {token}"} if token else {}
        return http(f"{base}{path}?{urllib.parse.urlencode(params)}", headers=h, timeout=60)
    def post(path, token, **params):      # secrets go in the request body, not into a URL that ends up in logs
        return http(f"{base}{path}", urllib.parse.urlencode(dict(params, token=token)).encode(), method="POST", timeout=60)
    wait("technitium", lambda: get("/api/status").get("status") == "ok", 300, 5)
    r = http(f"{base}/api/user/login", urllib.parse.urlencode({"user": "admin", "pass": env["TECH_ADMIN_PASS"]}).encode(), method="POST", timeout=30)
    if r.get("status") != "ok":
        raise RuntimeError("Technitium login failed (is TECH_ADMIN_PASS the password of an existing installation?)")
    tok = r["token"]
    ip = A["lan_ip"]

    def zone(name):
        r = get("/api/zones/create", tok, zone=name, type="Primary")
        if r.get("status") != "ok" and "already exist" not in str(r.get("errorMessage", "")).lower():
            raise RuntimeError(f"zone {name}: {r}")

    def a_record(domain, zone_name):
        r = get("/api/zones/records/add", tok, zone=zone_name, domain=domain, type="A", ipAddress=ip, ttl="300", overwrite="true")
        if r.get("status") != "ok":
            raise RuntimeError(f"record {domain}: {r}")
    if A["access"] == "cloudflare":
        # Public names must keep resolving through Cloudflare: one small zone per home-network-only name, nothing else.
        names = [ctx.fqdn(k) for k in A["apps"] if APPS[k]["host"] and not ctx.public(k)]
        for n in names:
            zone(n)
            a_record(n, n)
    else:
        zone(ctx.domain)                       # the whole domain answers with this server's LAN address (split DNS)
        a_record(ctx.domain, ctx.domain)
        a_record("*." + ctx.domain, ctx.domain)
    cur = get("/api/settings/get", tok).get("response", {})
    if not cur.get("forwarders"):        # first run only: later changes made in Technitium itself are the owner's, apply must not reset them
        st = get("/api/settings/set", tok, forwarders="1.1.1.1,9.9.9.9", recursion="AllowOnlyForPrivateNetworks", enableBlocking="true",
                 blockListUrls="https://raw.githubusercontent.com/StevenBlack/hosts/master/hosts")
        if st.get("status") != "ok":
            raise RuntimeError(f"settings: {st}")
    # single sign-on: Authentik issuer + group map (entitlement "Technitium Admins" -> local group Administrators)
    sso = post("/api/admin/sso/set", tok, ssoEnabled="true", ssoAuthority=f"https://{ctx.fqdn('portal')}/application/o/technitium/",
              ssoClientId="technitium", ssoClientSecret=env["OIDC_SECRET_TECHNITIUM"], ssoAllowSignup="true",
              ssoAllowSignupOnlyForMappedUsers="true", ssoGroupMap=f"{APPS['technitium']['roles_entitlement']}|Administrators")
    if sso.get("status") != "ok":
        raise RuntimeError(f"sso: {sso}")
    try:     # the web service restarts after the SSO change: give it a moment before checking
        wait("technitium sso", lambda: get("/api/status").get("ssoEnabled") is True, 60, 3)
        sso_on = True
    except RuntimeError:
        sso_on = False
    log(t("Technitium: Zonen angelegt, Weiterleitungen 1.1.1.1/9.9.9.9, Werbe-Blockliste an, SSO ", "Technitium: zones created, forwarders 1.1.1.1/9.9.9.9, ad block list on, SSO ")
        + (t("aktiv", "enabled") if sso_on else "!! NOT enabled"), "  " if sso_on else "!! ")
    if not sso_on:
        REPORT.append(("todo", t("Technitium: Anmeldung über das Portal ist NICHT aktiv geworden. 'portal-ctl apply' wiederholt es; bis dahin lokal mit 'admin' und TECH_ADMIN_PASS.",
                                 "Technitium: sign-in through the portal did NOT come up. 'portal-ctl apply' retries it; until then local login 'admin' with TECH_ADMIN_PASS.")))
    REPORT.append(("tech", t("Technitium: Anmeldung über das Portal (Kachel 'Technitium DNS'). Notfallzugang lokal: Benutzer 'admin', Passwort TECH_ADMIN_PASS in /opt/portal/.env.",
                              "Technitium: log in through the portal (tile 'Technitium DNS'). Local fallback: user 'admin', password TECH_ADMIN_PASS in /opt/portal/.env.")))


def qbit_trust(env):
    """Only the media network skips qBittorrent's password (Caddy behind the gate, the *arr apps). The config file is written once and
    qBittorrent rewrites it on exit, so existing installs are corrected through the web API."""
    import http.cookiejar
    from .render import MEDIA_SUBNET
    q = f"http://{cip('gluetun' if running_c('gluetun') else 'qbittorrent')}:8080/api/v2"
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    resp = op.open(q + "/auth/login", urllib.parse.urlencode({"username": "admin", "password": env["QBIT_PASS"]}).encode(), timeout=20)
    r = resp.read().decode()
    if not ("Ok." in r or resp.status == 204):      # qBittorrent 5.x: 204 No Content on success (older: 200 "Ok.")
        log("qBittorrent: login with QBIT_PASS failed, whitelist not checked", "!! ")
        return
    pr = json.loads(op.open(q + "/app/preferences", timeout=20).read())
    want = {"bypass_auth_subnet_whitelist": MEDIA_SUBNET, "bypass_auth_subnet_whitelist_enabled": True, "web_ui_reverse_proxies_list": MEDIA_SUBNET}
    if any(pr.get(k) != v for k, v in want.items()):
        op.open(q + "/app/setPreferences", urllib.parse.urlencode({"json": json.dumps(want)}).encode(), timeout=20).read()
        log(f"qBittorrent: " + t(f"ohne Passwort nur noch aus dem Medien-Netz {MEDIA_SUBNET}", f"password-free only from the media network {MEDIA_SUBNET}"))


def arr_apps(A, ctx, env):
    present = [k for k in ARR_PORTS if k in A["apps"]]
    if not present:
        return
    log("*arr: Wurzelordner, Download-Client, Prowlarr-Verbindungen (TRaSH-Struktur /data)", "== ")
    ip = {k: cip(k) for k in present}
    key = {k: env[f"{k.upper()}_API_KEY"] for k in present}
    ver = {"sonarr": "v3", "radarr": "v3", "lidarr": "v1", "prowlarr": "v1"}

    def api(k, path, data=None, method=None):
        return http(f"http://{ip[k]}:{ARR_PORTS[k]}/api/{ver[k]}/{path}", data, {"X-Api-Key": key[k]}, method)
    for k in present:
        wait(k, lambda k=k: api(k, "system/status").get("version"), 300, 5)
    vpn = ctx.opt("qbittorrent", "vpn", "gluetun") == "gluetun"
    qhost = "gluetun" if vpn else "qbittorrent"
    roots = {"sonarr": "/data/media/tv", "radarr": "/data/media/movies", "lidarr": "/data/media/music"}
    cats = {"sonarr": ("tvCategory", "tv-sonarr"), "radarr": ("movieCategory", "radarr"), "lidarr": ("musicCategory", "lidarr")}
    for k in ("sonarr", "radarr", "lidarr"):
        if k not in present:
            continue
        if not any(r["path"].rstrip("/") == roots[k] for r in api(k, "rootfolder")):
            body = {"path": roots[k]}
            if k == "lidarr":
                body.update({"name": "Music", "defaultQualityProfileId": api(k, "qualityprofile")[0]["id"],
                             "defaultMetadataProfileId": api(k, "metadataprofile")[0]["id"]})
            api(k, "rootfolder", body)
        if "qbittorrent" in A["apps"] and not any(d["implementation"] == "QBittorrent" for d in api(k, "downloadclient")):
            sch = next(s for s in api(k, "downloadclient/schema") if s["implementation"] == "QBittorrent")
            set_fields(sch, {"host": qhost, "port": 8080, "username": "admin", "password": env["QBIT_PASS"], cats[k][0]: cats[k][1]})
            sch.update({"name": "qBittorrent", "enable": True, "priority": 1})
            # Sonarr/Radarr test the connection before saving. While the VPN is not up, qBittorrent's web UI is not reachable
            # through gluetun: retry for a while, then leave it as an open item (portal-ctl apply adds it later).
            try:
                # no forceSave: the app tests the connection before it saves, so a wrong password or host is never stored as "connected"
                wait(f"{k} -> qBittorrent", lambda: http(f"http://{ip[k]}:{ARR_PORTS[k]}/api/{ver[k]}/downloadclient",
                                                          sch, {"X-Api-Key": key[k]}), 120, 10)
            except RuntimeError as e:
                why = t("VPN nicht aktiv", "VPN not up") if not running_c("qbittorrent") else str(e)[-200:]
                REPORT.append(("todo", t(f"{APPS[k]['name']}: Download-Client qBittorrent noch nicht verbunden ({why}). "
                                         "Nach 'portal-ctl vpn' erledigt das 'portal-ctl apply'.",
                                         f"{APPS[k]['name']}: download client qBittorrent not connected yet ({why}). "
                                         "After 'portal-ctl vpn', 'portal-ctl apply' does it.")))
                log(f"{k}: qBittorrent " + t("nicht erreichbar - später", "not reachable - later") + f" ({why})", "!! ")
        log(f"{k}: {roots[k]}" + (f", qBittorrent ({qhost}:8080, {cats[k][1]})" if "qbittorrent" in A["apps"] else ""))
    if "qbittorrent" in A["apps"] and running_c("qbittorrent"):
        qbit_trust(env)
    if "prowlarr" in present:
        have = {a["implementation"] for a in api("prowlarr", "applications")}
        schemas = api("prowlarr", "applications/schema")
        for k in ("sonarr", "radarr", "lidarr"):
            impl = k.capitalize()
            if k not in present or impl in have:
                continue
            sch = next(s for s in schemas if s["implementation"] == impl)
            set_fields(sch, {"prowlarrUrl": "http://prowlarr:9696", "baseUrl": f"http://{k}:{ARR_PORTS[k]}", "apiKey": key[k]})
            sch.update({"name": impl, "syncLevel": "fullSync"})
            wait(f"prowlarr -> {k}", lambda sch=sch: api("prowlarr", "applications", sch), 120, 10)     # tested by Prowlarr on save
            log(f"prowlarr -> {k}: fullSync")
        if "flaresolverr" in A["apps"] and not api("prowlarr", "indexerProxy"):
            tag = next((x for x in api("prowlarr", "tag") if x["label"] == "flaresolverr"), None) or api("prowlarr", "tag", {"label": "flaresolverr"})
            sch = next(s for s in api("prowlarr", "indexerProxy/schema") if s["implementation"] == "FlareSolverr")
            set_fields(sch, {"host": "http://flaresolverr:8191/"})
            sch.update({"name": "FlareSolverr", "tags": [tag["id"]]})
            wait("prowlarr -> flaresolverr", lambda: api("prowlarr", "indexerProxy", sch), 120, 10)
            log(t("prowlarr: FlareSolverr (Tag 'flaresolverr' an Indexer hängen, die ihn brauchen)",
                  "prowlarr: FlareSolverr (add the tag 'flaresolverr' to indexers that need it)"))
    if "recyclarr" in A["apps"]:
        r = subprocess.run(["docker", "exec", "recyclarr", "recyclarr", "sync"], text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=900)
        out, ok = r.stdout or "", r.returncode == 0
        log("recyclarr sync: " + ("ok" if ok else out.strip()[-400:]), "  " if ok else "!! ")


def vpn_check(A, ctx):
    """Leak check: the public IP inside qBittorrent's network must differ from the server's; without a working VPN there must be NO internet."""
    if "qbittorrent" not in A["apps"] or ctx.opt("qbittorrent", "vpn", "gluetun") != "gluetun":
        return
    if "gluetun" not in run("docker ps --format '{{.Names}}'"):
        REPORT.append(("vpn", t("qBittorrent und gluetun sind noch AUS: VPN-Anbieter fehlt (portal-ctl vpn).",
                                "qBittorrent and gluetun are still OFF: VPN provider missing (portal-ctl vpn).")))
        return
    log(t("VPN-Gate prüfen (Leak-Test)", "Checking the VPN gate (leak test)"), "== ")
    home = run("curl -s -m 10 https://ipinfo.io/ip", check=False).strip()
    time.sleep(20)
    inside = run(["docker", "exec", "qbittorrent", "curl", "-s", "-m", "10", "https://ipinfo.io/ip"], check=False).strip()
    v4 = re.compile(r"^\d+\.\d+\.\d+\.\d+$")
    if inside and v4.match(inside) and not v4.match(home):
        msg = t(f"Leak-Test ohne Urteil: die Heim-IP war nicht ermittelbar (ipinfo.io), qBittorrent erscheint als {inside}. Später mit portal-ctl leaktest wiederholen.",
                f"Leak test without verdict: the home IP could not be determined (ipinfo.io); qBittorrent appears as {inside}. Repeat later with portal-ctl leaktest.")
        log(msg, "!! ")
    elif not inside or not v4.match(inside) or "curl:" in inside or "Could not" in inside:
        msg = t(f"qBittorrent hat KEINE Internetverbindung (VPN nicht verbunden) - das Gate sperrt korrekt. Heim-IP {home} ist geschützt.",
                f"qBittorrent has NO internet (VPN not connected) - the gate blocks correctly. Home IP {home} is protected.")
        log(msg)
    elif inside == home:
        msg = t(f"!! LEAK: qBittorrent nutzt die Heim-IP {home}. qBittorrent wird gestoppt.", f"!! LEAK: qBittorrent uses the home IP {home}. Stopping qBittorrent.")
        log(msg, "!! ")
        run("docker stop qbittorrent", check=False)
    else:
        msg = t(f"VPN aktiv: qBittorrent erscheint als {inside}, Heim-IP {home} bleibt verborgen.", f"VPN active: qBittorrent appears as {inside}, home IP {home} stays hidden.")
        log(msg)
    REPORT.append(("vpn", msg))


def db_list(A):
    """(container, database, user) of every PostgreSQL the stack runs."""
    dbs = [("authentik-db", "authentik", "authentik")]
    for app, c, u in (("nextcloud", "nextcloud-db", "nextcloud"), ("immich", "immich-db", "immich"), ("paperless", "paperless-db", "paperless")):
        if app in A["apps"]:
            dbs.append((c, u, u))
    if "k7" in A["apps"]:
        dbs.append(("k7-db", "K7", "k7"))      # K7 keeps its library and users in PostgreSQL (database name K7, user k7)
    return dbs


SQLITE_APPS = ("vaultwarden", "kuma", "sonarr", "radarr", "lidarr", "prowlarr", "bazarr", "mealie", "seerr")


def backup(A, ctx):
    """Nightly job. One folder per run (date AND time: 'portal-ctl update' records the folder as its restore point, and a later run the
    same day must not overwrite it). Every step runs; failures are collected and make the exit code non-zero (one missing database no longer kills the rest).
    SQLite apps are paused for the archive (a live copy of a database file can be torn: Vaultwarden!). Paths are quoted, files 0600."""
    if not A["backup"]["enabled"]:
        for f in ("/usr/local/sbin/portal-backup", "/etc/cron.d/portal-backup"):
            os.path.exists(f) and os.remove(f)
        return
    import shlex
    log("Backup-Job (täglich)" if A["lang"] == "de" else "Backup job (daily)", "== ")
    P = A["paths"]
    q = shlex.quote
    sqlite = [a for a in SQLITE_APPS if a in A["apps"]]
    push = ""
    if "kuma" in A["apps"]:
        push = ("IP=$(docker inspect -f '{{(index .NetworkSettings.Networks \"portal_portal\").IPAddress}}' kuma 2>/dev/null) && "
                "curl -fsS -m 10 \"http://$IP:3001/api/push/$(grep '^KUMA_PUSH_TOKEN=' " + q(f"{STACK}/.env") + " | cut -d= -f2-)?status=up&msg=OK\" >/dev/null || true")
    sh = ["#!/bin/sh", "# Generated by portal-setup: database dumps + settings (not the media/photo files themselves). Re-written by portal-ctl apply.",
          "set -u", "umask 077",
          "exec 9>/run/portal-backup.lock",
          "flock -n 9 || { echo \"$(date '+%F %T') backup already running\"; exit 0; }",
          f"B={q(P['backup'])}", "D=\"$B/$(date +%F_%H%M%S)\"", "mkdir -p \"$D\" && chmod 700 \"$B\" \"$D\"", "FAIL=\"\"",
          "fail() { FAIL=\"$FAIL $1\"; echo \"$(date '+%F %T') backup step failed: $1\"; }",
          # at least 2 GB free (dumps + archive); otherwise skip instead of filling the disk the databases live on
          "FREE=$(df -Pk \"$B\" | awk 'NR==2{print $4}')",
          "[ \"${FREE:-0}\" -gt 2000000 ] || { echo \"$(date '+%F %T') backup FAILED: less than 2 GB free in $B\"; exit 1; }"]
    for c, db, u in db_list(A):
        sh.append(f"if docker inspect {c} >/dev/null 2>&1; then docker exec {c} pg_dump -U {u} -Fc {db} > \"$D/{c}.dump.tmp\" "
                  f"&& mv \"$D/{c}.dump.tmp\" \"$D/{c}.dump\" || {{ rm -f \"$D/{c}.dump.tmp\"; fail {c}; }}; else fail {c}-missing; fi")
    if sqlite:
        sh.append(f"RUN=$(docker ps --format '{{{{.Names}}}}' | grep -xE '{'|'.join(sqlite)}' || true)")
        sh.append("trap '[ -n \"$RUN\" ] && docker start $RUN >/dev/null' EXIT")
        sh.append("[ -n \"$RUN\" ] && docker stop -t 30 $RUN >/dev/null")
    excl = ["./*-db", "./immich-ml", "./caddy/logs", "./nextcloud", "./jellyfin/cache", "./jellyfin/data/transcodes",
            "./plex/Library/Application Support/Plex Media Server/Cache", "./plex/Library/Application Support/Plex Media Server/Crash Reports"]
    keep_nc = " ".join(f"./nextcloud/{d}" for d in ("config", "custom_apps", "themes"))
    sh.append(f"cd {q(P['appdata'])} && NC=$(ls -d {keep_nc} 2>/dev/null); tar " + " ".join(f"--exclude={q(e)}" for e in excl)
              + " -czf \"$D/appdata.tgz\" . $NC; RC=$?; [ $RC -le 1 ] || fail appdata")       # exit 1 = "file changed as we read it": still usable
    if sqlite:
        sh += ["[ -n \"$RUN\" ] && docker start $RUN >/dev/null", "trap - EXIT"]
    sh += [f"cp -a {q(STACK + '/.env')} {q(STACK + '/answers.json')} {q(STACK + '/compose.yaml')} {q(STACK + '/versions.lock.json')} \"$D/\" 2>/dev/null || fail settings",
           f"echo \"$D\" > {q(STACK + '/last-backup')}",
           f"find \"$B\" -mindepth 1 -maxdepth 1 -type d -name '20*' -mtime +{int(A['backup']['keep_days'])} -exec rm -rf {{}} +",
           "if [ -n \"$FAIL\" ]; then echo \"$(date '+%F %T') backup FAILED:$FAIL $D\"; exit 1; fi",
           "echo \"$(date '+%F %T') backup ok $D\""]
    if push:
        sh.append(push + "      # Uptime Kuma: no push for a day = alarm")
    path = "/usr/local/sbin/portal-backup"
    with open(path, "w") as f:
        f.write("\n".join(sh) + "\n")
    os.chmod(path, 0o700)
    hh, mm = A["backup"].get("time", "03:30").split(":")
    with open("/etc/cron.d/portal-backup", "w") as f:
        f.write(f"{int(mm)} {int(hh)} * * * root {path} >> /var/log/portal-backup.log 2>&1\n")
    os.makedirs(P["backup"], exist_ok=True)
    os.chmod(P["backup"], 0o700)


def restore_dbs(A, d):
    """pg_restore every dump of backup folder d into its database (the app containers are stopped meanwhile). Used by portal-ctl rollback --restore-db."""
    if not d or not os.path.isdir(d):
        raise RuntimeError(f"no backup folder recorded ({d!r}); give one: portal-ctl rollback --restore-db=/path/to/backup/YYYY-MM-DD")
    dbs = [x for x in db_list(A) if os.path.exists(f"{d}/{x[0]}.dump")]
    if not dbs:
        raise RuntimeError(f"no *.dump files in {d}")
    names = run(["docker", "ps", "--filter", "label=com.docker.compose.project=portal", "--format", "{{.Names}}"]).split()
    apps = [n for n in names if not n.endswith("-db") and not n.endswith("-redis") and n != "caddy"]
    log(t(f"Datenbanken aus {d} zurückspielen: {', '.join(c for c, _, _ in dbs)}", f"Restoring databases from {d}: {', '.join(c for c, _, _ in dbs)}"), "== ")
    run(["docker", "stop", "-t", "60"] + apps, check=False)
    for c, db, u in dbs:
        with open(f"{d}/{c}.dump", "rb") as f:
            r = subprocess.run(["docker", "exec", "-i", c, "pg_restore", "-U", u, "-d", db, "--clean", "--if-exists"],     # keep owners: Nextcloud uses its own oc_* role
                               stdin=f, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out = r.stdout.decode(errors="replace")
        errs = [l for l in out.splitlines() if "error:" in l.lower() and "does not exist" not in l]
        log(f"{c}: " + ("ok" if not errs else f"{len(errs)} errors: {errs[0][:160]}"), "  " if not errs else "!! ")


# ---------------------------------------------------------------------------- 5. checks
def verify(A, ctx):
    log(t("Prüfen: jede Adresse über Caddy", "Checking every address through Caddy"), "== ")
    import ssl
    sc = ssl.create_default_context()
    sc.check_hostname, sc.verify_mode = False, ssl.CERT_NONE
    ok = True
    hosts = [("portal", ctx.fqdn("portal"))] + [(k, ctx.fqdn(k)) for k in A["apps"] if APPS[k]["host"]]
    if A["access"] == "cloudflare":
        hosts = [(k, h) for k, h in hosts if k == "portal" or not ctx.public(k)]
    for k, h in hosts:
        try:
            for attempt in range(18):      # slow starters (Paperless, Nextcloud, K7) answer 502/503 for a few minutes after the first start: ask again
                r = subprocess.run(["curl", "-sk", "-o", "/dev/null", "-w", "%{http_code} %{redirect_url}", "-m", "20",
                                    "--resolve", f"{h}:443:127.0.0.1", f"https://{h}/"], capture_output=True, text=True).stdout
                code, _, loc = r.partition(" ")
                if code not in ("000", "502", "503", "504"):
                    break
                time.sleep(10)
            exp = APPS[k]["integ"] if k != "portal" else "portal"
            good = code in ("200", "301", "302", "303", "307", "308")
            if exp == "gate":
                good = code in ("302", "307") and ("outpost.goauthentik.io" in loc or ctx.fqdn("portal") in loc)
            log(f"{h:<38} {code} {loc[:60]}", "  " if good else "!! ")
            ok &= good
        except Exception as e:
            log(f"{h}: {e}", "!! ")
            ok = False
    # only OUR stack: the host may run other containers (a real server usually does), their state is not our failure
    st = run("docker ps -a --filter label=com.docker.compose.project=portal --format '{{.Names}} {{.Status}}'")
    bad = [l for l in st.splitlines() if "Restarting" in l or ("Exited" in l and "Exited (0)" not in l)]
    h = ctx.fqdn("portal")
    ca = ["--cacert", f"{STACK}/ca/root.crt"] if ctx.internal_ca and os.path.exists(f"{STACK}/ca/root.crt") else []
    if ca or A["access"] == "proxy":
        r = subprocess.run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "-m", "20", *ca, "--resolve", f"{h}:443:127.0.0.1", f"https://{h}/"],
                           capture_output=True, text=True)
        good = r.returncode == 0
        log(t(f"Zertifikatskette {h}: ", f"Certificate chain {h}: ") + ("ok" if good else f"FAILED (curl {r.returncode})"), "  " if good else "!! ")
        ok &= good
    for l in bad:
        log(l, "!! ")
    return ok and not bad


def report(A, ctx, env):
    L = [t("FERTIG - dein Portal", "DONE - your portal"), "=" * 40, f"Portal: https://{ctx.fqdn('portal')}", ""]
    for u in A["users"]:
        if u.get("admin"):
            l = link(A, u["username"])
            what = (t("Passwort setzen + zweiter Faktor", "set password + second factor") if A.get("mfa", "required") == "required"
                    else t("Passwort setzen; zweiter Faktor danach freiwillig im Profil", "set password; second factor afterwards voluntarily in the profile"))
            L.append(t(f"Einrichtungs-Link für {u['username']} (24 h, einmalig; {what}):", f"Setup link for {u['username']} (24 h, once; {what}):"))
            L.append("  " + (l or "?"))
    L += ["", t("Weitere Personen bekommen ihren Link mit:  portal-ctl link <benutzername>", "Other people get their link with:  portal-ctl link <username>"), ""]
    for k in A["apps"]:
        if APPS[k]["host"]:
            L.append(f"  {APPS[k]['name']:<20} https://{ctx.fqdn(k):<36} {'Internet' if ctx.public(k) else t('Heimnetz/VPN', 'home/VPN')}")
    L.append("")
    todo = []
    if A["access"] == "lan" or (A["access"] == "cloudflare" and any(APPS[k]["host"] and not ctx.public(k) for k in A["apps"])):
        todo.append(t(f"Stammzertifikat {STACK}/ca/root.crt auf jedem Gerät als vertrauenswürdig installieren (Anleitung, englisch: docs/OPTIONS.md).",
                      f"Install the root certificate {STACK}/ca/root.crt as trusted on every device (how-to: docs/OPTIONS.md)."))
    if A["access"] == "cloudflare":
        pub = [ctx.fqdn("portal")] + [ctx.fqdn(k) for k in A["apps"] if APPS[k]["host"] and ctx.public(k)]
        todo.append(t("Cloudflare Zero Trust > Tunnel > Public Hostnames: für jeden Namen Service http://caddy:80 eintragen:\n    ",
                      "Cloudflare Zero Trust > Tunnel > Public hostnames: add each name with service http://caddy:80:\n    ") + "\n    ".join(pub))
    if A["access"] == "proxy":
        todo.append(t("Router: TCP 80 und 443 an diesen Server weiterleiten; DNS: alle Namen (oder *.domain) auf die öffentliche IP.",
                      "Router: forward TCP 80 and 443 to this server; DNS: all names (or *.domain) to the public IP."))
    if any(a in A["apps"] for a in ("pihole", "technitium")):
        todo.append(t(f"Router: {A['lan_ip']} als DNS-Server im DHCP eintragen.", f"Router: set {A['lan_ip']} as DNS server in DHCP."))
    if "wg-easy" in A["apps"]:
        todo.append(t(f"VPN: https://{ctx.fqdn('wg-easy')} öffnen und die Einrichtung abschließen; Router: UDP 51820 weiterleiten. "
                      f"Wichtig: In wg-easy als DNS-Server {A['lan_ip']} (den DNS-Dienst dieses Servers) eintragen, sonst finden VPN-Geräte die Namen "
                      f"{'(*.' + A['domain'] + ') ' if A['access'] == 'lan' else ''}nicht.",
                      f"VPN: open https://{ctx.fqdn('wg-easy')} and finish its setup; router: forward UDP 51820. Important: set {A['lan_ip']} "
                      f"(this server's DNS service) as the DNS server in wg-easy, otherwise VPN devices cannot find the names "
                      f"{'(*.' + A['domain'] + ') ' if A['access'] == 'lan' else ''}."))
    elif A["access"] == "lan":
        todo.append(t("Von unterwegs: ohne VPN ist im Heimnetz-Modus nichts erreichbar. Empfehlung: WireGuard (wg-easy) nachinstallieren: portal-setup --edit.",
                      "On the go: in home-network mode nothing is reachable without a VPN. Recommended: add WireGuard (wg-easy): portal-setup --edit."))
    if A.get("mfa", "required") != "required":
        todo.append(t("Zweiter Faktor ist NICHT Pflicht. Mindestens die Admin-Konten sollten ihn selbst einschalten: Profil > Einstellungen > MFA-Geräte "
                      "(Passkey oder Authenticator-App). Pflicht einschalten: portal-setup --edit, Abschnitt Sicherheit.",
                      "The second factor is NOT required. At least the admin accounts should switch it on themselves: profile > settings > MFA devices "
                      "(passkey or authenticator app). To require it: portal-setup --edit, security section."))
    if "prowlarr" in A["apps"]:
        todo.append(t("Prowlarr: Indexer eintragen (Settings sind fertig; Sonarr/Radarr bekommen sie automatisch).",
                      "Prowlarr: add your indexers (everything else is wired; Sonarr/Radarr receive them automatically)."))
    if "jellyfin" in A["apps"]:
        todo.append(t("Jellyfin: beim ersten Aufruf Admin anlegen, Bibliotheken /data/media/movies (Filme) und /data/media/tv (Serien) hinzufügen. "
                      "Das ist die Verbindung zu den *arr-Apps: Sonarr/Radarr legen die Dateien genau dort ab.",
                      "Jellyfin: create the admin on first visit, add libraries /data/media/movies (movies) and /data/media/tv (shows). "
                      "That is the link to the *arr apps: Sonarr/Radarr put the files exactly there."))
    if "plex" in A["apps"]:
        todo.append(t("Plex: https://" + ctx.fqdn("plex") + " öffnen (oder http://<LAN-IP>:32400/web), mit dem Plex-Konto anmelden, Bibliotheken /data/media/movies (Filme) und "
                      "/data/media/tv (Serien) hinzufügen. Das ist die Verbindung zu den *arr-Apps.",
                      "Plex: open https://" + ctx.fqdn("plex") + " (or http://<LAN-IP>:32400/web), sign in with the Plex account, add libraries /data/media/movies "
                      "(movies) and /data/media/tv (shows). That is the link to the *arr apps."))
    if "k7" in A["apps"]:
        tok = ""
        try:     # K7 prints a one-time setup token in its log at the first start; the admin enters it on /setup (it protects against a stranger claiming the admin account)
            out = run("docker logs k7 2>&1 | grep -o 'K7_SETUP_TOKEN=.*' | head -1", check=False)
            tok = out.strip().split("=", 1)[1] if "=" in out else ""
        except Exception:
            pass
        todo.append(t(f"K7: https://{ctx.fqdn('k7')}/setup öffnen, das Einrichtungs-Token eintragen ({'Token: ' + tok if tok else 'steht im Log: docker logs k7 | grep K7_SETUP_TOKEN'}) und "
                      "'Create admin account with Portal' wählen: Dieser Benutzer wird K7-Administrator. Dann Bibliotheken anlegen: /media/movies (Filme), /media/series (Serien), "
                      "/media/music (Musik); sie sind nur lesbar eingehängt. Musik-Apps (Symfonium, Feishin): in K7 unter Einstellungen > Externe Clients ein App-Passwort erzeugen (OpenSubsonic).",
                      f"K7: open https://{ctx.fqdn('k7')}/setup, enter the setup token ({'token: ' + tok if tok else 'it is in the log: docker logs k7 | grep K7_SETUP_TOKEN'}) and choose "
                      "'Create admin account with Portal': that user becomes K7 administrator. Then add libraries: /media/movies (movies), /media/series (shows), /media/music (music); they are mounted "
                      "read-only. Music apps (Symfonium, Feishin): create an app password in K7 under Settings > External clients (OpenSubsonic)."))
    if any(a in A["apps"] for a in ("jellyfin", "plex")) and any(a in A["apps"] for a in ("sonarr", "radarr")):
        both = "jellyfin" in A["apps"] and "plex" in A["apps"]
        ms = "Jellyfin/Plex" if both else ("Jellyfin" if "jellyfin" in A["apps"] else "Plex")
        todo.append(t(f"Optional, damit neue Folgen sofort erscheinen: in Sonarr und Radarr unter Einstellungen > Verbinden > {ms} eintragen (der Mediaserver scannt sonst "
                      "selbst nach einigen Minuten). Die Dateinamen sind schon passend zu deinem Mediaserver eingestellt (Recyclarr).",
                      f"Optional, so new episodes show up immediately: in Sonarr and Radarr add {ms} under Settings > Connect (otherwise the media server scans on "
                      "its own after a few minutes). File names are already set to match your media server (Recyclarr)."))
    if "seerr" in A["apps"]:
        todo.append(t("Seerr: beim ersten Aufruf mit Jellyfin/Plex verbinden, dann Sonarr (http://sonarr:8989) und Radarr (http://radarr:7878) mit den API-Keys aus .env.",
                      "Seerr: on first visit connect Jellyfin/Plex, then Sonarr (http://sonarr:8989) and Radarr (http://radarr:7878) with the API keys from .env."))
    if "bazarr" in A["apps"]:
        todo.append(t("Bazarr: Sonarr/Radarr eintragen (Host sonarr/radarr, API-Keys aus .env), Sprachen wählen.",
                      "Bazarr: add Sonarr/Radarr (host sonarr/radarr, API keys from .env), choose languages."))
    if "vaultwarden" in A["apps"]:
        todo.append(t("Vaultwarden: Personen über die Admin-Seite /admin einladen (Token: VW_ADMIN_TOKEN in .env).",
                      "Vaultwarden: invite people via the admin page /admin (token: VW_ADMIN_TOKEN in .env)."))
    for key, val in REPORT:
        if key == "vpn":
            todo.append("qBittorrent: " + val)
        elif key in ("todo", "tech"):
            todo.append(val)
    tests = [v for k, v in REPORT if k == "test"]
    L.append(t("Nachprüfung (portal-ctl test): ", "Post-install test (portal-ctl test): ") + (t("Auffälligkeiten:", "findings:") if tests else t("alles in Ordnung.", "all fine.")))
    L += [f"   - {x}" for x in tests]
    if tests:
        L.append("")
    L.append(t("Noch zu tun:", "Still to do:"))
    L += [f" {i}. {x}" for i, x in enumerate(todo, 1)]
    L += ["", t("Notfall-Blatt mit allen Zugangsdaten und Befehlen zum Ausdrucken/Speichern:  portal-ctl secrets --encrypt blatt.enc   (oder --print, --save, --html)\n"
                "Nur die Befehle, ohne Geheimnisse:  portal-ctl info",
                "Emergency sheet with all credentials and commands to print/save:  portal-ctl secrets --encrypt sheet.enc   (or --print, --save, --html)\n"
                "Only the commands, no secrets:  portal-ctl info"),
          t("Ausgesperrt (verlorenes Handy/Schlüssel)? Auf dem Server:  portal-ctl recover <benutzer>   (docs/RECOVERY.md)",
            "Locked out (lost phone/key)? On the server:  portal-ctl recover <user>   (docs/RECOVERY.md)"),
          t(f"Backup: bleibt auf DIESEM Rechner, unverschlüsselt (enthält .env). Verschlüsselte Kopie außer Haus ist NICHT Teil des Kits: selbst einrichten (borg/restic).",
            f"Backup: stays on THIS machine, unencrypted (contains .env). An encrypted off-site copy is NOT part of the kit: set it up yourself (borg/restic)."),
          t(f"Geheimnisse: {STACK}/.env (Kopie in einen Passwort-Manager!). Protokoll: {LOG}",
            f"Secrets: {STACK}/.env (copy to a password manager!). Log: {LOG}")]
    txt = "\n".join(L)
    with open(os.path.join(STACK, "REPORT.txt"), "w") as f:
        f.write(txt + "\n")
    os.chmod(os.path.join(STACK, "REPORT.txt"), 0o600)
    print("\n" + txt)


def wizard_identity(A):
    from . import wizard
    return wizard.identity(A)


def wizard_save(A):
    from . import wizard
    wizard.save(A)


def install(A):
    os.makedirs(STACK, exist_ok=True)
    os.chmod(STACK, 0o700)
    if A.get("installed") and A["installed"] != wizard_identity(A) and os.path.exists("/usr/local/sbin/portal-backup"):
        log(t("Domain/Zugang geändert: Backup vorab", "Domain/access changed: backup first"), "== ")
        run("/usr/local/sbin/portal-backup", check=False)
    log(f"portal-setup install ({A['arch']}, {len(A['apps'])} apps, access={A['access']})", "== ")
    ids = ensure_host(A)
    ctx, env = render(A, STACK, ids)
    bring_up(A, ctx)
    authentik(A, ctx)
    log(t("Alle Apps starten", "Starting all apps"), "== ")
    staged_up()
    if "technitium" in A["apps"]:
        technitium(A, ctx, env)
    if "nextcloud" in A["apps"]:
        nextcloud(A, ctx, env)
    if "immich" in A["apps"]:
        immich(A, ctx, env)
    arr_apps(A, ctx, env)
    vpn_check(A, ctx)
    backup(A, ctx)
    vpn_watchdog(A)
    if "kuma" in A["apps"]:
        from . import kuma
        kuma.setup(A, ctx, env, log, REPORT)
    ok = verify(A, ctx)
    from . import checks
    log(t("Nachprüfung: greifen die Einstellungen? (portal-ctl test)", "Post-install test: did the settings take effect? (portal-ctl test)"), "== ")
    checks.main(A, quiet=True)
    for st, g, n, d in checks.R:
        if st in ("FAIL", "WARN"):
            log(f"{st} [{g}] {n} {d}", "!! ")
            REPORT.append(("test", f"{st} [{g}] {n}" + (f" ({d})" if d else "")))
    ok = ok and not any(r[0] == "FAIL" for r in checks.R)
    changed = A.get("installed") and A["installed"] != wizard_identity(A)
    if changed:
        REPORT.append(("todo", t("Domain/Zugang/Namen wurden geändert: Passkeys sind ungültig, Geräte und Apps müssen neu angemeldet werden. "
                                 "Jede Person bekommt einen neuen Link mit: portal-ctl recover <benutzer>.",
                                 "Domain/access/names were changed: passkeys are void, devices and apps must sign in again. "
                                 "Give each person a new link with: portal-ctl recover <user>.")))
    if ok:       # a failed install must not count as "installed" (the identity guard would then misfire)
        A["installed"] = wizard_identity(A)
        A.pop("accept_identity_change", None)
        wizard_save(A)
    report(A, ctx, env)
    if sys.stdin.isatty():
        from . import sheet
        sheet.offer(A)
    return ok
