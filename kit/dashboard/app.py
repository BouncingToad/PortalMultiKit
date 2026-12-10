#!/usr/bin/env python3
"""Portal dashboard: host and app health at a glance (CPU, RAM, disks, uptime; CPU and RAM per container).

Standard library only (runs in a plain python:alpine image, amd64 and arm64). Read-only by design:
  * host values come from /proc (CPU, memory, load, uptime) and statvfs on the mounted data folders;
  * container values come from the Docker API through a read-only socket proxy (list + stats only, never inspect/exec/start).
It serves one HTML page (auto refresh) and the same data as JSON at /api. No login of its own: the portal gate and the home-network
lock in front of it decide who may look.
"""
import html
import http.client
import json
import os
import re
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DOCKER = urllib.parse.urlparse(os.environ.get("DOCKER_URL", "http://dockerproxy:2375"))
INTERVAL = int(os.environ.get("INTERVAL", "10"))
DISKS = [d for d in os.environ.get("DISKS", "").split(",") if d]       # "label=/path,label=/path"
LANG = os.environ.get("LANG_UI", "de")
MANAGER_URL = os.environ.get("MANAGER_URL", "")      # Docker manager (Arcane), when installed: linked from the app list
T = {"de": {"title": "Dashboard", "host": "Server", "cpu": "CPU", "ram": "Arbeitsspeicher", "load": "Last", "uptime": "Laufzeit", "disks": "Speicher",
            "apps": "Apps (Container)", "name": "App", "state": "Zustand", "mem": "RAM", "free": "frei", "of": "von", "updated": "Stand",
            "version": "Version", "manager": "Docker-Verwaltung (Versionen, Updates)", "running": "laufen", "stopped": "gestoppt", "unhealthy": "nicht gesund", "docker_down": "Docker-Daten nicht erreichbar", "days": "Tage"},
     "en": {"title": "Dashboard", "host": "Server", "cpu": "CPU", "ram": "Memory", "load": "Load", "uptime": "Uptime", "disks": "Storage",
            "apps": "Apps (containers)", "name": "App", "state": "State", "mem": "RAM", "free": "free", "of": "of", "updated": "Updated",
            "version": "Version", "manager": "Docker manager (versions, updates)", "running": "running", "stopped": "stopped", "unhealthy": "unhealthy", "docker_down": "Docker data unreachable", "days": "days"}}[LANG if LANG in ("de", "en") else "de"]

state = {"host": {}, "containers": [], "docker_ok": False, "time": 0}
lock = threading.Lock()
_prev_cpu = None


def read(path, default=""):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return default


def host_stats():
    global _prev_cpu
    cur = [int(x) for x in read("/proc/stat").splitlines()[0].split()[1:9]]
    total, idle = sum(cur), cur[3] + cur[4]
    pct = 0.0
    if _prev_cpu:
        dt, di = total - _prev_cpu[0], idle - _prev_cpu[1]
        pct = round(100.0 * (dt - di) / dt, 1) if dt > 0 else 0.0
    _prev_cpu = (total, idle)
    mem = {k: int(v.split()[0]) * 1024 for k, v in (l.split(":", 1) for l in read("/proc/meminfo").splitlines() if ":" in l)}
    used = mem.get("MemTotal", 0) - mem.get("MemAvailable", 0)
    load = read("/proc/loadavg").split()[:3]
    up = float(read("/proc/uptime", "0 0").split()[0])
    disks = []
    for item in DISKS:
        label, _, path = item.partition("=")
        try:
            st = os.statvfs(path)
            tot, free = st.f_blocks * st.f_frsize, st.f_bavail * st.f_frsize
            disks.append({"label": label, "total": tot, "free": free, "used_pct": round(100.0 * (tot - free) / tot, 1) if tot else 0})
        except OSError:
            pass
    return {"cpu_pct": pct, "cpus": os.cpu_count(), "mem_total": mem.get("MemTotal", 0), "mem_used": used,
            "mem_pct": round(100.0 * used / mem["MemTotal"], 1) if mem.get("MemTotal") else 0,
            "swap_total": mem.get("SwapTotal", 0), "swap_used": mem.get("SwapTotal", 0) - mem.get("SwapFree", 0),
            "load": load, "uptime_s": up, "disks": disks}


def docker_get(path, timeout=15):
    conn = http.client.HTTPConnection(DOCKER.hostname, DOCKER.port or 2375, timeout=timeout)
    try:
        conn.request("GET", path)
        r = conn.getresponse()
        body = r.read()
        if r.status != 200:
            raise RuntimeError(f"docker api {path.split('?')[0]} -> {r.status}")
        return json.loads(body)
    finally:
        conn.close()


def container_stat(c):
    out = {"name": (c.get("Names") or ["?"])[0].lstrip("/"), "id": c["Id"][:12], "state": c.get("State", "?"), "status": c.get("Status", ""),
           "image": c.get("Image", ""), "project": (c.get("Labels") or {}).get("com.docker.compose.project", ""),
           "cpu_pct": None, "mem": None, "mem_limit": None}
    if c.get("State") != "running":
        return out
    try:
        s = docker_get(f"/containers/{c['Id']}/stats?stream=false", timeout=20)
        cpu, pre = s.get("cpu_stats", {}), s.get("precpu_stats", {})
        dcpu = cpu.get("cpu_usage", {}).get("total_usage", 0) - pre.get("cpu_usage", {}).get("total_usage", 0)
        dsys = cpu.get("system_cpu_usage", 0) - pre.get("system_cpu_usage", 0)
        n = cpu.get("online_cpus") or len(cpu.get("cpu_usage", {}).get("percpu_usage") or []) or os.cpu_count() or 1
        out["cpu_pct"] = round(100.0 * dcpu / dsys * n, 1) if dsys > 0 and dcpu >= 0 else 0.0
        m = s.get("memory_stats", {})
        cache = m.get("stats", {}).get("inactive_file", m.get("stats", {}).get("cache", 0))
        out["mem"] = max(m.get("usage", 0) - cache, 0)
        lim = m.get("limit", 0)
        out["mem_limit"] = lim if 0 < lim < (1 << 50) else None
    except Exception:
        pass
    return out


def refresh():
    while True:
        try:
            h = host_stats()
            ok, cs = True, []
            try:
                lst = docker_get("/containers/json?all=1")
                results, threads = {}, []

                def work(c):
                    results[c["Id"]] = container_stat(c)
                for c in lst:
                    t = threading.Thread(target=work, args=(c,), daemon=True)
                    t.start()
                    threads.append(t)
                for t in threads:
                    t.join(30)
                cs = sorted(results.values(), key=lambda x: (x["state"] != "running", -(x["mem"] or 0)))
            except Exception:
                ok = False
            with lock:
                state.update({"host": h, "containers": cs, "docker_ok": ok, "time": time.time()})
        except Exception:
            pass
        time.sleep(INTERVAL)


def image_tag(ref):
    """Tag of an image reference (registry/name:tag@digest): what runs, e.g. 4.0.20.3014-ls8. Untagged = latest."""
    last = (ref or "").split("@")[0].rsplit("/", 1)[-1]
    return last.rsplit(":", 1)[1] if ":" in last else ("latest" if last else "")


def hb(n):
    n = float(n or 0)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:.0f} {u}" if u in ("B", "KB") else f"{n:.1f} {u}"
        n /= 1024


def bar(p, warn=75, bad=90):
    p = max(0.0, min(100.0, p or 0.0))
    cls = "bad" if p >= bad else ("warn" if p >= warn else "ok")
    return f'<span class="bar"><i class="{cls}" style="width:{p:.0f}%"></i></span>'


def page():
    with lock:
        h, cs, ok, ts = dict(state["host"]), list(state["containers"]), state["docker_ok"], state["time"]
    e = html.escape
    if not h:
        return "<!doctype html><meta charset=utf-8><meta http-equiv=refresh content=3><body>...</body>"
    run = sum(1 for c in cs if c["state"] == "running")
    bad = sum(1 for c in cs if c["state"] != "running" or "unhealthy" in c["status"])
    days = h["uptime_s"] / 86400
    rows = []
    for c in cs:
        flag = "bad" if (c["state"] != "running" or "unhealthy" in c["status"]) else "ok"
        memtxt = hb(c["mem"]) if c["mem"] is not None else "-"
        rows.append(f'<tr><td><b>{e(c["name"])}</b><small>{e(c["project"])}</small></td><td class="v">{e(image_tag(c["image"]))}</td><td class="{flag}">{e(c["state"])}<small>{e(c["status"])}</small></td>'
                    f'<td class="n">{"-" if c["cpu_pct"] is None else str(c["cpu_pct"]) + " %"}{bar(c["cpu_pct"], 50, 85) if c["cpu_pct"] is not None else ""}</td>'
                    f'<td class="n">{memtxt}</td></tr>')
    disks = "".join(f'<div class="row"><span>{e(d["label"])}</span><span>{hb(d["total"] - d["free"])} {e(T["of"])} {hb(d["total"])} ({hb(d["free"])} {e(T["free"])})</span>{bar(d["used_pct"], 80, 92)}</div>'
                    for d in h["disks"])
    manager = (f'<p><a href="{e(MANAGER_URL)}">{e(T["manager"])}</a></p>' if MANAGER_URL.startswith("https://") else "")
    swap = f' &middot; Swap {hb(h["swap_used"])} / {hb(h["swap_total"])}' if h["swap_total"] else ""
    return f"""<!doctype html><html lang="{LANG}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="{INTERVAL}"><title>{e(T["title"])}</title><style>
:root{{--bg:#f6f7f9;--card:#fff;--fg:#1c2330;--mut:#667085;--line:#e4e7ec;--ok:#1a9d5c;--warn:#d98a00;--bad:#d4372c}}
@media (prefers-color-scheme:dark){{:root{{--bg:#12151b;--card:#1b2029;--fg:#e6e9ef;--mut:#98a2b3;--line:#2b3340}}}}
body{{margin:0;padding:16px;background:var(--bg);color:var(--fg);font:15px/1.45 system-ui,sans-serif}}main{{max-width:980px;margin:0 auto}}
h1{{font-size:20px;margin:0 0 12px}}h2{{font-size:15px;margin:0 0 8px;color:var(--mut);text-transform:uppercase;letter-spacing:.04em}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px;margin-bottom:12px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px}}.big{{font-size:26px;font-weight:600}}.mut{{color:var(--mut)}}
.bar{{display:block;height:7px;background:var(--line);border-radius:4px;overflow:hidden;margin-top:5px}}.bar i{{display:block;height:100%}}
.ok{{color:var(--ok)}}.warn{{color:var(--warn)}}.bad{{color:var(--bad)}}i.ok{{background:var(--ok)}}i.warn{{background:var(--warn)}}i.bad{{background:var(--bad)}}
table{{width:100%;border-collapse:collapse}}th,td{{text-align:left;padding:7px 6px;border-top:1px solid var(--line);vertical-align:top}}th{{color:var(--mut);font-weight:500;border:0}}
td.n,th.n{{text-align:right;white-space:nowrap}}td.v{{font-family:ui-monospace,monospace;font-size:13px;word-break:break-all}}small{{display:block;color:var(--mut);font-size:12px}}.row{{display:grid;grid-template-columns:90px 1fr;gap:2px 10px;margin:6px 0}}.row .bar{{grid-column:1/3}}
@media (max-width:560px){{body{{padding:10px}}small{{display:none}}}}</style></head><body><main>
<h1>{e(T["title"])} <span class="mut" style="font-size:13px;font-weight:400">{e(T["updated"])} {time.strftime("%H:%M:%S", time.localtime(ts))}</span></h1>
<div class="grid"><div class="card"><h2>{e(T["cpu"])}</h2><div class="big">{h["cpu_pct"]} %</div><div class="mut">{h["cpus"]} CPU &middot; {e(T["load"])} {" ".join(h["load"])}</div>{bar(h["cpu_pct"], 60, 85)}</div>
<div class="card"><h2>{e(T["ram"])}</h2><div class="big">{h["mem_pct"]} %</div><div class="mut">{hb(h["mem_used"])} / {hb(h["mem_total"])}{swap}</div>{bar(h["mem_pct"], 75, 90)}</div>
<div class="card"><h2>{e(T["uptime"])}</h2><div class="big">{days:.1f} {e(T["days"])}</div><div class="mut">{run} {e(T["running"])}{(" &middot; <span class='bad'>" + str(bad) + " " + e(T["unhealthy"]) + "</span>") if bad else ""}</div></div></div>
<div class="card"><h2>{e(T["disks"])}</h2>{disks or '<span class="mut">-</span>'}</div>
<div class="card"><h2>{e(T["apps"])}</h2>{manager}{"" if ok else "<p class='bad'>" + e(T["docker_down"]) + "</p>"}
<table><tr><th>{e(T["name"])}</th><th>{e(T["version"])}</th><th>{e(T["state"])}</th><th class="n">CPU</th><th class="n">{e(T["mem"])}</th></tr>{"".join(rows)}</table></div></main></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/healthz":
            body, ctype = b"ok", "text/plain"
        elif path == "/api":
            with lock:
                body, ctype = json.dumps(state).encode(), "application/json"
        elif path == "/":
            body, ctype = page().encode(), "text/html; charset=utf-8"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    threading.Thread(target=refresh, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Handler).serve_forever()
