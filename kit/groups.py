"""Who sees which app: portal admins plus groups the owner defines.

answers.json
  "groups": [{"id": "family", "name": "Familie", "apps": ["nextcloud", "immich", "jellyfin"]},
             {"id": "media",  "name": "Medien",  "apps": ["jellyfin", "seerr"]}]
  "users":  [{"username": "anna", "name": "Anna", "email": "anna@example.org", "admin": true,  "groups": []},
             {"username": "ben",  "name": "Ben",  "email": "ben@example.org",  "admin": false, "groups": ["family", "media"]}]

- Admins (portal-admins, Authentik superusers) always exist and see every app. They are the only ones who see the admin-only apps
  (catalog "suggest": []): the *arr apps, qBittorrent, the DNS and VPN admin pages, Dozzle, Uptime Kuma and the dashboard. These control
  the server, other people's downloads or the network, so the kit never offers them to a group.
- A group is a name plus a list of everyday apps. In Authentik it is "portal-<id>". The id is made from the name once (a-z 0-9 -) and stays
  when the group is renamed, so renaming never changes anyone's access. "admins" is reserved.
- A person is in any number of groups; "admin" is a separate flag.
- The wizard suggests "Familie/Family" (everyday apps) and "Medien/Media" (Seerr + media server). As long as the owner has not changed them
  ("groups_auto": true) they follow the app selection; any edit makes them the owner's own.
- Old answers ("role": admin/family/media per person, no "groups") are migrated by normalize(): the suggested groups get the ids family and
  media, i.e. the Authentik groups portal-family / portal-media that already exist, and the first apply adopts the memberships people
  already have in Authentik ("groups_adopt"), so nobody loses access.
"""
import re
import unicodedata

from .catalog import APPS, ORDER

ADMIN_GROUP = "portal-admins"
LEGACY = ("portal-admins", "portal-family", "portal-media")      # created by kits before user-defined groups
RESERVED = ("admins",)
RE_GID = re.compile(r"^[a-z0-9]([a-z0-9-]{0,28}[a-z0-9])?$")
SUGGESTED = {"family": ("Familie", "Family"), "media": ("Medien", "Media")}


def ak_name(gid):
    return "portal-" + gid


def eligible(k):
    """Apps a group may get: user-facing apps with a portal tile. Everything else is admin-only."""
    a = APPS.get(k)
    return bool(a and a.get("suggest") and a["integ"] != "infra" and a["host"])


def slug(name):
    s = name.strip().lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        s = s.replace(a, b)
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:30].strip("-")


def new_id(name, taken):
    base = slug(name) or "group"
    gid, n = base, 2
    while gid in taken or gid in RESERVED:
        suffix = f"-{n}"
        gid = base[:30 - len(suffix)].strip("-") + suffix
        n += 1
    return gid


def suggestions(A, keep=()):
    """The suggested groups for the current app selection; a suggestion without apps is left out unless someone is in it (or it is in keep)."""
    lang = 0 if A.get("lang", "de") == "de" else 1
    members = {g for u in A.get("users", []) for g in u.get("groups", [])}
    out = []
    for gid, names in SUGGESTED.items():
        apps = [k for k in ORDER if k in A.get("apps", []) and gid in APPS[k]["suggest"] and eligible(k)]
        if apps or gid in keep or gid in members:
            out.append({"id": gid, "name": names[lang], "apps": apps})
    return out


def normalize(A):
    """Brings any answers (old role-based ones, unattended files, the wizard's own) into the groups shape. Idempotent; returns A."""
    users = A.setdefault("users", [])
    legacy = any("role" in u for u in users)
    for u in users:
        role = u.pop("role", None)
        if "admin" not in u:
            u["admin"] = role == "admin"
        u["admin"] = bool(u["admin"])
        if "groups" not in u:
            u["groups"] = {"family": ["family"], "media": ["media"]}.get(role, [])
    g0 = A.get("groups")
    if g0 is not None and (not isinstance(g0, list) or not all(isinstance(g, dict) for g in g0)):
        return A                     # wrong shape (unattended file): problems() reports it
    if A.get("groups") is None:
        A["groups"] = suggestions(A, keep=("family", "media") if legacy else ())
        A["groups_auto"] = True
    taken = set()
    for g in A["groups"]:
        if not g.get("id"):
            g["id"] = new_id(g.get("name", ""), taken)
        g.setdefault("name", g["id"])
        g["apps"] = list(dict.fromkeys(g.get("apps") or []))
        taken.add(g["id"])
    if A.get("groups_auto"):         # untouched suggestions follow the apps; a group that exists is never dropped (apply would delete it)
        A["groups"] = suggestions(A, keep=[g["id"] for g in A["groups"]])
    if legacy:
        A["groups_adopt"] = True
    return A


def bindings(A):
    """App slug -> Authentik groups that may open it (admins first). Only apps with a tile."""
    out = {}
    for k in A.get("apps", []):
        a = APPS.get(k)
        if not a or a["integ"] == "infra" or not a["host"]:
            continue
        out[k] = [ADMIN_GROUP] + [ak_name(g["id"]) for g in A.get("groups", []) if k in g["apps"] and eligible(k)]
    return out


def user_groups(u):
    """Authentik groups the kit manages for this person."""
    return ([ADMIN_GROUP] if u.get("admin") else []) + [ak_name(g) for g in u.get("groups", [])]


def has_access(A, u, k):
    if k not in A.get("apps", []):
        return False
    if u.get("admin"):
        return True
    return eligible(k) and any(k in g["apps"] for g in A.get("groups", []) if g["id"] in u.get("groups", []))


def first_admin(A):
    return next((u for u in A.get("users", []) if u.get("admin")), None)


def apps_of(A, u):
    if u.get("admin"):
        return [k for k in A.get("apps", []) if k in bindings(A)]
    return [k for k in A.get("apps", []) if has_access(A, u, k)]


def unassigned(A):
    """Everyday apps that no group has: only admins see them."""
    return [k for k in A.get("apps", []) if eligible(k) and not any(k in g["apps"] for g in A.get("groups", []))]


def adopt(A, members):
    """members: username -> kit-managed Authentik groups the person is in now. Adds them to the answers (never removes)."""
    ids = {ak_name(g["id"]): g["id"] for g in A.get("groups", [])}
    changed = []
    skip = set(A.pop("groups_adopt_skip", []))
    for u in A.get("users", []):
        if u["username"] in skip:        # changed in the wizard during the migration: the owner's answer wins
            continue
        have = members.get(u["username"], [])
        if ADMIN_GROUP in have and not u.get("admin"):
            u["admin"] = True
            changed.append(f"{u['username']}: admin")
        for n in have:
            gid = ids.get(n)
            if gid and gid not in u["groups"]:
                u["groups"].append(gid)
                changed.append(f"{u['username']}: {gid}")
    A.pop("groups_adopt", None)
    return changed


def problems(A, t):
    """Validation messages (t = ui.t)."""
    p = []
    gs = A.get("groups")
    if not isinstance(gs, list):
        return [t("\"groups\" muss eine Liste sein", "\"groups\" must be a list")]
    seen = set()
    for g in gs:
        if not isinstance(g, dict) or not isinstance(g.get("apps", []), list):
            p.append(t(f"Gruppe {g!r}: Format", f"group {g!r}: bad format"))
            continue
        gid = g.get("id", "")
        if not RE_GID.match(gid) or gid in RESERVED:
            p.append(t(f"Gruppe '{gid}': ID nur a-z 0-9 - (max. 30), nicht 'admins'", f"group '{gid}': id only a-z 0-9 - (max 30), not 'admins'"))
        if gid in seen:
            p.append(t(f"Gruppe '{gid}' doppelt", f"group '{gid}' twice"))
        seen.add(gid)
        if not str(g.get("name", "")).strip():
            p.append(t(f"Gruppe '{gid}': Name fehlt", f"group '{gid}': name missing"))
        for k in g.get("apps", []):
            if k not in APPS:
                p.append(f"group '{gid}': unknown app {k}")
            elif not eligible(k):
                p.append(t(f"Gruppe '{gid}': {APPS[k]['name']} ist nur für Admins", f"group '{gid}': {APPS[k]['name']} is admin-only"))
    for u in A.get("users", []):
        for gid in u.get("groups", []):
            if gid not in seen:
                p.append(t(f"{u.get('username')}: Gruppe '{gid}' gibt es nicht", f"{u.get('username')}: group '{gid}' does not exist"))
    if not any(u.get("admin") for u in A.get("users", [])):
        p.append(t("kein Admin angelegt", "no admin user"))
    return p
