"""Instrumented dependency rehearsals. No Kubernetes mutation, no user-supplied targets."""

import concurrent.futures
import hashlib
import hmac
import http.client
import json
import re
import secrets
import ssl
import threading
import time
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit


def now():
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def canonical(obj):
    return json.dumps(
        obj, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def fingerprint(obj):
    return hashlib.sha256(canonical(obj)).hexdigest()


def validate_profiles(profiles):
    if not isinstance(profiles, list) or len(profiles) > 25:
        raise ValueError("profiles must be a list of at most 25 profiles")
    seen = set()
    for p in profiles:
        if not isinstance(p, dict) or set(p) - {
            "mode",
            "id",
            "name",
            "dependency",
            "checks",
            "witness",
            "duration",
            "interval",
            "grace",
            "target",
            "maxGap",
            "timeout",
        }:
            raise ValueError("unknown profile setting")
        pid = p.get("id", "")
        if (
            not re.fullmatch(r"[a-z][a-z0-9-]{0,40}", pid)
            or pid in seen
            or pid.startswith(("lab-", "selection-"))
        ):
            raise ValueError("invalid or duplicate profile ID")
        mode = p.get("mode", "staging")
        if mode not in ("staging", "observe", "relay") or (mode == "relay") != (
            pid == "relay-outage"
        ):
            raise ValueError("invalid mode or reserved profile ID")
        if (mode == "staging") != ("witness" in p):
            raise ValueError("only staging profiles require a witness")
        seen.add(pid)
        for k in ("name", "dependency"):
            if not isinstance(p.get(k), str) or not 1 <= len(p[k].strip()) <= 80:
                raise ValueError("invalid " + k)
        for k, default, maximum in [
            ("duration", 60, 604800),
            ("target", 30, 604800),
            ("interval", 2, 3600),
            ("grace", 120, 1800),
            ("timeout", 3, 10),
        ]:
            v = p.setdefault(k, default)
            if type(v) is not int or v < 1 or v > maximum:
                raise ValueError("invalid " + k)
        if (
            p["target"] > p["duration"]
            or 2 * p["interval"] > p["duration"]
            or p["duration"] / p["interval"] > 6000
        ):
            raise ValueError("target must fit the drill, with 2–6000 intervals")
        if "maxGap" in p and (
            mode != "staging" or type(p["maxGap"]) is not int
            or not p["interval"] <= p["maxGap"] <= p["duration"]
        ):
            raise ValueError("staging maxGap must fit between interval and duration")
        if not isinstance(p.get("checks"), list) or not 1 <= len(p["checks"]) <= 8:
            raise ValueError("configure 1 to 8 capabilities")
        names = set()
        if mode == "relay" and p["duration"] > 300:
            raise ValueError("relay duration exceeds five minutes")
        for c in ([p["witness"]] if mode == "staging" else []) + p["checks"]:
            if set(c) - {
                "name",
                "url",
                "status",
                "contains",
                "failureStatus",
                "critical",
                "maxLatencyMs",
                "target",
            }:
                raise ValueError("unknown check setting")
            if (
                not isinstance(c.get("name"), str)
                or not 1 <= len(c["name"].strip()) <= 80
                or c["name"] in names
            ):
                raise ValueError("check names must be distinct")
            names.add(c["name"])
            url = c["url"]
            u = urlsplit(url)
            if (
                u.scheme not in ("http", "https")
                or not u.hostname
                or not u.hostname.endswith(".svc.cluster.local")
                or not re.fullmatch(
                    r"[a-z0-9][-a-z0-9]*\.[a-z0-9][-a-z0-9]*\.svc\.cluster\.local",
                    u.hostname,
                )
                or u.username is not None
                or u.query
                or u.fragment
                or u.port == 0
                or len(url) > 512
                or not url.isascii()
                or any(ord(x) <= 32 or ord(x) == 127 for x in url)
            ):
                raise ValueError(
                    "use an explicit cluster Service DNS name and plain path"
                )
            if (
                type(c.get("critical", True)) != bool
                or not isinstance(c.get("contains", ""), str)
                or len(c.get("contains", "")) > 256
            ):
                raise ValueError("invalid check options")
            status = c.get("status", 200)
            if type(status) != int or not 200 <= status < 300:
                raise ValueError("expected HTTP success status required")
            limit = c.get("maxLatencyMs", 1)
            if type(limit) is not int or not 1 <= limit <= 60000:
                raise ValueError("invalid latency limit")
            if "target" in c and (
                c is p.get("witness") or type(c["target"]) is not int
                or not 1 <= c["target"] <= p["duration"]
            ):
                raise ValueError("each capability target must fit the drill")
            if c is p.get("witness"):
                code = c.get("failureStatus", 503)
                if type(code) != int or not 400 <= code < 600:
                    raise ValueError("invalid witness failureStatus")
            elif "failureStatus" in c:
                raise ValueError("failureStatus only applies to witness")
        if not any(c.get("critical", True) for c in p["checks"]):
            raise ValueError("no critical capability")
    return profiles


def lab_profiles(duration=18, lease=9):
    if not 3 <= duration <= 600 or not 1 <= lease < duration:
        raise ValueError("invalid lab timing")

    def profile(pid, name, dependency, names):
        return dict(
            id=pid,
            name=name,
            dependency=dependency,
            interval=1,
            duration=duration,
            target=duration,
            grace=8,
            timeout=1,
            lease=lease,
            checks=[dict(name=n, critical=True) for n in names],
            witness={"name": "Dependency availability"},
        )

    return [
        profile(
            "lab-identity",
            "Identity outage",
            "Local identity issuer",
            ["Existing session", "New sign-in", "Public endpoint"],
        ),
        profile(
            "lab-artifact",
            "Artifact outage",
            "Local artifact origin",
            ["Loaded artifact", "Cold download", "Cached reload"],
        ),
        profile(
            "lab-config",
            "Configuration outage",
            "Local configuration service",
            ["Read shipping rules", "Reject expired rules"],
        ),
    ]


def selection_signature(p):
    # Object identities bind one run. Stable names make successive releases comparable.
    if "source" not in p:
        return fingerprint(p)
    return fingerprint(
        {
            **p,
            "checks": [
                {k: v for k, v in c.items() if k != "resourceId"} for c in p["checks"]
            ],
        }
    )


def public_profile(p):
    return {
        **{
            k: p[k]
            for k in [
                "id",
                "name",
                "dependency",
                "interval",
                "duration",
                "target",
                "grace",
            ]
        },
        "mode": "lab" if p["id"].startswith("lab-") else p.get("mode", "staging"),
        "lease": p.get("lease"),
        "maxGap": p.get("maxGap"),
        "signature": selection_signature(p),
        **({"source": p["source"]} if "source" in p else {}),
        "checks": [
            {
                "name": c["name"],
                "critical": c.get("critical", True),
                "target": c.get("target", p["target"]),
                "maxLatencyMs": c.get("maxLatencyMs"),
                **({"resourceId": c["resourceId"]} if "resourceId" in c else {}),
                "service": urlsplit(c.get("url", "")).hostname,
            }
            for c in p["checks"]
        ],
        "witness": p["witness"]["name"]
        if "witness" in p
        else ("Relay gate" if p.get("mode") == "relay" else None),
    }


def measure(fn):
    start = time.monotonic()
    try:
        result = fn()
    except Exception as exc:
        result = {"ok": False, "detail": type(exc).__name__}
    return {**result, "ms": round((time.monotonic() - start) * 1000, 2)}


def http_check(c, timeout):
    began = time.monotonic()
    u = urlsplit(c["url"])
    conn = (
        http.client.HTTPSConnection
        if u.scheme == "https"
        else http.client.HTTPConnection
    )(u.hostname, u.port, timeout=timeout)
    try:
        conn.request(
            "GET",
            u.path or "/",
            headers={"Connection": "close", "Cache-Control": "no-cache"},
        )
        expiry = None
        if u.scheme == "https":
            expiry = int(
                ssl.cert_time_to_seconds(conn.sock.getpeercert()["notAfter"])
                - time.time()
            )
        response = conn.getresponse()
        data = (
            response.read(65536) if c.get("contains") or c.get("maxLatencyMs") else b""
        )
        match = not c.get("contains") or c["contains"].encode() in data
        late = (
            "maxLatencyMs" in c
            and (time.monotonic() - began) * 1000 > c["maxLatencyMs"]
        )
        return {
            "ok": response.status == c.get("status", 200) and match and not late,
            "status": response.status,
            "detail": "HTTP "
            + str(response.status)
            + ("" if match else " · marker missing")
            + (" · latency budget exceeded" if late else ""),
            "tlsRemainingSeconds": expiry,
        }
    finally:
        conn.close()


class LocalLab:
    """Disposable loopback provider plus a client with local state. No external traffic."""

    def __init__(self, p, config_cache=True):
        self.p = p
        self.key = secrets.token_bytes(32)
        self.artifact = secrets.token_bytes(2048)
        self.digest = hashlib.sha256(self.artifact).digest()
        self.identity = p["id"] == "lab-identity"
        self.config_cache = config_cache
        self.rules = None
        self.server = None
        self.port = 0
        self.cached = None
        self.loaded = None
        self.control = None

    def start(self):
        lab = self

        class Provider(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path == "/lease":
                    body = str(time.time_ns() + lab.p["lease"] * 10**9).encode()
                    body += b"." + hmac.digest(lab.key, body, "sha256").hex().encode()
                elif self.path == "/artifact":
                    body = lab.artifact
                elif self.path == "/rules":
                    body = canonical({"revision": 1, "freeShippingAbove": 50})
                else:
                    body = b"ok"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        if self.control is None:

            class Control(BaseHTTPRequestHandler):
                def log_message(self, *args):
                    pass

                def do_GET(self):
                    self.send_response(204)
                    self.end_headers()

            self.control = ThreadingHTTPServer(("127.0.0.1", 0), Control)
            threading.Thread(
                target=self.control.serve_forever, args=(0.03,), daemon=True
            ).start()
        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), Provider)
        self.port = self.server.server_port
        threading.Thread(
            target=self.server.serve_forever, args=(0.03,), daemon=True
        ).start()

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    def get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=1)
        try:
            conn.request("GET", path)
            r = conn.getresponse()
            if r.status != 200:
                raise OSError("provider unavailable")
            return r.read()
        finally:
            conn.close()

    def witness(self):
        try:
            self.get("/ready")
            return {"ok": True, "detail": "Provider online"}
        except ConnectionRefusedError:
            return {"ok": False, "down": True, "detail": "Connection refused"}

    @staticmethod
    def valid_rules(snapshot):
        if snapshot and time.monotonic() < snapshot[0]:
            return snapshot[1]
        return None

    def configuration(self, i):
        if i == 1:
            expired = (time.monotonic() - 1, {"freeShippingAbove": 0})
            refused = self.valid_rules(expired) is None
            return dict(ok=refused, detail="Expired rules rejected" if refused else "Stale rules used")
        try:
            rules = json.loads(self.get("/rules"))
            if rules != {"revision": 1, "freeShippingAbove": 50}:
                return dict(ok=False, detail="Unexpected configuration")
            if self.config_cache:
                self.rules = (time.monotonic() + self.p["duration"] + 5, rules)
            source = "Live configuration"
        except ConnectionRefusedError:
            rules = self.valid_rules(self.rules)
            if not rules:
                return dict(ok=False, detail="No valid local rules")
            source = "Local snapshot"
        return dict(ok=rules["freeShippingAbove"] == 50, detail=source)

    def capability(self, i):
        if self.p["id"] == "lab-config":
            return self.configuration(i)
        if self.identity:
            if i == 2:
                conn = http.client.HTTPConnection(
                    "127.0.0.1", self.control.server_port, timeout=1
                )
                try:
                    conn.request("GET", "/health")
                    code = conn.getresponse().status
                    return {"ok": code == 204, "detail": "Local HTTP " + str(code)}
                finally:
                    conn.close()
            if i == 1:
                raw = self.get("/lease")
            else:
                if self.cached is None:
                    self.cached = self.get("/lease")
                raw = self.cached
            exp, tag = raw.split(b".")
            if not hmac.compare_digest(
                tag, hmac.digest(self.key, exp, "sha256").hex().encode()
            ):
                return {"ok": False, "detail": "Invalid session"}
            remaining = round((int(exp) - time.time_ns()) / 1e9, 3)
            return {
                "ok": remaining > 0,
                "detail": "Signed lease valid" if remaining > 0 else "Lease expired",
                "leaseRemainingSeconds": remaining,
            }
        if i == 0:
            if self.loaded is None:
                self.loaded = self.get("/artifact")
            data = self.loaded
        elif i == 1:
            data = self.get("/artifact")
        else:
            if self.cached is None:
                self.cached = self.get("/artifact")
            data = bytes(bytearray(self.cached))
        valid = hashlib.sha256(data).digest() == self.digest
        return {
            "ok": valid,
            "detail": "Digest verified" if valid else "Digest mismatch",
        }


def summarize(profile, samples):
    rows = [s for s in samples if s["phase"] == "isolated" and s["witness"].get("down")]
    if profile.get("mode") == "observe":
        rows = [s for s in samples if s["phase"] == "observation"]
    result = []
    # Keep a late first sample or a long data gap from becoming a continuity pass.
    # One early gap invalidates only claims that cross it.
    gap_start = None
    if profile.get("maxGap"):
        previous = 0
        for row in rows:
            if row["elapsed"] - previous > profile["maxGap"]:
                gap_start = previous
                break
            previous = row["elapsed"]
    for i, c in enumerate(profile["checks"]):
        target = c.get("target", profile["target"])
        failures = [s for s in rows if s["checks"][i]["ok"] is False]
        gaps = [s for s in rows if s["checks"][i]["ok"] is None]
        first = failures[0] if failures else None
        before = [
            s["elapsed"]
            for s in rows
            if s["checks"][i]["ok"] is True
            and (not first or s["elapsed"] < first["elapsed"])
        ]
        lower = max(before, default=None)
        sparse = gap_start is not None and gap_start < target
        hit = lower is not None and lower >= target and not sparse and not any(
            g["elapsed"] <= target for g in gaps
        )
        fail = bool(first and first["elapsed"] <= target and not hit)
        result.append(
            {
                **c,
                "target": target,
                "lastHealthy": lower,
                "samplingGap": sparse,
                "firstFailure": first["elapsed"] if first else None,
                "reason": first["checks"][i]["detail"]
                if first
                else "Sampling gap exceeded the configured limit"
                if sparse
                else gaps[0]["checks"][i]["detail"]
                if gaps
                else None,
                "outcome": "pass" if hit else "fail" if fail else "unknown",
                "observations": len(rows),
                "peakMs": max(
                    (
                        row["checks"][i]["ms"]
                        for row in rows
                        if "ms" in row["checks"][i]
                    ),
                    default=None,
                ),
            }
        )
    return result


class Stopped(Exception):
    pass


class Inconclusive(Exception):
    pass


def execute(p, record, event, publish, relay=None, catalog=None):
    """Observe read-only probes, a witness, a local lab or a dedicated timed relay."""
    observe = p.get("mode") == "observe"
    relay = relay if p.get("mode") == "relay" else None
    initial = relay.stats() if relay else None
    lab = LocalLab(p, record.get("configCache", True)) if p["id"].startswith("lab-") else None
    samples = record["samples"]
    clock = time.monotonic
    start = clock()

    def phase(name, message):
        record.update(phase=name, message=message)
        publish(record)

    def pause(seconds):
        if event.wait(max(0, seconds)):
            raise Stopped()

    def witness():
        if observe:
            return dict(ok=None, detail="Observation only")
        if relay:
            state = relay.stats()
            return dict(
                ok=not state["active"],
                down=state["active"],
                detail="Relay gate",
                **state,
            )
        if lab:
            return measure(lab.witness)
        value = measure(lambda: http_check(p["witness"], p["timeout"]))
        value["down"] = value.get("status") == p["witness"].get("failureStatus", 503)
        return value

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:

        def sample(label, since=None):
            pause(0)

            def run(i):
                return measure(
                    lambda: (
                        lab.capability(i)
                        if lab
                        else http_check(p["checks"][i], p["timeout"])
                    )
                )

            t = clock()
            stamp = now()
            w = pool.submit(witness)
            if "source" in p:
                results = catalog.sample(p)
            else:
                jobs = [pool.submit(run, i) for i in range(len(p["checks"]))]
                results = [j.result() for j in jobs]
            row = {
                "at": stamp,
                "phase": label,
                "elapsed": round(t - (since if since is not None else start), 3),
                "witness": w.result(),
                "checks": results,
            }
            pause(0)
            if relay:
                row["witness"] = witness()
            row["spanMs"] = round(1000 * (clock() - t), 2)
            samples.append(row)
            record["latest"] = row
            publish(record)
            return row

        try:
            if observe:
                phase(
                    "observation",
                    "Reading Kubernetes status. No outage is requested."
                    if p.get("source") == "status"
                    else "Observing availability and response times. No outage is requested.",
                )
                isolated = clock()
            else:
                if lab:
                    lab.start()
                phase("baseline", "Checking the dependency and all capabilities.")
                base = sample("baseline")
                if not base["witness"]["ok"] or not all(
                    c["ok"] for c in base["checks"]
                ):
                    raise Inconclusive(
                        "Baseline failed. Check service routing, TLS and response markers."
                    )
                if lab:
                    lab.stop()
                if relay:
                    if relay.stats()["success"] <= initial["success"]:
                        raise Inconclusive(
                            "No successful baseline traffic via the relay. Include an uncached request."
                        )
                    pause(0)
                    blocked = relay.isolate(p["duration"])
                else:
                    phase(
                        "await_isolation",
                        "Waiting for the staging witness to report the planned outage.",
                    )
                deadline = clock() + p["grace"]
                while not witness().get("down"):
                    if clock() >= deadline:
                        raise Inconclusive("No verified isolation before the deadline.")
                    pause(0.5)
                isolated = clock()
                record["isolatedAt"] = now()
                phase(
                    "isolated",
                    "Sampling capabilities while the dependency is unavailable.",
                )
            targets = sorted({c.get("target", p["target"]) for c in p["checks"]})
            due = 0
            while True:
                pause(isolated + due - clock())
                row = sample("observation" if observe else "isolated", isolated)
                if not observe and not row["witness"].get("down"):
                    raise Inconclusive(
                        "Isolation witness changed or became unreachable. Restore the dependency."
                    )
                if row["elapsed"] >= p["duration"]:
                    break
                due = min(p["duration"], due + p["interval"])
                for target in targets:
                    if row["elapsed"] < target < due:
                        due = target
                        break
                if due + isolated < clock():
                    due = min(p["duration"], clock() - isolated + 0.05)
            if lab:
                lab.start()
                lab.cached = None
            if not observe:
                if relay:
                    restored = relay.restore()
                phase(
                    "await_recovery",
                    "Waiting for recovery."
                    if relay or lab
                    else "Restore the dependency. Waiting for all checks to recover.",
                )
                end = clock() + p["grace"]
                while True:
                    r = sample("recovery")
                    if (
                        r["witness"]["ok"]
                        and all(c["ok"] for c in r["checks"])
                        and (not relay or relay.stats()["success"] > restored)
                    ):
                        break
                    if clock() >= end:
                        raise Inconclusive(
                            "Recovery unconfirmed. Verify the staging environment."
                        )
                    pause(min(2, p["interval"]))
                if relay and relay.stats()["blocked"] <= blocked:
                    raise Inconclusive(
                        "No request hit the closed relay. Verify the client's route."
                    )
            critical = [
                c["outcome"]
                for c in summarize(record["profile"], samples)
                if c["critical"]
            ]
            outcome = (
                "fail"
                if "fail" in critical
                else "pass"
                if all(x == "pass" for x in critical)
                else "unknown"
            )
            record.update(
                phase="complete",
                status=outcome,
                message={
                    "pass": "Critical checks met the target at the observed sample points.",
                    "fail": "One or more critical capabilities failed within the target.",
                    "unknown": "One or more checks lack conclusive samples through the target.",
                }[outcome],
            )
        except Stopped:
            record.update(
                phase="stopped",
                status="cancelled",
                message="Sampling stopped. Undo any external isolation."
                if not (observe or lab or relay)
                else "Sampling stopped.",
            )
        except Inconclusive as ex:
            record.update(phase="inconclusive", status="unknown", message=str(ex))
        except Exception as ex:
            record.update(
                phase="error",
                status="unknown",
                message="Drill error: "
                + type(ex).__name__
                + ". Check external isolation.",
            )
        finally:
            if relay:
                relay.restore()
                stats = relay.stats()
                record["relay"] = {
                    k: stats[k] - initial[k] for k in ("success", "blocked", "errors")
                }
            if lab:
                lab.stop()
                if lab.control:
                    lab.control.shutdown()
                    lab.control.server_close()
            record.update(
                ended=now(),
                seconds=round(clock() - start, 3),
                results=summarize(record["profile"], samples),
            )
            publish(record)
