# Regression test: runs the whole wizard from a fresh state with scripted answers (logic only, not the rendering).
# Usage:  PYTHONPATH=. python3 tests/wizard_flow.py <lan|cloudflare|proxy> <de|en> <tmp-dir>
#         TEST_GROUPS=custom ...   groups step: add "Kids" (Jellyfin only), delete the suggested media group; a second, non-admin person in Kids + family
#         TEST_OLD=1 ...           migration: an old role-based answers.json (admin/family/media) through portal-setup --edit, saved unchanged
# Added 2026-12-07 after the App-settings step crashed on a fresh run (KeyError right after the user step).
# Drives wizard.run() end to end with scripted answers by replacing the ui functions (tests the logic, not the rendering).
import sys, os, json
os.environ["PORTAL_STACK"] = sys.argv[3]
from kit import ui, wizard, groups
mode, lang = sys.argv[1], sys.argv[2]
CUSTOM, OLD = os.environ.get("TEST_GROUPS") == "custom", os.environ.get("TEST_OLD") == "1"
calls = []
state = {"users": 0, "groups": [], "person": 0}
PEOPLE = [("Anna Test", "anna@smith.example"), ("Ben Test", "ben@smith.example")]
def ask(text, default="", secret=False, validate=None):
    key = text.split("\n")[0][:50]
    if "Domain" in text[:12] or "domain" in text[:20]: v = "smith.example"
    elif "Anzeigename" in text or "Display name" in text: v = PEOPLE[state["person"]][0]
    elif text.strip() == "E-Mail" or "E-Mail-Adresse der Person" in text or "E-mail address of the person" in text: v = PEOPLE[state["person"]][1]
    elif "Benutzername" in text and "OpenVPN" not in text or text.startswith("Username"): v = default
    elif "E-Mail für Let" in text or "E-mail for Let" in text: v = "me@smith.example"
    elif "Name der neuen Gruppe" in text or "Name of the new group" in text: v = "Kids"
    elif secret: v = ""
    else: v = default
    if validate:
        err = validate(v)
        assert not err, (key, v, err)
    calls.append(("ask", key)); return v
def choose(text, options, default=None):
    keys = [k for k, _ in options]
    if ("Zugang" in text or "reachable" in text) and mode in keys: v = mode     # not the Kuma question ("Zugangsdaten")
    elif "Sprache" in text: v = lang
    elif "Zweiter Faktor beim Login" in text or "Second factor at login" in text: v = os.environ.get("TEST_MFA", "required")
    elif "Welche Namen" in text or "Which names" in text: v = os.environ.get("TEST_NAMES", "local")
    elif "Welcher DNS-Dienst" in text or "Which DNS service" in text: v = os.environ.get("TEST_DNS", "pihole")
    elif text.startswith(("Welche Gruppe?", "Which group?")): v = "media"
    else: v = default if default in keys else keys[0]
    calls.append(("choose", text.split("\n")[0][:40], v)); return v
def choose_many(text, options, selected):
    keys = [k for k, _ in options]
    if "Wofür" in text or "What is the portal" in text: v = ["photos", "files", "arr", "net"] + (["music"] if os.environ.get("TEST_MUSIC") else [])
    elif "Mediaserver" in text or "media server(s)" in text: v = [x for x in os.environ.get("TEST_MEDIA", "jellyfin").split(",") if x]
    elif "Kids" in text and ("Apps" in text or "apps" in text): v = ["jellyfin"]
    elif text.startswith(("In welchen Gruppen", "Which groups is")): v = ["kids", "family"] if CUSTOM else list(selected)
    else: v = list(selected) or keys[:0]
    for x in v:
        assert x in keys, (text[:40], x, keys)
    calls.append(("many", text.split("\n")[0][:40], v)); return v
def menu(text, items, default=None):
    keys = [k for k, _ in items]
    if "add" in keys and "edit" in keys:                 # people menu
        want = 2 if CUSTOM else 1
        if state["users"] < want:
            state["person"] = state["users"]; state["users"] += 1; return "add"
        return "done"
    if "add" in keys and "done" in keys:                 # groups menu
        if CUSTOM and not state["groups"]:
            state["groups"].append("add"); return "add"
        if CUSTOM and state["groups"] == ["add"]:
            state["groups"].append("del"); return "del"
        return "done"
    return "save"                                         # summary: save and quit
def yesno(text, default=True):
    if text.startswith(("Ist ", "Is ")) and "admin" in text[:60].lower():
        return state["person"] == 0                        # first person admin, second not
    if text.startswith(("Gruppe \"", "Delete the group")):
        return True
    return default
ui.ask, ui.choose, ui.choose_many, ui.menu, ui.yesno = ask, choose, choose_many, menu, yesno
ui.info = lambda text, title=None: None
class Args: edit = False; answers = None; yes = False
if OLD:      # an answers file written by a kit before user-defined groups
    os.makedirs(sys.argv[3], exist_ok=True)
    old = {"lang": lang, "domain": "smith.example", "portal_host": "portal", "access": "lan", "hosts": {}, "exposure": {}, "mfa": "required",
           "lan_ip": "192.0.2.10", "lan_subnet": "192.0.2.0/24", "apps": ["dashboard", "nextcloud", "immich", "jellyfin", "seerr", "sonarr", "kuma"],
           "users": [{"username": "anna", "name": "Anna", "email": "anna@smith.example", "role": "admin"},
                     {"username": "ben", "name": "Ben", "email": "ben@smith.example", "role": "family"},
                     {"username": "cleo", "name": "Cleo", "email": "cleo@smith.example", "role": "media"}],
           "installed": {"domain": "smith.example", "portal_host": "portal", "access": "lan", "hosts": {}}}
    json.dump(old, open(os.path.join(sys.argv[3], "answers.json"), "w"))
    Args.edit = True
try:
    wizard.run(Args())
except SystemExit as e:
    print("exit", e.code)
A = json.load(open(os.path.join(sys.argv[3], "answers.json")))
print("OK", mode, lang, "domain=", A["domain"], "mfa=", A["mfa"], "media=", [a for a in A["apps"] if a in ("jellyfin","plex")], "apps=", len(A["apps"]),
      "users=", [(u["username"], u["admin"], u["groups"]) for u in A["users"]], "groups=", [(g["id"], g["apps"]) for g in A["groups"]], "opts=", list(A["opts"]))
assert not any("role" in u for u in A["users"]), "role left in the answers"
assert not groups.problems(A, ui.t), groups.problems(A, ui.t)
if OLD:
    u = {x["username"]: x for x in A["users"]}
    assert u["anna"]["admin"] and u["ben"]["groups"] == ["family"] and u["cleo"]["groups"] == ["media"] and not u["cleo"]["admin"], u
    g = {x["id"]: x["apps"] for x in A["groups"]}
    assert g == {"family": ["nextcloud", "immich", "jellyfin", "seerr"], "media": ["jellyfin", "seerr"]}, g
    assert A.get("groups_adopt") is True and A.get("groups_auto") is True
    print("migration ok: roles -> groups family/media (portal-family/portal-media), memberships adopted at the next apply")
    sys.exit(0)
assert "kuma" not in A["apps"] or (A["opts"]["kuma"]["monitors"] == "all" and A["opts"]["kuma"]["notify"] == "none"), "kuma step missing"
print("kuma step ok:", A["opts"].get("kuma"))
ids = [g["id"] for g in A["groups"]]
if CUSTOM:
    kids = next(g for g in A["groups"] if g["id"] == "kids")
    assert ids == ["family", "kids"] and kids["apps"] == ["jellyfin"] and kids["name"] == "Kids", A["groups"]
    ben = A["users"][1]
    assert not ben["admin"] and ben["groups"] == ["kids", "family"], ben
    assert A["groups_auto"] is False
    print("custom groups ok: Kids (Jellyfin only) added, suggested media group deleted, Ben in two groups")
else:
    assert "family" in ids and A["users"][0]["admin"], (ids, A["users"])
    print("suggested groups ok:", ids)
