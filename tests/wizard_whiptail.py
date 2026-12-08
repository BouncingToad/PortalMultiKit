# Drives the REAL wizard in dialog (whiptail) mode through a pseudo terminal, like a person pressing keys, from a fresh state to the
# summary, where it chooses "Save and quit". A terminal emulator (pyte) reads the real screen, so the keys depend on what is shown.
# Then it checks the saved answers. Needs: python3-pexpect, python3-pyte, whiptail.
# Usage:  sudo python3 tests/wizard_whiptail.py [en|de]      (writes only to a temporary stack folder)
import json, os, re, shutil, sys, tempfile, time
import pexpect
import pyte

LANG = sys.argv[1] if len(sys.argv) > 1 else "en"
STACK = tempfile.mkdtemp(prefix="wz-")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENTER, DOWN, SPACE = "\r", "\x1b[B", " "
en = LANG == "en"
COLS, ROWS = 100, 40


def T(de, en_):
    return en_ if en else de


env = dict(os.environ, PORTAL_STACK=STACK, TERM="xterm", LINES=str(ROWS), COLUMNS=str(COLS), PYTHONDONTWRITEBYTECODE="1")
child = pexpect.spawn(sys.executable, ["-m", "kit"], cwd=ROOT, env=env, dimensions=(ROWS, COLS), timeout=5)
screen = pyte.Screen(COLS, ROWS)
stream = pyte.ByteStream(screen)


def pump(wait=0.8):
    """Feeds everything the program has printed into the emulator; returns the visible screen as text."""
    end = time.time() + wait
    while time.time() < end:
        try:
            stream.feed(child.read_nonblocking(65536, timeout=0.15))
            end = max(end, time.time() + 0.25)
        except pexpect.TIMEOUT:
            pass
        except pexpect.EOF:
            break
    return "\n".join(l.rstrip() for l in screen.display)


def title(text):
    m = re.search(r"┤ (Portal Setup[^├]*?) ├", text)
    return m.group(1).strip() if m else ""


# (regex on the visible screen, keys, label); first match wins; anything else: Enter (= accept the default)
RULES = [
    (r"To close: Tab, then Enter|Zum Schließen: Tab, dann Enter", ["\t", ENTER], "long text: Tab moves to OK"),
    (r"Sprache / Language", [DOWN, SPACE, ENTER] if en else [ENTER], "language"),
    (T(r"Wofür soll das Portal", r"What is the portal for"), [SPACE, DOWN, SPACE, DOWN, DOWN, DOWN, DOWN, SPACE, DOWN, DOWN, DOWN, SPACE, ENTER], "use cases: photos, files, arr, net"),
    (T(r"Anzeigename", r"Display name"), list("Anna Test") + [ENTER], "display name"),
    (T(r"E-Mail-Adresse der Person", r"E-mail address of the person"), list("anna@home.local") + [ENTER], "e-mail"),
]
SUMMARY = T(r"Zusammenfassung", r"Summary")

seen, last, stuck = [], "", 0
t0 = time.time()
done = False
for step in range(900):
    text = pump()
    ttl = title(text)
    if ttl and ttl != last:
        print(f"  [{time.time() - t0:5.0f}s] {ttl}", flush=True)
        seen.append(ttl)
    stuck = stuck + 1 if text == last else 0
    last = text if not ttl else text
    if not child.isalive():
        break
    if re.search(SUMMARY, ttl or "") and re.search(r">> (Install|Installieren)", text):
        for k in [DOWN] * 11 + [ENTER]:          # Install + 10 sections, then "Save and quit"
            child.send(k); pump(0.3)
        done = True
        pump(2)
        break
    for pat, keys, label in RULES:
        if re.search(pat, text):
            for k in keys:
                child.send(k); pump(0.25)
            break
    else:
        child.send(ENTER)
    if stuck > 8:
        print("STUCK on screen:\n" + text[-1800:])
        break
try:
    child.expect(pexpect.EOF, timeout=10)
except Exception:
    pass
child.close()
steps = []
for s in seen:
    m = re.match(r"Portal Setup - (?:Schritt|Step) (\d+)/(\d+)", s)
    if m:
        steps.append(int(m.group(1)))
print("exit status:", child.exitstatus, "| step numbers seen:", sorted(set(steps)))
path = os.path.join(STACK, "answers.json")
ok = os.path.exists(path)
print(("PASS " if ok else "FAIL ") + "the wizard saved the answers from the summary")
if ok:
    A = json.load(open(path))
    checks = {"language": A["lang"] == LANG, "domain is home.local (recommended local name)": A["domain"] == "home.local", "MFA required by default": A.get("mfa") == "required",
              "admin user created": any(u.get("admin") and u["username"] == "anna" for u in A["users"]),
              "suggested groups kept (Enter = Done)": [g["id"] for g in A.get("groups", [])][:1] == ["family"] and not any("role" in u for u in A["users"]),
              "dashboard and kuma added automatically": "dashboard" in A["apps"] and "kuma" in A["apps"], "a media server chosen": any(a in A["apps"] for a in ("jellyfin", "plex", "k7")),
              "a DNS service chosen": any(a in A["apps"] for a in ("pihole", "technitium")), "arr apps selected": all(a in A["apps"] for a in ("sonarr", "radarr", "prowlarr")),
              "all 11 steps were shown": sorted(set(steps)) == list(range(1, 12))}
    for k, v in checks.items():
        print(("PASS " if v else "FAIL ") + k)
    print("   apps:", ", ".join(A["apps"]))
shutil.rmtree(STACK, ignore_errors=True)
