"""Docker API allow-list proxy for the dashboard.

Only GET /containers/json and GET /containers/<id>/stats pass. A general socket proxy with CONTAINERS=1 also serves /containers/<id>/json
(every environment variable: all secrets), /archive (files out of any container) and /logs; this one does not. It listens on the internal
network the dashboard shares with it and nowhere else. Standard library only.
"""
import http.client
import http.server
import re
import socket
import socketserver

SOCK = "/var/run/docker.sock"
ALLOW = re.compile(r"^/(v\d+\.\d+/)?containers/(json(\?all=[01])?|[0-9a-f]{12,64}/stats\?stream=false)$")


class UnixConn(http.client.HTTPConnection):
    def __init__(self):
        super().__init__("localhost", timeout=30)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(30)
        self.sock.connect(SOCK)


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if not ALLOW.match(self.path):
            self.send_error(403, "not allowed")
            return
        c = UnixConn()
        try:
            c.request("GET", self.path)
            r = c.getresponse()
            body = r.read()
        except OSError as e:
            self.send_error(502, str(e)[:80])
            return
        finally:
            c.close()
        self.send_response(r.status)
        self.send_header("Content-Type", r.getheader("Content-Type", "application/json"))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def deny(self):
        self.send_error(405, "read-only")

    do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = deny

    def log_message(self, *a):
        pass


class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


if __name__ == "__main__":
    S(("0.0.0.0", 2375), H).serve_forever()
