"""Small single-writer inventory console. No Kubernetes client or credentials here."""
import hashlib
import hmac
import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).parent
MAX_BYTES = 64 * 1024 * 1024
MAX_ROWS = 500000
DNS = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
KINDS = ("Deployment", "StatefulSet", "DaemonSet", "Service")
STATES = ("ready", "degraded", "unknown")
ASSETS = {"/": ("index.html", "text/html"), "/console.css": ("console.css", "text/css"),
          "/console.js": ("console.js", "text/javascript")}


def check(condition):
    if not condition:
        raise ValueError("Invalid snapshot or settings")


def safe(value, pattern):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def validate(data):
    check(isinstance(data, dict) and set(data) == {"version", "started", "sites"})
    check(data["version"] == 1 and type(data["started"]) is int and
          0 < data["started"] <= time.time() + 30)
    sites = data["sites"]
    check(isinstance(sites, list) and 1 <= len(sites) <= 2000)
    seen, names, count = set(), set(), 0
    for s in sites:
        check(isinstance(s, dict) and set(s) == {"id", "name", "at", "rows", "error"})
        check(safe(s["id"], r"[a-f0-9]{32}") and s["id"] not in seen)
        seen.add(s["id"])
        check(safe(s["name"], r"[^\x00-\x1f\x7f]{1,512}") and
              type(s["at"]) is int and data["started"] <= s["at"] <= time.time() + 30)
        check(s["name"] not in names)
        names.add(s["name"])
        rows = s["rows"]
        check(isinstance(rows, list) and len(rows) <= 10000 and
              s["error"] in ("", "unavailable", "changed", "too large") and not (s["error"] and rows))
        count += len(rows)
        check(count <= MAX_ROWS)
        keys, identities = set(), set()
        for row in rows:
            check(isinstance(row, list) and len(row) == 5)
            ns, kind, name, uid, state = row
            check(safe(ns, DNS) and kind in KINDS and safe(name, r"[a-z0-9][a-z0-9.-]{0,252}")
                  and safe(uid, r"[a-f0-9]{32}") and state in STATES)
            key = (ns, kind, name)
            check(key not in keys and uid not in identities)
            identities.add(uid)
            keys.add(key)


class Store:
    def __init__(self, path=None):
        self.path = path
        self.lock = threading.Lock()
        self.upload = threading.Lock()
        self.started = 0
        self.raw = b'{"version":1,"started":0,"sites":[]}'
        if path and path.exists():
            raw = path.read_bytes()
            check(len(raw) <= MAX_BYTES)
            doc = json.loads(raw)
            validate(doc)
            self.started, self.raw = doc["started"], raw
        self.tag = self.etag()

    def etag(self):
        return '"' + hashlib.sha256(self.raw).hexdigest() + '"'

    def replace(self, raw):
        check(len(raw) <= MAX_BYTES)
        doc = json.loads(raw)
        validate(doc)
        with self.lock:
            check(doc["started"] > self.started)
            if self.path:
                temp = self.path.with_suffix(".tmp")
                temp.write_bytes(raw)
                temp.replace(self.path)
            self.raw, self.started = raw, doc["started"]
            self.tag = self.etag()


class HTTP(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32

    def __init__(self, address, store, viewer, publisher, stale):
        check(all(safe(k, r"[a-zA-Z0-9_-]{32,128}") for k in (viewer, publisher)))
        check(viewer != publisher and 30 <= stale <= 86400)
        self.store, self.viewer, self.publisher, self.stale = store, viewer, publisher, stale
        self.slots = threading.BoundedSemaphore(24)
        super().__init__(address, Handler)

    def process_request(self, request, address):
        if not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        request.settimeout(45)
        super().process_request(request, address)

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send(self, code, body=b"", mime="text/plain", headers=None):
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; "
                         "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        for k, v in (headers or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def authorized(self, key):
        auth = self.headers.get("Authorization", "")
        return auth.isascii() and hmac.compare_digest(auth, "Bearer " + key)

    def do_GET(self):
        if self.path == "/readyz":
            return self.send(200, b"ok")
        if self.path in ASSETS:
            name, mime = ASSETS[self.path]
            return self.send(200, (ROOT / name).read_bytes(), mime)
        if self.path != "/api/inventory":
            return self.send(404)
        if not self.authorized(self.server.viewer):
            return self.send(401)
        store = self.server.store
        with store.lock:
            raw, tag = store.raw, store.tag
        headers = {"ETag": tag, "X-Expiry": self.server.stale, "X-Now": int(time.time())}
        if self.headers.get("If-None-Match") == tag:
            return self.send(304, headers=headers)
        self.send(200, raw, "application/json", headers)

    def do_POST(self):
        if self.path != "/api/inventory":
            return self.send(404)
        if not self.authorized(self.server.publisher):
            return self.send(401)
        if self.headers.get("Content-Type") != "application/json" or "Transfer-Encoding" in self.headers:
            return self.send(415)
        size = self.headers.get("Content-Length", "")
        if not safe(size, r"[0-9]{1,9}") or not 0 < int(size) <= MAX_BYTES:
            return self.send(413)
        store = self.server.store
        if not store.upload.acquire(False):
            return self.send(429)
        try:
            raw = self.rfile.read(int(size))
            check(len(raw) == int(size))
            store.replace(raw)
        except (ValueError, RecursionError, TypeError):
            return self.send(400)
        except OSError:
            return self.send(503)
        finally:
            store.upload.release()
        self.send(204)


if __name__ == "__main__":
    os.umask(0o077)
    keys = Path("/keys")
    HTTP(("0.0.0.0", 8080), Store(Path("/data/inventory.json")),
         (keys / "viewer").read_text().strip(), (keys / "publisher").read_text().strip(),
         int(os.environ.get("STALE_SECONDS", "300"))).serve_forever()
