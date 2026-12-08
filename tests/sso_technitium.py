# End-to-end test of the Technitium <-> Authentik single sign-on, run against a test installation.
# Usage (on the server, with the portal and DNS names resolvable, e.g. via --add-host):
#   docker run --rm -i -e LINK="<onboarding link of a THROWAWAY admin>" -e DNS_HOST=dns.home.local \
#     -e SSL_CERT_FILE=/ca.crt -v /opt/portal/ca/bundle.crt:/ca.crt:ro --add-host portal.home.local:<ip> --add-host dns.home.local:<ip> \
#     python:3-alpine python3 - < tests/sso_technitium.py
# It uses the link to set a random password and (if the installation requires MFA) enrol a TOTP device, then starts the
# Technitium SSO login and follows it through Authentik back to Technitium. Prints states only, never secrets or tokens.
import base64, hashlib, hmac, http.cookiejar, json, os, secrets, struct, time, urllib.error, urllib.parse, urllib.request

LINK = os.environ["LINK"]
DNS_HOST = os.environ["DNS_HOST"]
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

# 2. Technitium starts the OpenID Connect login (this needs its back channel to Authentik: DNS name, certificate trust)
code, loc, _ = raw("GET", f"https://{DNS_HOST}/sso/login", host=DNS_HOST)
check("Technitium redirects to the Authentik authorize endpoint", code == 302 and loc.startswith(f"https://{HOST}/application/o/authorize/"),
      f"{code} {loc.split('?')[0][:70]}")
if "#error=" in loc:
    print("   Technitium error:", urllib.parse.unquote(loc.split("#error=")[1])[:120])

# 3. Authentik authorizes (logged in, implicit consent). Technitium asks for response_mode=form_post, so the answer is a page with an
#    auto-submitting HTML form (action = Technitium's callback, hidden fields code/state); a browser posts it, so does this test.
import html.parser


class FormParser(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.action, self.fields = "", {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form" and a.get("action"):
            self.action = a["action"]
        elif tag == "input" and a.get("name"):
            self.fields[a["name"]] = a.get("value", "")


def authorize(url):
    for attempt in range(4):
        code, loc, body = raw("GET", url)
        if loc.startswith("https://") and "/application/o/authorize" not in loc:
            return loc, None, "redirect"
        if code == 200 and b"<form" in body:                             # form_post answer
            p = FormParser(); p.feed(body.decode(errors="replace"))
            if p.action:
                return p.action, p.fields, "form_post"
        if "/if/flow/" in loc:                                           # the flow has stages: execute it through the flow API, then ask again
            slug, qs = urllib.parse.urlparse(loc).path.rstrip("/").split("/")[-1], urllib.parse.urlparse(loc).query
        else:
            slug, qs = "default-provider-authorization-implicit-consent", urllib.parse.urlparse(url).query
        ec, ej = req("GET", f"https://{HOST}/api/v3/flows/executor/{slug}/?query=" + urllib.parse.quote(qs))
        if (ej or {}).get("component") == "ak-stage-autosubmit":          # the answer for the app: post these fields to its callback (what a browser does)
            return ej["url"], dict(ej.get("attrs") or {}), "form_post"
        if (ej or {}).get("component") == "xak-flow-redirect" and str(ej.get("to", "")).startswith("https://"):
            return ej["to"], None, "redirect"
    return "", None, f"no redirect ({code})"


callback, fields, how = ("", None, "")
if code == 302 and loc.startswith("https://"):
    callback, fields, how = authorize(loc)
    check("Authentik authorizes and returns to Technitium's callback", callback.startswith(f"https://{DNS_HOST}/sso/callback") and "error" not in (fields or {}),
          f"{how} {callback.split('?')[0][:70]} fields={sorted(fields or {})}")
    if "error" in (fields or {}):
        print("   Authentik error:", fields.get("error"), "|", fields.get("error_description", "")[:200])

# 4. Technitium exchanges the code (back channel to Authentik) and signs the user in
if callback.startswith("https://"):
    if fields is not None:
        body = urllib.parse.urlencode(fields).encode()
        r = urllib.request.Request(callback, data=body, method="POST", headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "portal-kit-sso-test"})
        try:
            resp = op.open(r, timeout=30); code, loc3 = resp.status, resp.headers.get("Location", "")
        except urllib.error.HTTPError as e:
            code, loc3 = e.code, e.headers.get("Location", "")
    else:
        code, loc3, _ = raw("GET", callback, host=DNS_HOST)
    frag = loc3.split("#", 1)[1] if "#" in loc3 else ""
    keys = [p.split("=")[0] for p in frag.split("&") if p]
    err = urllib.parse.unquote(frag.split("error=")[1])[:140] if "error=" in frag else ""
    check("Technitium signs the SSO user in (no error in the redirect)", code in (302, 303) and not err, f"{code} fragment keys={keys} {err}")
print("SUMMARY %d/%d passed" % (sum(results), len(results)))
