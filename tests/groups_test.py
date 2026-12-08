# Unit + render-only test of user-defined groups (kit/groups.py, the 10-groups/30-apps/40-gate blueprints). No system access, no Docker.
# Usage:  PYTHONPATH=. python3 tests/groups_test.py
import copy, json, os, re, sys, tempfile
os.environ["PORTAL_STACK"] = tempfile.mkdtemp()
from kit import groups, render, ui, wizard
ui.set_lang("en")
res = []
def check(n, ok, extra=""):
    res.append(bool(ok)); print(("PASS " if ok else "FAIL ") + n + (f"   ({extra})" if extra and not ok else ""))

BASE = {"lang": "de", "domain": "home.example", "portal_host": "portal", "access": "lan", "hosts": {}, "exposure": {}, "mfa": "required",
        "lan_ip": "192.0.2.10", "lan_subnet": "192.0.2.0/24", "tz": "Etc/UTC", "arch": "amd64", "ram": 16000, "opts": {},
        "paths": {"appdata": "/x/appdata", "files": "/x/files", "data": "/x/data", "backup": "/x/backup"},
        "backup": {"enabled": True, "keep_days": 14, "time": "03:30"},
        "apps": ["dashboard", "nextcloud", "immich", "mealie", "paperless", "jellyfin", "seerr", "sonarr", "prowlarr", "qbittorrent", "kuma", "dozzle"]}

# ---- 1. old role-based answers keep everyone's access
old = dict(copy.deepcopy(BASE), users=[{"username": "anna", "name": "Anna", "email": "anna@example.org", "role": "admin"},
                                       {"username": "ben", "name": "Ben", "email": "ben@example.org", "role": "family"},
                                       {"username": "cleo", "name": "Cleo", "email": "cleo@example.org", "role": "media"}])
A = groups.normalize(copy.deepcopy(old))
ids = {g["id"]: g for g in A["groups"]}
check("migration: groups family + media created with the old Authentik names", set(ids) == {"family", "media"}
      and groups.ak_name("family") == "portal-family" and groups.ak_name("media") == "portal-media")
check("migration: family has the everyday apps, media only Seerr + media server",
      ids["family"]["apps"] == ["nextcloud", "immich", "paperless", "mealie", "jellyfin", "seerr"] and ids["media"]["apps"] == ["jellyfin", "seerr"], ids)
u = {x["username"]: x for x in A["users"]}
check("migration: role admin -> admin flag; family/media -> group", u["anna"]["admin"] and u["anna"]["groups"] == []
      and not u["ben"]["admin"] and u["ben"]["groups"] == ["family"] and u["cleo"]["groups"] == ["media"])
check("migration: no 'role' left, adoption of live memberships requested", not any("role" in x for x in A["users"]) and A.get("groups_adopt") is True)
old_bind = {"nextcloud": ["portal-admins", "portal-family"], "jellyfin": ["portal-admins", "portal-family", "portal-media"],
            "seerr": ["portal-admins", "portal-family", "portal-media"], "sonarr": ["portal-admins"], "kuma": ["portal-admins"]}
B = groups.bindings(A)
check("migration: app bindings identical to the old role kit", all(B[k] == v for k, v in old_bind.items()), B)
same = [(k, groups.has_access(A, x, k)) for x in A["users"] for k in A["apps"]]
check("migration: idempotent (normalize twice = once)", groups.normalize(copy.deepcopy(A)) == A)
check("migration: access per person as before", [k for k in A["apps"] if groups.has_access(A, u["cleo"], k)] == ["jellyfin", "seerr"]
      and groups.has_access(A, u["ben"], "immich") and not groups.has_access(A, u["ben"], "sonarr") and groups.has_access(A, u["anna"], "qbittorrent"))
changed = groups.adopt(A, {"cleo": ["portal-family", "portal-media"], "ben": ["portal-family"]})
check("adopt: a membership someone already had in Authentik is kept (cleo also in family)", u["cleo"]["groups"] == ["media", "family"]
      and changed == ["cleo: family"] and "groups_adopt" not in A)
A["apps"].append("k7")
groups.normalize(A)
fam = {g["id"]: g for g in A["groups"]}
check("untouched suggestions follow the app selection (k7 added to family and media)", "k7" in fam["family"]["apps"] and "k7" in fam["media"]["apps"])

# ---- 1b. review findings: suggested groups are never dropped; bad shapes do not crash
L = groups.normalize(copy.deepcopy(old)); groups.adopt(L, {})
L["apps"] = [k for k in L["apps"] if k not in ("jellyfin", "seerr", "k7")]
groups.normalize(L)
check("an untouched suggested group whose apps were all deselected is kept (empty), not dropped", [g["id"] for g in L["groups"]] == ["family", "media"]
      and next(g for g in L["groups"] if g["id"] == "media")["apps"] == [])
for badv in ("x", ["x"], 5):
    try:
        P = groups.problems(groups.normalize(dict(copy.deepcopy(BASE), groups=badv, users=[])), ui.t)
        check(f"groups={badv!r}: reported, no crash", any("groups" in p or "format" in p for p in P), P)
    except Exception as e:
        check(f"groups={badv!r}: reported, no crash", False, repr(e))
M = groups.normalize(copy.deepcopy(old))
M["groups_adopt_skip"] = ["cleo"]
groups.adopt(M, {"cleo": ["portal-family", "portal-media"], "ben": ["portal-family", "portal-media"]})
um = {x["username"]: x for x in M["users"]}
check("adopt skips people changed in the wizard during the migration", um["cleo"]["groups"] == ["media"] and um["ben"]["groups"] == ["family", "media"]
      and "groups_adopt_skip" not in M)

# ---- 2. ids, validation
check("slug: umlauts, spaces, case", groups.slug("Große Kinder & Freunde") == "grosse-kinder-freunde" and groups.slug("Médias") == "medias")
check("new_id: unique and never 'admins'", groups.new_id("Admins", set()) == "admins-2" and groups.new_id("Familie", {"familie"}) == "familie-2")
bad = dict(copy.deepcopy(BASE), groups=[{"id": "admins", "name": "X", "apps": []}, {"id": "a", "name": "", "apps": ["sonarr", "nope"]},
                                         {"id": "a", "name": "Y", "apps": []}],
           users=[{"username": "x", "name": "X", "email": "x@example.org", "admin": False, "groups": ["ghost"]}])
P = groups.problems(groups.normalize(bad), ui.t)
for word in ("not 'admins'", "twice", "name missing", "admin-only", "unknown app nope", "'ghost' does not exist", "no admin user"):
    check(f"validation catches: {word}", any(word in p for p in P), P)

# ---- 3. custom groups: the documented unattended shape, rendered (render-only, blueprints)
C = json.load(open(os.path.join(os.path.dirname(__file__), "answers-groups-example.json")))
C = {**copy.deepcopy(BASE), **C}
groups.normalize(C)
check("example answers validate", groups.problems(C, ui.t) == [] and wizard.validate(C) == [], groups.problems(C, ui.t) or wizard.validate(C))
out = tempfile.mkdtemp()
render.blueprints(C, render.Ctx(C, out, (1000, 1000)), out)
g10 = open(os.path.join(out, "10-groups.yaml")).read()
apps = open(os.path.join(out, "30-apps.yaml")).read() + open(os.path.join(out, "40-gate.yaml")).read()
check("blueprint: one Authentik group per custom group (marked portal_kit) + portal-admins (no attributes: not overwritten)",
      all(f"name: portal-{x}" in g10 for x in ("admins", "kids", "friends", "household")) and g10.count("portal_kit: true") == 3
      and "portal-family" not in g10)
check("blueprint: display name kept as attribute", 'portal_name: "Friends & neighbours"' in g10)
def bound(app, text):
    m = re.findall(r"target: !KeyOf app-%s\n      group: !Find \[authentik_core.group, \[name, ([\w-]+)\]\]" % re.escape(app), text)
    return m
check("binding: Jellyfin -> admins, kids, friends", bound("jellyfin", apps) == ["portal-admins", "portal-kids", "portal-friends"], bound("jellyfin", apps))
check("binding: Immich -> admins, household only", bound("immich", apps) == ["portal-admins", "portal-household"], bound("immich", apps))
check("binding: Sonarr (admin-only) -> admins only", bound("sonarr", apps) == ["portal-admins"], bound("sonarr", apps))
check("binding: Mealie in no group -> admins only", bound("mealie", apps) == ["portal-admins"], bound("mealie", apps))
check("binding: order is an attribute, not an identifier (no duplicates when groups change)",
      "    attrs:\n      order: 10" in apps and not re.search(r"group: !Find \[authentik_core.group, \[name, [\w-]+\]\]\n      order:", apps))
uc = {x["username"]: x for x in C["users"]}
check("person in two groups sees both groups' apps", [k for k in C["apps"] if groups.has_access(C, uc["mia"], k)] == ["nextcloud", "immich", "paperless", "jellyfin", "seerr"])
check("Immich account pre-creation follows access, not the role", [x["username"] for x in C["users"] if groups.has_access(C, x, "immich")] == ["anna", "mia"])
check("Authentik groups per person", groups.user_groups(uc["anna"]) == ["portal-admins"] and groups.user_groups(uc["mia"]) == ["portal-kids", "portal-household"])
S = wizard.summary(C)
check("summary lists groups and people", "Kids" in S and "mia (Kids, Household)" in S and "Mealie" in S, S)
# ---- 4. unattended file with own groups over saved answers that still have the untouched suggestions
saved = groups.normalize(dict(copy.deepcopy(BASE), lang="en", users=[{"username": "anna", "name": "Anna", "email": "anna@example.org", "admin": True}]))
assert saved["groups_auto"] is True
json.dump(saved, open(wizard.ANSWERS, "w"))
f = os.path.join(os.environ["PORTAL_STACK"], "in.json")
json.dump(json.load(open(os.path.join(os.path.dirname(__file__), "answers-groups-example.json"))), open(f, "w"))
class Args: edit = False; answers = f; yes = True
wizard.run(Args())
R = json.load(open(wizard.ANSWERS))
check("unattended groups win over saved suggestions (portal-setup --answers --yes)", [g["id"] for g in R["groups"]] == ["kids", "friends", "household"]
      and R["groups_auto"] is False, [g["id"] for g in R["groups"]])
print("SUMMARY %d/%d passed" % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
