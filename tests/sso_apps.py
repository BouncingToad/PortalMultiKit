# End-to-end single sign-on test for the OIDC apps of a test installation: for every app it starts the login in the app, runs it through
# Authentik (logged in with a THROWAWAY admin), returns to the app's callback and checks that the app really knows the user afterwards.
# Usage (on the server; the names must resolve, e.g. with --add-host, and the root certificate must be trusted):
#   docker run --rm -i -e LINK="<onboarding link>" -e DOMAIN=home.local -e APPS=nextcloud,immich,mealie -e USER_EMAIL=anna@home.local \
#     -e SSL_CERT_FILE=/ca.crt -v /opt/portal/ca/bundle.crt:/ca.crt:ro --add-host portal.home.local:<ip> ... python:3-alpine python3 - < tests/sso_apps.py
# Prints states only, never secrets or tokens.
import base64, hashlib, hmac, html.parser, http.cookiejar, json, os, secrets, struct, time, urllib.error, urllib.parse, urllib.request

LINK, DOMAIN = os.environ["LINK"], os.environ["DOMAIN"]
APPS = [a for a in os.environ.get("APPS", "").split(",") if a]
EMAIL = os.environ.get("USER_EMAIL", "")
HOSTS = {"nextcloud": "cloud", "immich": "photos", "mealie": "recipes", "paperless": "docs", "k7": "k7", "arcane": "docker"}
u = urllib.parse.urlparse(LINK)
PORTAL, SLUG = u.netloc, u.path.rstrip("/").split("/")[-1]
TOKEN = urllib.parse.parse_qs(u.query)["flow_token"][0]
EXEC = f"https://{PORTAL}/api/v3/flows/executor/{SLUG}/?query=" + urllib.parse.quote(f"flow_token={TOKEN}")
jar = http.cookiejar.CookieJar()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), NoRedirect)


def raw(method, url, data=None, headers=None, form=None):
    h = {"User-Agent": "portal-kit-sso-test", "Accept": "text/html,application/json"}
    h.update(headers or {})
    body = None
    if form is not None:
        body = urllib.parse.urlencode(form).encode(); h["Content-Type"] = "application/x-www-form-urlencoded"
    elif data is not None:
        body = json.dumps(data).encode(); h["Content-Type"] = "application/json"
        csrf = next((c.value for c in jar if c.name == "authentik_csrf"), None)
        if csrf and urllib.parse.urlparse(url).netloc == PORTAL:
            h["X-authentik-CSRF"] = csrf
    try:
        r = op.open(urllib.request.Request(url, data=body, headers=h, method=method), timeout=40)
        return r.status, r.headers.get("Location", ""), r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Location", ""), e.read()


def jreq(method, url, data=None):
    code, loc, body = raw(method, url, data, {"Accept": "application/json"})
    if code in (301, 302, 303) and loc.startswith("/api/v3/flows/executor/"):
        return jreq("GET", f"https://{PORTAL}{loc}")
    try:
        return code, json.loads(body or b"null")
    except ValueError:
        return code, None


def totp(secret):
    key = base64.b32decode(secret.upper() + "=" * (-len(secret) % 8))
    d = hmac.new(key, struct.pack(">Q", int(time.time()) // 30), hashlib.sha1).digest(); o = d[-1] & 15
    return "%06d" % ((struct.unpack(">I", d[o:o + 4])[0] & 0x7fffffff) % 1000000)


class FormParser(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(); self.action, self.fields = "", {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form" and a.get("action"): self.action = a["action"]
        elif tag == "input" and a.get("name"): self.fields[a["name"]] = a.get("value", "")


results = []


def check(name, ok, detail=""):
    results.append(ok); print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


def authorize(url):
    """Follows an authorize URL through Authentik; returns (callback url, form fields or None, error text)."""
    code = 0
    for attempt in range(4):
        code, loc, body = raw("GET", url)
        if loc.startswith("https://") and "/application/o/authorize" not in loc:
            return loc, None, ""                                        # plain redirect answer (response_mode query)
        if code == 200 and b"<form" in body:                            # form_post answer
            p = FormParser(); p.feed(body.decode(errors="replace"))
            if p.action:
                return p.action, p.fields, p.fields.get("error", "")
        if "/if/flow/" in loc:                                          # the authorization flow has stages: execute it through the flow API
            slug = urllib.parse.urlparse(loc).path.rstrip("/").split("/")[-1]
            qs = urllib.parse.urlparse(loc).query
        else:
            slug, qs = "default-provider-authorization-implicit-consent", urllib.parse.urlparse(url).query
        ec, ej = jreq("GET", f"https://{PORTAL}/api/v3/flows/executor/{slug}/?query=" + urllib.parse.quote(qs))
        if (ej or {}).get("component") == "ak-stage-autosubmit":          # the answer for the app: post these fields to its callback (what a browser does)
            return ej["url"], dict(ej.get("attrs") or {}), (ej.get("attrs") or {}).get("error", "")
        if (ej or {}).get("component") == "xak-flow-redirect" and str(ej.get("to", "")).startswith("https://"):
            return ej["to"], None, ""
    return "", None, f"no redirect ({code})"


def finish(callback, fields):
    """Delivers the authorization answer to the app the way a browser would; follows redirects on the app's host."""
    if fields is not None:
        code, loc, _ = raw("POST", callback, form=fields)
    else:
        code, loc, _ = raw("GET", callback)
    host = urllib.parse.urlparse(callback).netloc
    for _ in range(6):
        if code in (301, 302, 303, 307) and loc:
            nxt = urllib.parse.urljoin(callback, loc)
            if urllib.parse.urlparse(nxt).netloc != host:
                break
            code, loc, _ = raw("GET", nxt)
            callback = nxt
        else:
            break
    return code, loc


# ---- 1. log in to the portal through the onboarding link
jreq("GET", LINK)
code, ch = jreq("GET", EXEC)
pw = secrets.token_urlsafe(18) + "Aa1!"
code, ch = jreq("POST", EXEC, {"component": "ak-stage-prompt", "password": pw, "password_repeat": pw})
comp = (ch or {}).get("component")
if comp == "ak-stage-authenticator-validate":
    stages = ch.get("configuration_stages") or []
    pick = next((s for s in stages if "totp" in json.dumps(s).lower()), None)
    code, ch = jreq("POST", EXEC, {"component": "ak-stage-authenticator-validate", "selected_stage": pick["pk"]})
    secret = urllib.parse.parse_qs(urllib.parse.urlparse(ch.get("config_url", "")).query).get("secret", [""])[0]
    code, ch = jreq("POST", EXEC, {"component": "ak-stage-authenticator-totp", "code": totp(secret)})
    comp = (ch or {}).get("component")
check("portal login through the onboarding link", comp == "xak-flow-redirect", str(comp))

# ---- 2. every app: login start -> Authentik -> callback -> the app knows the user
for app in APPS:
    host = f"{HOSTS[app]}.{DOMAIN}"
    base = f"https://{host}"
    start = ""
    state_info = {}
    try:
        if app == "nextcloud":
            code, loc, _ = raw("GET", f"{base}/apps/user_oidc/login/1"); start = loc
        elif app == "immich":
            code, j = jreq("POST", f"{base}/api/oauth/authorize", {"redirectUri": f"{base}/auth/login"}); start = (j or {}).get("url", "")
        elif app == "mealie":
            code, loc, _ = raw("GET", f"{base}/api/auth/oauth"); start = loc
        elif app == "paperless":
            # allauth shows a "Continue" page first; the browser then posts it (with the CSRF token) to start the login
            import re as _re
            url = f"{base}/accounts/oidc/portal/login/?process=login"
            code, loc, body = raw("GET", url)
            m = _re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', body.decode(errors="replace"))
            code, loc, _ = raw("POST", url, form={"csrfmiddlewaretoken": m.group(1) if m else ""}, headers={"Referer": url})
            start = loc
        elif app == "arcane":
            code, j = jreq("POST", f"{base}/api/oidc/url", {"redirectUri": f"{base}/auth/oidc/callback"}); start = (j or {}).get("authUrl", "")
        elif app == "k7":
            # first run: K7 prints a setup token in its log; /setup offers "Create admin account with Portal" (a form posting provider=oidc)
            code, loc, body = raw("GET", f"{base}/setup")
            import re as _re
            m = _re.search(r'name="__RequestVerificationToken" value="([^"]+)"', body.decode(errors="replace"))
            code, loc, _ = raw("POST", f"{base}/account/performsetupexternallogin",
                               form={"__RequestVerificationToken": m.group(1) if m else "", "Input.SetupToken": os.environ.get("K7_SETUP_TOKEN", ""), "provider": "oidc"})
            start = loc
            for _ in range(3):
                if start and not start.startswith(f"https://{PORTAL}/application/o/authorize"):
                    code, loc, _ = raw("GET", urllib.parse.urljoin(base, start)); start = loc
        check(f"{app}: the app starts the login and sends us to Authentik", start.startswith(f"https://{PORTAL}/application/o/authorize"), start.split("?")[0][:80] or "no redirect")
        if not start.startswith("https://"):
            continue
        callback, fields, err = authorize(start)
        check(f"{app}: Authentik authorizes (no error)", bool(callback) and not err, err or callback.split("?")[0][:80])
        if not callback or err:
            continue
        if app == "immich":
            full = callback if fields is None else callback + "?" + urllib.parse.urlencode(fields)
            code, j = jreq("POST", f"{base}/api/oauth/callback", {"url": full})
            who = (j or {}).get("userEmail", "")
            check(f"{app}: the app signs the user in (matched by e-mail)", code in (200, 201) and who.lower() == EMAIL.lower(), f"{code} {who or (j or {}).get('message', '')}")
        else:
            if app == "arcane":
                q = urllib.parse.parse_qs(urllib.parse.urlparse(callback).query) if fields is None else {k: [v] for k, v in fields.items()}
                code, j = jreq("POST", f"{base}/api/oidc/callback", {"code": q.get("code", [""])[0], "state": q.get("state", [""])[0]})
                tok = (j or {}).get("token", "")
                check(f"{app}: the app signs the user in", code == 200 and bool(tok), f"{code} {(j or {}).get('status', '')}")
                perms = []
                if tok:
                    code, body = raw("GET", f"{base}/api/auth/me", headers={"Authorization": "Bearer " + tok, "Accept": "application/json"})[::2]
                    try: me = json.loads(body); perms = (me.get("data") or me).get("permissionsByEnv", {}).get("global", [])
                    except Exception: pass
                    code2 = raw("GET", f"{base}/api/agents/0/containers?limit=1", headers={"Authorization": "Bearer " + tok, "Accept": "application/json"})[0]
                # a portal admin must become an Arcane admin (role mapping portal-admins -> role_admin), and the container list must work
                check(f"{app}: portal-admins became Arcane admin and can list containers", len(perms) > 100 and code2 == 200, f"{len(perms)} permissions, containers http {code2 if tok else '-'}")
                continue
            code, loc = finish(callback, fields)
            if app == "nextcloud":
                code, loc, body = raw("GET", f"{base}/ocs/v2.php/cloud/user?format=json", headers={"OCS-APIRequest": "true", "Accept": "application/json"})
                who = ""
                try: who = json.loads(body)["ocs"]["data"]["email"] or json.loads(body)["ocs"]["data"]["id"]
                except Exception: pass
                check(f"{app}: the app knows the signed-in user", code == 200 and bool(who), f"{code} {who}")
            elif app == "mealie":
                # Mealie's web page, called back with ?code&state, then asks its API to complete the login (like the real front end)
                q = urllib.parse.parse_qs(urllib.parse.urlparse(callback).query) if fields is None else {k: [v] for k, v in fields.items()}
                code, loc, body = raw("GET", f"{base}/api/auth/oauth/callback?" + urllib.parse.urlencode({k: v[0] for k, v in q.items() if k in ("code", "state")}), headers={"Accept": "application/json"})
                tok = ""
                try: tok = json.loads(body).get("access_token", "")
                except Exception: pass
                hdr = {"Accept": "application/json"}
                if tok: hdr["Authorization"] = "Bearer " + tok
                code, loc, body = raw("GET", f"{base}/api/users/self", headers=hdr)
                who = ""
                try: who = json.loads(body).get("email", "")
                except Exception: pass
                check(f"{app}: the app knows the signed-in user", code == 200 and who.lower() == EMAIL.lower(), f"{code} {who}")
            elif app == "paperless":
                code, loc, body = raw("GET", f"{base}/api/profile/", headers={"Accept": "application/json"})
                who = ""
                try: who = json.loads(body).get("email", "") or json.loads(body).get("username", "")
                except Exception: pass
                check(f"{app}: the app knows the signed-in user", code == 200 and bool(who), f"{code} {who}")
            else:   # k7: no documented 'who am I' endpoint: after the setup flow the start page must no longer send us to /setup or the sign-in page
                code, loc, body = raw("GET", f"{base}/")
                check(f"{app}: setup finished, the app signed the admin in", "setup" not in (loc or "") and "sign-in" not in (loc or "") and code in (200, 302) and "error" not in (loc or ""),
                      f"{code} {(loc or '')[:70]} cookies={sorted({c.name for c in jar if host in c.domain})[:4]}")
    except Exception as e:
        check(f"{app}: test ran without exception", False, repr(e)[:120])
print("SUMMARY %d/%d passed" % (sum(results), len(results)))
