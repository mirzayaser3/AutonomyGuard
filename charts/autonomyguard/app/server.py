"""AutonomyGuard HTTP service and single-writer run journal. Python standard library only."""

import hmac
import json
import os
import re
import secrets
import signal
import sqlite3
import sys
import threading
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import engine
import continuity
import guide
import insights
import reporting
import resources
from relay import Relay

ROOT = Path(__file__).resolve().parent
VERSION = "1.1.0-rc.1"


def load_secret(folder, name):
    path = folder / name
    if not path.exists() and not os.getenv("AG_SECRET_DIR"):
        with os.fdopen(
            os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w"
        ) as f:
            f.write(secrets.token_hex(32))
    value = path.read_bytes().strip()
    if not 32 <= len(value) <= 256 or any(n < 33 or n > 126 for n in value):
        raise ValueError(
            f"{name} must contain 32–256 printable ASCII characters without spaces"
        )
    return value


def guided_scope(run):
    context = run.get("guide")
    if context and context["kind"] != "Scenario":
        return tuple(
            context.get(k)
            for k in (
                "kind",
                "namespace",
                "application",
                "dependencyKind",
                "dependency",
            )
        )
    return None


def compare(current, previous):
    rows = []
    if previous is None:
        return rows
    for new, old in zip(current["results"], previous["results"]):
        a, b = new["firstFailure"], old["firstFailure"]
        if old["outcome"] == "pass" and new["outcome"] == "fail":
            kind = "regression"
        elif new["outcome"] == "pass" and old["outcome"] == "fail":
            kind = "improvement"
        elif a is not None and b is not None and a + current["profile"]["interval"] < b:
            kind = "earlier"
        elif a is not None and b is not None and b + current["profile"]["interval"] < a:
            kind = "later"
        elif "unknown" in (old["outcome"], new["outcome"]):
            kind = "unknown"
        else:
            kind = "unchanged"
        rows.append(
            {
                "name": new["name"],
                "change": kind,
                "previousFailure": b,
                "currentFailure": a,
                "previousHealthy": old.get("lastHealthy"),
                "currentHealthy": new.get("lastHealthy"),
                "previous": old["outcome"],
                "current": new["outcome"],
            }
        )
    return rows


class Journal:
    def __init__(self, home, profiles, scope=None, relay=None):
        home.mkdir(parents=True, exist_ok=True)
        keys = Path(os.environ.get("AG_SECRET_DIR", home))
        self.token = load_secret(keys, "access-token")
        self.key = load_secret(keys, "evidence.key")
        if self.token == self.key:
            raise ValueError("use independent keys")
        self.roles = {"operator": self.token}
        for role in ("viewer", "metrics"):
            path = keys / (role + "-token")
            if path.exists() or not os.getenv("AG_SECRET_DIR"):
                self.roles[role] = load_secret(keys, path.name)
        if len(set(self.roles.values()) | {self.key}) != len(self.roles) + 1:
            raise ValueError("Access tokens and signing key must be distinct")
        self.profiles = {p["id"]: p for p in profiles}
        self.catalog = resources.Catalog(scope, os.getenv("AG_CATALOG", ""))
        self.scope = ",".join(self.catalog.scopes) or None
        self.relay = relay
        self.discovery = insights.Discovery(
            os.getenv("AG_PROMETHEUS", ""), os.getenv("AG_SOURCE_NAMESPACE", "")
        )
        identity = home / "installation-id"
        if not identity.exists():
            identity.write_text(secrets.token_hex(16))
        self.installation = identity.read_text().strip()
        self.cluster = os.getenv("AG_CLUSTER") or "site-" + self.installation[:8]
        if len(self.profiles) != len(profiles):
            raise ValueError("duplicate profile")
        if ("relay-outage" in self.profiles) != bool(relay):
            raise ValueError("relay profile and configuration must agree")
        if relay:
            self.profiles["relay-outage"]["origin"] = relay.url.geturl()
        self.planner = guide.Planner(self, json.loads(os.getenv("AG_GUIDES", "[]")))
        self.lock = threading.RLock()
        self.db = sqlite3.connect(home / "journal.sqlite", check_same_thread=False)
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS activity(at TEXT,role TEXT,action TEXT,run TEXT);
        CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, summary TEXT NOT NULL, mac TEXT);
        CREATE TABLE IF NOT EXISTS samples(id TEXT REFERENCES runs(id) ON DELETE CASCADE, point TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS byrun ON samples(id);
        """)
        self.active = None
        self.worker = None
        self.stopping = False
        self.keep = max(2, min(500, int(os.getenv("AG_KEEP", "50"))))
        for (raw,) in self.db.execute(
            "SELECT summary FROM runs WHERE mac IS NULL"
        ).fetchall():
            r = json.loads(raw)
            points = self.points(r["id"])
            r.update(
                phase="interrupted",
                status="unknown",
                ended=engine.now(),
                message="Service restarted during collection. Check external isolation.",
                samples=points,
                results=engine.summarize(r["profile"], points),
            )
            self.save(r, len(points), interrupted=True)

    def audit(self, role, action, rid):
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO activity VALUES (?,?,?,?)",
                (engine.now(), role, action, rid),
            )
            self.db.execute(
                "DELETE FROM activity WHERE rowid <= (SELECT max(rowid) FROM activity)-1000"
            )

    def events(self):
        with self.lock:
            return [
                dict(at=at, role=role, action=action, run=rid)
                for at, role, action, rid in self.db.execute(
                    "SELECT * FROM activity ORDER BY rowid DESC LIMIT 100"
                )
            ]

    def scan(self):
        return self.catalog.declared()

    def sign(self, payload):
        return hmac.digest(self.key, engine.canonical(payload), "sha256").hex()

    def points(self, rid):
        return [
            json.loads(x[0])
            for x in self.db.execute(
                "SELECT point FROM samples WHERE id=? ORDER BY rowid", (rid,)
            )
        ]

    def history(self):
        with self.lock:
            return [
                json.loads(x[0])
                for x in self.db.execute("SELECT summary FROM runs ORDER BY rowid DESC")
            ]

    def detail(self, rid):
        with self.lock:
            data = self.db.execute(
                "SELECT summary,mac FROM runs WHERE id=?", (rid,)
            ).fetchone()
            if not data:
                raise KeyError()
            r = json.loads(data[0])
            r["samples"] = self.points(rid)
            mac = data[1]
            return {
                "report": r,
                "hmacSha256": mac,
                "verified": bool(mac and hmac.compare_digest(self.sign(r), mac)),
            }

    def save(self, r, written, interrupted=False):
        with self.lock, self.db:
            done = r["status"] != "running"
            if done and not interrupted:
                old = next(
                    (
                        x
                        for x in self.history()
                        if x["id"] != r["id"]
                        and x["profile"]["signature"] == r["profile"]["signature"]
                        and x["scope"] == r["scope"]
                        and guided_scope(x) == guided_scope(r)
                        and x.get("installation", self.installation)
                        == self.installation
                        and x.get("cluster", self.cluster) == self.cluster
                        and x["status"] in ("pass", "fail")
                    ),
                    None,
                )
                if (
                    old
                    and r["status"] in ("pass", "fail")
                    and self.detail(old["id"])["verified"]
                ):
                    r["baseline"] = old["id"]
                    r["comparison"] = compare(r, old)
            if done:
                r["advice"] = insights.recommend(r)
            summary = {k: v for k, v in r.items() if k != "samples"}
            summary["sampleCount"] = len(r["samples"])
            if not done:
                summary["results"] = engine.summarize(r["profile"], r["samples"])
            mac = self.sign({**summary, "samples": r["samples"]}) if done else None
            self.db.execute(
                """INSERT INTO runs(id,summary,mac) VALUES(?,?,?)
                ON CONFLICT(id) DO UPDATE SET summary=excluded.summary,mac=excluded.mac""",
                (r["id"], json.dumps(summary), mac),
            )
            self.db.executemany(
                "INSERT INTO samples(id,point) VALUES(?,?)",
                [(r["id"], json.dumps(point)) for point in r["samples"][written:]],
            )
            if done:
                self.db.execute(
                    "DELETE FROM runs WHERE rowid NOT IN (SELECT rowid FROM runs ORDER BY rowid DESC LIMIT ?)",
                    (self.keep,),
                )
                self.active = None

    def start(self, pid, plan=None, context=None, *, config_cache=True):
        with self.lock:
            if self.active or self.stopping:
                raise RuntimeError("A drill is already running or shutting down.")
            p = self.profiles[pid] if plan is None else plan
            rid = secrets.token_hex(8)
            event = threading.Event()
            r = dict(
                id=rid,
                version=VERSION,
                installation=self.installation,
                cluster=self.cluster,
                started=engine.now(),
                ended=None,
                phase="starting",
                status="running",
                profile=engine.public_profile(p),
                message="Preparing probes",
                samples=[],
                results=[],
                comparison=[],
                baseline=None,
                scope=self.scope,
                latest=None,
            )
            if context:
                r["guide"] = context
            if p["id"] == "lab-config":
                r["configCache"] = config_cache
            self.audit("operator", "started", rid)
            self.save(r, 0)
            self.active = (rid, event)
            written = 0

            def save(snapshot):
                nonlocal written
                self.save(snapshot, written)
                written = len(snapshot["samples"])

            self.worker = threading.Thread(
                target=engine.execute,
                args=(p, r, event, save, self.relay, self.catalog),
                daemon=True,
            )
            self.worker.start()
            return rid

    def stop(self, rid):
        with self.lock:
            if self.active and self.active[0] == rid:
                self.active[1].set()
                self.audit("operator", "stop requested", rid)
                if self.relay:
                    self.relay.restore()
            else:
                raise RuntimeError("That drill is no longer active.")

    def snapshot(self):
        # Verify each candidate on the source. Never replace a failed verification with an older pass.
        retained = self.history()
        results = []
        configured = [(p, engine.fingerprint(p)) for p in self.profiles.values()]
        recent = {}
        for record in retained:
            p = record["profile"]
            if (
                p.get("source")
                and record.get("scope") == self.scope
                and record.get("installation") == self.installation
                and record.get("cluster") == self.cluster
            ):
                recent.setdefault(p["id"], (p, p["signature"]))
                if len(recent) >= 20:
                    break
        for p, signature in [*configured, *recent.values()]:
            item = dict(
                profile=p["id"],
                name=p["name"],
                signature=signature,
                mode=p["mode"] if p.get("source") else engine.public_profile(p)["mode"],
                target=p["target"],
            )
            results.append(item)
            latest = next(
                (
                    x
                    for x in retained
                    if x["profile"]["signature"] == signature
                    and x["scope"] == self.scope
                    and x.get("installation") == self.installation
                    and x.get("cluster") == self.cluster
                ),
                None,
            )
            if not latest:
                item.update(status="missing")
                continue
            if latest["status"] == "running":
                item.update(status="running")
                continue
            try:
                doc = self.detail(latest["id"])
            except KeyError:
                item.update(status="missing")
                continue
            run = doc["report"]
            if not doc["verified"] or run["profile"]["signature"] != signature:
                item.update(status="invalid")
                continue
            failures = [
                c["firstFailure"]
                for c in run["results"]
                if c["critical"] and c["firstFailure"] is not None
            ]
            item.update(
                status=run["status"],
                ended=run["ended"],
                id=run["id"],
                firstFailure=min(failures, default=None),
                verified=True,
            )
        return dict(
            schema="autonomyguard.site/v1",
            cluster=self.cluster,
            installation=self.installation,
            version=VERSION,
            at=engine.now(),
            results=results,
        )

    def runtime(self):
        return {
            **self.discovery.data,
            "relay": self.relay.stats() if self.relay else None,
        }

    def metrics(self):
        history = self.history()
        lines = [
            "# TYPE autonomyguard_running gauge",
            f"autonomyguard_running {int(bool(self.active))}",
            "# TYPE autonomyguard_retained_runs gauge",
            f"autonomyguard_retained_runs {len(history)}",
        ]
        lines.append(
            "autonomyguard_observed_edges " + str(len(self.discovery.data["edges"]))
        )
        lines.append(
            "autonomyguard_discovery_ready "
            + str(int(self.discovery.data["state"] == "ready"))
        )
        if self.relay:
            stats = self.relay.stats()
            for field in ("success", "blocked", "errors"):
                lines.append(
                    f'autonomyguard_relay_requests_total{{result="{field}"}} {stats[field]}'
                )
        for pid in self.profiles:
            last = next(
                (
                    x
                    for x in history
                    if x["profile"]["id"] == pid and x["status"] != "running"
                ),
                None,
            )
            if not last:
                continue
            labels = 'profile="' + pid + '"'
            for status in ("pass", "fail", "unknown", "cancelled"):
                lines.append(
                    "autonomyguard_last_status{"
                    + labels
                    + ',status="'
                    + status
                    + '"} '
                    + str(int(status == last["status"]))
                )
            for i, c in enumerate(last["results"]):
                if c["firstFailure"] is not None:
                    lines.append(
                        "autonomyguard_first_failure_seconds{"
                        + labels
                        + ',check="'
                        + str(i)
                        + '"} '
                        + str(c["firstFailure"])
                    )
        return ("\n".join(lines) + "\n").encode()


class Handler(BaseHTTPRequestHandler):
    server_version = "AutonomyGuard"

    def __init__(self, app, *args, **kwargs):
        self.app = app
        super().__init__(*args, **kwargs)

    def log_message(self, *args):
        pass

    def send(self, status, data, mime="application/json", filename=None):
        body = data if isinstance(data, bytes) else engine.canonical(data)
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'; form-action 'self'; style-src 'self' 'unsafe-inline'",
        )
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        if filename:
            self.send_header(
                "Content-Disposition", 'attachment; filename="' + filename + '"'
            )
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.dispatch(False)

    def do_POST(self):
        self.dispatch(True)

    def dispatch(self, post):
        app = self.app
        try:
            path = urlsplit(self.path).path
            if not post:
                if path == "/favicon.ico":
                    return self.send(204, b"")
                if path in ("/healthz", "/readyz"):
                    return self.send(
                        503 if app.stopping else 200, {"ok": not app.stopping}
                    )
                if path in ("/", "/ui.js", "/style.css"):
                    asset = {
                        "/": "index.html",
                        "/ui.js": "ui.js",
                        "/style.css": "style.css",
                    }[path]
                    return self.send(
                        200,
                        (ROOT / asset).read_bytes(),
                        {
                            "/": "text/html; charset=utf-8",
                            "/ui.js": "text/javascript",
                            "/style.css": "text/css",
                        }[path],
                    )
            supplied = self.headers.get("Authorization", "").encode()
            role = next(
                (
                    k
                    for k, v in app.roles.items()
                    if hmac.compare_digest(supplied, b"Bearer " + v)
                ),
                None,
            )
            if role is None:
                return self.send(401, {"error": "Access token required."})
            match = re.fullmatch(
                r"/api/runs/([0-9a-f]{16})(/evidence|/stop|/report|/internal-report)?",
                path,
            )
            if role == "metrics" and (post or path != "/metrics"):
                return self.send(403, {"error": "Metrics access only."})
            if role == "viewer" and (
                post
                or not (
                    path == "/api/overview" or (match and match[2] in (None, "/report"))
                )
            ):
                return self.send(
                    403, {"error": "This action requires operator access."}
                )
            if not post:
                if path in ("/api/continuity", "/api/continuity/report"):
                    review = continuity.assess(app)
                    if path.endswith("/report"):
                        app.audit(role, "continuity report", "")
                        return self.send(
                            200, continuity.render(review), "text/html; charset=utf-8",
                            filename="autonomyguard-continuity.html",
                        )
                    return self.send(200, review)
                if path == "/api/guide":
                    return self.send(200, app.planner.view())
                if path == "/api/activity":
                    return self.send(200, app.events())
                if path == "/api/overview":
                    runs = app.history()
                    return self.send(
                        200,
                        dict(
                            version=VERSION,
                            role=role,
                            namespace=app.scope,
                            cluster=app.cluster,
                            retention=app.keep,
                            profiles=[
                                engine.public_profile(p) for p in app.profiles.values()
                            ],
                            runs=runs,
                        ),
                    )
                if path == "/api/snapshot":
                    return self.send(200, app.snapshot())
                if path == "/api/runtime":
                    return self.send(200, app.runtime())
                if path == "/metrics":
                    return self.send(200, app.metrics(), "text/plain; version=0.0.4")
                if path in ("/api/resources", "/api/resources/refresh"):
                    doc = app.catalog.scan(path.endswith("/refresh"))
                    return self.send(
                        200,
                        {
                            **doc,
                            "items": [
                                {
                                    k: v
                                    for k, v in x.items()
                                    if k not in ("targets", "selector", "podLabels")
                                }
                                for x in doc["items"]
                            ],
                        },
                    )
                if path == "/api/inventory":
                    return self.send(200, app.scan())
                if match and match[2] != "/stop":
                    doc = app.detail(match[1])
                    if match[2] in ("/report", "/internal-report"):
                        if not doc["verified"]:
                            raise RuntimeError(
                                "Only completed and verified evidence can be exported."
                            )
                        private = match[2] == "/internal-report"
                        body = reporting.render(doc, private)
                        app.audit(
                            role,
                            "internal report" if private else "redacted report",
                            match[1],
                        )
                        return self.send(
                            200,
                            body,
                            "text/html; charset=utf-8",
                            filename="autonomyguard-internal-" + match[1] + ".html"
                            if private
                            else "autonomyguard-summary.html",
                        )
                    if match[2] == "/evidence":
                        if not doc["hmacSha256"]:
                            raise RuntimeError("Wait for the drill to finish.")
                        if not doc["verified"]:
                            raise RuntimeError(
                                "Evidence failed integrity verification."
                            )
                        app.audit(role, "evidence exported", match[1])
                        return self.send(
                            200, doc, filename="autonomyguard-" + match[1] + ".json"
                        )
                    return self.send(200, doc)
            else:
                if (
                    self.headers.get_content_type() != "application/json"
                    or self.headers.get("Transfer-Encoding")
                ):
                    return self.send(415, {"error": "Expected JSON."})
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 <= length <= (8192 if path == "/api/assess" else 512):
                    return self.send(413, {"error": "Invalid request size."})
                data = json.loads(self.rfile.read(length) or b"{}")
                if path in ("/api/guide/plan", "/api/guide/start"):
                    try:
                        if path.endswith("/plan"):
                            return self.send(200, app.planner.prepare(data))
                        return self.send(202, {"id": app.planner.launch(data)})
                    except ValueError as exc:
                        return self.send(400, {"error": str(exc)})
                if path == "/api/assess":
                    try:
                        plan = app.catalog.plan(data)
                    except ValueError as ex:
                        return self.send(400, {"error": str(ex)})
                    return self.send(202, {"id": app.start(None, plan)})
                if (
                    path == "/api/runs"
                    and isinstance(data, dict)
                    and set(data) == {"profile"}
                ):
                    if any(
                        b["profile"] == data["profile"] for b in app.planner.bindings
                    ):
                        raise RuntimeError(
                            "Use Plan to review this linked application first."
                        )
                    return self.send(202, {"id": app.start(data["profile"])})
                if match and match[2] == "/stop":
                    app.stop(match[1])
                    return self.send(202, {"stopping": True})
            return self.send(404, {"error": "Unknown endpoint."})
        except KeyError:
            self.send(404, {"error": "Unknown drill or profile."})
        except RuntimeError as ex:
            self.send(409, {"error": str(ex)})
        except (ValueError, TypeError):
            self.send(400, {"error": "Invalid request."})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as ex:
            print("request failure:", type(ex).__name__, file=sys.stderr)
            self.send(500, {"error": "Request failed. Check service logs and storage."})


class Service(ThreadingHTTPServer):
    def get_request(self):
        conn, address = super().get_request()
        conn.settimeout(12)
        return conn, address


def main():
    os.umask(0o077)
    home = Path(os.getenv("AG_DATA", "./data"))
    profiles = engine.lab_profiles(
        int(os.getenv("AG_DURATION", "18")), int(os.getenv("AG_LEASE", "9"))
    )
    if os.environ.get("AG_PROFILES"):
        profiles.extend(
            engine.validate_profiles(
                json.loads(Path(os.environ["AG_PROFILES"]).read_text())
            )
        )
    origin = os.getenv("AG_RELAY_URL")
    relay = Relay(origin, os.getenv("AG_LOCAL_ORIGIN", "")) if origin else None
    app = Journal(home, profiles, os.getenv("AG_NAMESPACE"), relay)
    bind = os.getenv("AG_BIND", "127.0.0.1")
    srv = Service((bind, int(os.getenv("AG_PORT", "8080"))), partial(Handler, app))

    listener = relay.start(bind) if relay else None

    def shutdown(*args):
        app.stopping = True
        if app.active:
            app.active[1].set()
        threading.Thread(target=srv.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    print(
        f"AutonomyGuard {VERSION} listening on {srv.server_address}. Token file: {os.getenv('AG_SECRET_DIR', str(home))}/access-token",
        flush=True,
    )
    srv.serve_forever()
    if app.worker:
        app.worker.join(12)
    app.discovery.stop.set()
    if listener:
        listener.shutdown()
        listener.server_close()
    srv.server_close()


if __name__ == "__main__":
    main()
