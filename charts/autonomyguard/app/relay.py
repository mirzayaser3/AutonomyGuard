"""One fixed read-only dependency. No forwarded credentials or administrative endpoints."""

import http.client
import ipaddress
import re
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit


class PublicConnection(http.client.HTTPSConnection):
    """Connect to the exact public address validated here. Keep normal TLS/SNI checks."""

    def connect(self):
        for family, kind, proto, _, addr in socket.getaddrinfo(
            self.host, self.port, type=socket.SOCK_STREAM
        ):
            ip = ipaddress.ip_address(addr[0])
            if (
                not ip.is_global
                or ip.is_multicast
                or ip.is_reserved
                or getattr(ip, "ipv4_mapped", None)
            ):
                continue
            with socket.socket(family, kind, proto) as sock:
                sock.settimeout(self.timeout)
                try:
                    sock.connect(addr)
                except OSError:
                    continue
                self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
                return
        raise OSError("No reachable public address")


class Relay:
    def __init__(self, url, local_origin=""):
        self.url = urlsplit(url)
        u = self.url
        self.local = bool(local_origin and local_origin == url)
        if (
            not u.hostname
            or not re.fullmatch(r"[a-z0-9][a-z0-9.-]*[a-z0-9]", u.hostname)
            or u.username is not None
            or u.query
            or u.fragment
            or "?" in url
            or "#" in url
            or not re.fullmatch(r"/[A-Za-z0-9/_.~-]*", u.path or "/")
            or len(url) > 512
            or any(ord(x) <= 32 or ord(x) >= 127 for x in url)
            or (
                not self.local
                and (
                    u.scheme != "https"
                    or u.port not in (443, None)
                    or "." not in u.hostname
                )
            )
        ):
            raise ValueError("Use a fixed HTTPS origin on port 443 with a plain path")
        self.lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(8)
        self.until = 0
        self.success = 0
        self.blocked = 0
        self.errors = 0

    def isolate(self, duration):
        if not 1 <= duration <= 300:
            raise ValueError("relay duration outside 1–300s")
        with self.lock:
            self.until = time.monotonic() + duration + 10
            return self.blocked

    def restore(self):
        with self.lock:
            self.until = 0
            return self.success

    def stats(self):
        with self.lock:
            return dict(
                upstream=self.url.hostname,
                active=time.monotonic() < self.until,
                success=self.success,
                blocked=self.blocked,
                errors=self.errors,
            )

    def serve(self):
        with self.lock:
            if time.monotonic() < self.until:
                self.blocked += 1
                return 503, b"planned outage"
        if not self.slots.acquire(False):
            return 429, b"busy"
        conn = None
        try:
            u = self.url
            conn = (http.client.HTTPConnection if self.local else PublicConnection)(
                u.hostname, u.port, timeout=2
            )
            conn.request(
                "GET",
                u.path or "/",
                headers={"Connection": "close", "Accept-Encoding": "identity"},
            )
            reply = conn.getresponse()
            body = reply.read(65537)
            if (
                reply.status != 200
                or len(body) > 65536
                or reply.getheader("Content-Encoding", "identity") != "identity"
            ):
                raise ValueError("invalid upstream response")
            with self.lock:
                self.success += 1
            return 200, body
        except (OSError, ValueError, http.client.HTTPException):
            with self.lock:
                self.errors += 1
            return 502, b"origin unavailable"
        finally:
            if conn:
                conn.close()
            self.slots.release()

    def start(self, bind):
        relay = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def setup(self):
                super().setup()
                self.connection.settimeout(4)

            def do_GET(self):
                if self.path != "/value":
                    self.send_error(404)
                    return
                status, body = relay.serve()
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Content-Type", "text/plain")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)

        service = ThreadingHTTPServer((bind, 8091), Handler)
        threading.Thread(target=service.serve_forever, daemon=True).start()
        return service
