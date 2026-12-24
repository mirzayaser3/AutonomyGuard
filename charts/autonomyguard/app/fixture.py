"""Optional disposable Kubernetes lab. Access to the origin is a fresh HTTP connection per request."""

import http.client
import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        state = self.server
        status = 200
        if self.path == "/live":
            pass
        elif state.origin and self.path in ("/witness", "/fresh", "/cached"):
            with state.guard:
                use_cache = self.path == "/cached" and time.monotonic() < state.until
            if not use_cache:
                conn = http.client.HTTPConnection(
                    state.origin, state.origin_port, timeout=0.55
                )
                try:
                    conn.request("GET", "/value")
                    res = conn.getresponse()
                    if res.status != 200 or res.read() != b"available":
                        status = 502
                    elif self.path == "/cached":
                        with state.guard:
                            state.until = time.monotonic() + state.ttl
                except (OSError, http.client.HTTPException):
                    status = 503
                finally:
                    conn.close()
        elif state.origin or self.path != "/value":
            status = 404
        data = b"available" if status == 200 else b"unavailable"
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)


def service(host, port, origin, origin_port=8080, ttl=9):
    srv = ThreadingHTTPServer((host, port), Handler)
    srv.origin = origin
    srv.origin_port = origin_port
    srv.ttl = ttl
    srv.until = 0
    srv.guard = threading.Lock()
    return srv


if __name__ == "__main__":
    name = os.getenv("FIXTURE_ORIGIN")
    host = socket.gethostbyname(name) if name else None
    service("0.0.0.0", 8080, host).serve_forever()
