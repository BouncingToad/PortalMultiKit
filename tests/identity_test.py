# Unit test of the "domain/access/names changed after installation" guard (no system access).  PYTHONPATH=. python3 tests/identity_test.py
import os, sys, tempfile
os.environ["PORTAL_STACK"] = tempfile.mkdtemp()
from kit import ui, wizard
A = {"lang": "en", "domain": "home.local", "portal_host": "portal", "access": "lan", "hosts": {}}
ui.set_lang("en")
res = []
def check(n, ok): res.append(ok); print(("PASS " if ok else "FAIL ") + n)
check("fresh install: no change", wizard.identity_changes(A) == [] and wizard.confirm_identity_change(A, False))
A["installed"] = wizard.identity(A)
check("same values after install: no change", wizard.identity_changes(A) == [])
A["domain"] = "family.example"
check("domain change is detected", wizard.identity_changes(A) == ["domain"])
check("unattended: refused without accept flag", wizard.confirm_identity_change(A, False) is False)
A["accept_identity_change"] = True
check("unattended: allowed with accept flag", wizard.confirm_identity_change(A, False) is True)
asked = {}
ui.yesno = lambda text, default=True: asked.update(text=text, default=default) or False
A.pop("accept_identity_change")
check("interactive: dialog default is No and answer No refuses", wizard.confirm_identity_change(A, True) is False and asked["default"] is False)
check("dialog names passkeys, devices and recover", all(w in asked["text"] for w in ("Passkeys", "recover", "portal-ctl backup")))
A["access"] = "cloudflare"; A["hosts"] = {"nextcloud": "files"}
check("access and sub-name changes are detected too", set(wizard.identity_changes(A)) == {"domain", "access", "hosts"})
print("SUMMARY %d/%d passed" % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
