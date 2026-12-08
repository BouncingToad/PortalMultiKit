# Onboarding/recovery test: uses a one-time link (portal-ctl link / recover) to set a random password and, if the installation requires it,
# enrol a TOTP device. Prints states only. Usage (names must resolve and the root certificate be trusted, as for sso_apps.py):
#   docker run --rm -i -e LINK="<link>" -e SSL_CERT_FILE=/ca.crt -v /opt/portal/ca/bundle.crt:/ca.crt:ro --add-host portal.home.local:<ip> \
#     python:3-alpine python3 - < tests/onboard.py
import base64, hashlib, hmac, http.cookiejar, json, os, secrets, struct, time, urllib.error, urllib.parse, urllib.request

LINK = os.environ["LINK"]
u = urllib.parse.urlparse(LINK)
HOST, SLUG = u.netloc, u.path.rstrip("/").split("/")[-1]
TOKEN = urllib.parse.parse_qs(u.query)["flow_token"][0]
EXEC = f"https://{HOST}/api/v3/flows/executor/{SLUG}/?query=" + urllib.parse.quote(f"flow_token={TOKEN}")
jar = http.cookiejar.CookieJar()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), NoRedirect)


def raw(method, url, data=None, host=HOST):
    h = {"Accept": "application/json", "User-Agent": "portal-kit-sso-test", "Referer": f"https://{host}/"}
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        h["Content-Type"] = "application/json"
        csrf = next((c.value for c in jar if c.name == "authentik_csrf"), None)
        if csrf:
            h["X-authentik-CSRF"] = csrf
    r = urllib.request.Request(url, data=body, headers=h, method=method)
    try:
        resp = op.open(r, timeout=30)
        return resp.status, resp.headers.get("Location", ""), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Location", ""), e.read()


def req(method, url, data=None):
    code, loc, body = raw(method, url, data)
    if code in (301, 302, 303) and loc.startswith("/api/v3/flows/executor/"):
        return req("GET", f"https://{HOST}{loc}")
    try:
        return code, json.loads(body or b"null")
    except ValueError:
        return code, None


def totp(secret):
    key = base64.b32decode(secret.upper() + "=" * (-len(secret) % 8))
    d = hmac.new(key, struct.pack(">Q", int(time.time()) // 30), hashlib.sha1).digest()
    o = d[-1] & 15
    return "%06d" % ((struct.unpack(">I", d[o:o + 4])[0] & 0x7fffffff) % 1000000)


results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


# 1. log in to the portal with the onboarding link (password, and a TOTP device if the installation demands one)
req("GET", LINK)
code, ch = req("GET", EXEC)
pw = secrets.token_urlsafe(18) + "Aa1!"
code, ch = req("POST", EXEC, {"component": "ak-stage-prompt", "password": pw, "password_repeat": pw})
comp = (ch or {}).get("component")
if comp == "ak-stage-authenticator-validate":
    stages = ch.get("configuration_stages") or []
    pick = next((s for s in stages if "totp" in json.dumps(s).lower()), None)
    code, ch = req("POST", EXEC, {"component": "ak-stage-authenticator-validate", "selected_stage": pick["pk"]})
    secret = urllib.parse.parse_qs(urllib.parse.urlparse(ch.get("config_url", "")).query).get("secret", [""])[0]
    code, ch = req("POST", EXEC, {"component": "ak-stage-authenticator-totp", "code": totp(secret)})
    comp = (ch or {}).get("component")
check("portal login through the onboarding link", comp == "xak-flow-redirect", str(comp))
c, j = req("GET", f"https://{HOST}/api/v3/core/users/me/")
check("logged in to the portal", c == 200, f"{c} {(j or {}).get('user', {}).get('username')}")

print("SUMMARY %d/%d passed" % (sum(results), len(results)))
