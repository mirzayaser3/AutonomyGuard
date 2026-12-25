"""Synthetic, read-only business paths for the disposable commerce cluster."""
import json
import os
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROLE = os.getenv("ROLE")
SKU = "Notebook-42"
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def call(url, form=None):
    data = urllib.parse.urlencode(form).encode() if form else None
    with opener.open(url, data, timeout=1.6) as response:
        return json.loads(response.read(16384))


def database():
    import psycopg
    with psycopg.connect(host="postgres", user="shop", dbname="shop",
                         password=os.environ["DB_PASSWORD"], connect_timeout=2,
                         options="-c statement_timeout=1000") as connection:
        row = connection.execute("SELECT item FROM orders WHERE id=42").fetchone()
        if not row or row[0] != SKU:
            raise ValueError()
        return row[0]


def cache():
    import redis
    from redis.backoff import NoBackoff
    from redis.retry import Retry
    client = redis.Redis(host="redis", password=os.environ["CACHE_PASSWORD"],
                         socket_connect_timeout=0.6, socket_timeout=0.6, retry=Retry(NoBackoff(), 0),
                         decode_responses=True)
    try:
        # Seed the synthetic item when the disposable cache starts empty.
        if client.get("item:42") is None:
            client.set("item:42", SKU, nx=True)
        if client.get("item:42") != SKU:
            raise ValueError()
        return SKU
    finally:
        client.close()


def token():
    result = call("http://keycloak:8080/realms/shop/protocol/openid-connect/token",
                  dict(client_id="shop", client_secret=os.environ["CLIENT_SECRET"],
                       grant_type="client_credentials"))
    if not result.get("access_token") or not result.get("expires_in"):
        raise ValueError()
    return "token-issued"


def route(role, path):
    if path == "/health":
        return "healthy"
    if role == "orders" and path == "/history":
        return database()
    if role == "catalogue":
        if path == "/cached":
            return cache()
        if path == "/browse":
            try:
                return cache()
            except Exception:
                return call("http://orders:8080/history")["value"]
    if role == "identity" and path == "/login":
        return token()
    if role == "payments" and path == "/quote":
        return "test-quote"
    if role == "shipping" and path == "/estimate":
        return "two-days"
    if role == "storefront":
        upstream = {
            "/session": "identity:8080/login",
            "/stock": "catalogue:8080/cached",
            "/products": "catalogue:8080/browse",
            "/orders": "orders:8080/history",
            "/payment": "payments:8080/quote",
            "/delivery": "shipping:8080/estimate",
        }
        if path in upstream:
            return call("http://" + upstream[path])["value"]
    raise KeyError()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        try:
            value = route(ROLE, self.path)
            code = 200
        except Exception:
            code, value = 503, "unavailable"
        body = json.dumps({"value": value}).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
