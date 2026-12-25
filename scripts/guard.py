#!/usr/bin/env python3
"""Operator client for a loopback port forward. Only the fixture command can write to a cluster."""

import argparse
import concurrent.futures
import hmac
import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


def verify(doc, key):
    payload = json.dumps(
        doc["report"],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode()
    return hmac.compare_digest(
        hmac.digest(key.strip(), payload, "sha256").hex(), doc.get("hmacSha256") or ""
    )


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def api(port, path, body=None, variable="AG_TOKEN"):
    token = os.environ.get(variable, "").strip()
    if not token:
        raise ValueError("Set " + variable + " to the dashboard access token")
    if not 1 <= port <= 65535:
        raise ValueError("Invalid local port")
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/" + path,
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
        },
        data=None if body is None else json.dumps(body).encode(),
    )
    try:
        with urllib.request.build_opener(
            urllib.request.ProxyHandler({}), NoRedirect()
        ).open(req, timeout=40) as r:
            return r.read() if path.endswith("/report") else json.load(r)
    except urllib.error.HTTPError as ex:
        try:
            reason = json.loads(ex.read(1024)).get("error", "Request failed")
        except (ValueError, AttributeError):
            reason = "Request failed"
        raise ValueError(f"API error {ex.code} · {reason}") from ex


def save(doc, path):
    if not doc.get("verified"):
        raise ValueError("server did not verify the evidence")
    if path:
        with open(path, "x") as f:
            json.dump(doc, f, indent=2)
        print("Saved", path)
    else:
        print(json.dumps(doc, indent=2))


class Fixture:
    """Create one temporary egress policy limited to the exact disposable client."""

    def __init__(self, args):
        if not re.fullmatch(r"ag-lab-[a-z0-9][a-z0-9-]{0,54}", args.namespace):
            raise ValueError("only a dedicated ag-lab-* namespace is allowed")
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,44}", args.release):
            raise ValueError("invalid short release name")
        if not args.context or args.context.startswith("-"):
            raise ValueError("explicit kubectl context required")
        self.base = [
            "kubectl",
            "--context",
            args.context,
            "--namespace",
            args.namespace,
            "--request-timeout=8s",
        ]
        if getattr(args, "kubeconfig", None):
            kube = Path(args.kubeconfig).expanduser().resolve(strict=True)
            if not kube.is_file():
                raise ValueError("Provide a single kubeconfig file")
            self.base.extend(["--kubeconfig", str(kube)])
        self.name = args.release + "-ag-client"
        self.namespace = args.namespace
        self.policy = None

    def kubectl(self, *cmd, body=None):
        env = {
            k: v
            for k, v in os.environ.items()
            if not (k.startswith("AG_") and k.endswith("_TOKEN"))
        }
        result = subprocess.run(
            [*self.base, *cmd],
            check=False,
            text=True,
            input=body,
            capture_output=True,
            timeout=20,
            env=env,
        )
        if result.returncode:
            raise RuntimeError(result.stderr[:600])
        return result.stdout

    def inspect(self, overview):
        profile = next((p for p in overview["profiles"] if p["id"] == "fixture"), None)
        if not profile or any(
            c["service"] != self.name + "." + self.namespace + ".svc.cluster.local"
            for c in profile["checks"]
        ):
            raise ValueError(
                "The forwarded dashboard must have the matching fixture enabled"
            )
        pods = json.loads(
            self.kubectl(
                "get",
                "pods",
                "-l",
                "autonomyguard.io/fixture=" + self.name,
                "-o",
                "json",
            )
        )["items"]
        if (
            len(pods) != 1
            or pods[0]["metadata"]["labels"].get("app.kubernetes.io/component")
            != "fixture"
        ):
            raise ValueError("Expected exactly one ready disposable client pod")
        if not any(
            c["type"] == "Ready" and c["status"] == "True"
            for c in pods[0]["status"]["conditions"]
        ):
            raise ValueError("Fixture is not ready")

    def isolate(self, rid):
        name = "ag-drill-" + rid
        data = {
            "apiVersion": "networking.k8s.io/v1",
            "kind": "NetworkPolicy",
            "metadata": {
                "name": name,
                "namespace": self.namespace,
                "labels": {"autonomyguard.io/drill": rid},
            },
            "spec": {
                "podSelector": {
                    "matchLabels": {
                        "autonomyguard.io/fixture": self.name,
                        "app.kubernetes.io/component": "fixture",
                    }
                },
                "policyTypes": ["Egress"],
                "egress": [],
            },
        }
        print(
            "Temporary fixture policy. Emergency cleanup:",
            *self.base,
            "delete networkpolicy",
            name,
            flush=True,
        )
        self.kubectl("create", "-f", "-", body=json.dumps(data))
        self.policy = name

    def restore(self):
        if self.policy:
            self.kubectl(
                "delete",
                "networkpolicy",
                self.policy,
                "--ignore-not-found=true",
                "--wait=false",
            )
            self.policy = None
            print("Temporary policy removed", flush=True)


def run(args, fixture=None, selection=None):
    def call(path, body=None):
        return api(args.port, path, body)

    if fixture:
        fixture.inspect(call("overview"))
    rid = (
        call("assess", selection)
        if selection
        else call("runs", {"profile": args.profile})
    )["id"]
    print("Drill", rid, flush=True)
    phase = None
    started = time.monotonic()
    try:
        while True:
            if time.monotonic() - started > args.timeout:
                raise RuntimeError("Client time limit exceeded")
            overview = call("overview")
            r = next(x for x in overview["runs"] if x["id"] == rid)
            if r["phase"] != phase:
                phase = r["phase"]
                print(phase, r["message"], flush=True)
                if fixture:
                    if phase == "await_isolation":
                        fixture.isolate(rid)
                    if phase == "await_recovery":
                        fixture.restore()
            if r["status"] != "running":
                break
            time.sleep(0.5 if fixture else 1)
    except BaseException:
        try:
            call("runs/" + rid + "/stop", {})
        except Exception:
            pass
        raise
    finally:
        if fixture:
            fixture.restore()
    doc = call("runs/" + rid + "/evidence")
    save(doc, args.out or "autonomyguard-" + rid + ".json")
    r = doc["report"]
    for row in r["results"]:
        print(row["name"], row["outcome"], "first failure (s)", row["firstFailure"])
    for item in r.get("advice", []):
        print(item["title"], "—", item["evidence"], item["action"], item["verify"])
    if r["status"] not in ("pass", "fail"):
        return 2
    if args.gate == "target" and r["status"] != "pass":
        return 1
    if args.gate == "regression":
        if not r["baseline"]:
            print("No comparable baseline", file=sys.stderr)
            return 2
        if any(c["change"] in ("earlier", "regression") for c in r["comparison"]):
            return 1
        if any("unknown" in (c["current"], c["previous"]) for c in r["comparison"]):
            return 2
    return 0


def assess(sites, profile, max_age):
    signatures = set()
    verdicts = []
    now = datetime.now(timezone.utc)
    for site in sites:
        rows = [item for item in site["results"] if item["profile"] == profile]
        if len(rows) != 1:
            verdicts.append("missing")
            continue
        row = rows[0]
        signatures.add(row["signature"])
        if not row.get("verified") or row["status"] not in ("pass", "fail"):
            verdicts.append("unknown")
            continue
        age = (
            now - datetime.fromisoformat(row["ended"].replace("Z", "+00:00"))
        ).total_seconds()
        verdicts.append(row["status"] if -60 <= age <= max_age else "stale")
    if len(signatures) != 1 or not all(v in ("pass", "fail") for v in verdicts):
        return "incomplete"
    return "fail" if "fail" in verdicts else "pass"


def fleet(args):
    if not 2 <= len(args.member) <= 32 or args.max_age < 1:
        raise ValueError("Specify 2–32 installations and a positive age in seconds")
    members = {}
    for spec in args.member:
        match = re.fullmatch(r"([a-z][a-z0-9_]{0,30})=([0-9]{1,5})", spec)
        if not match or match[1] in members or int(match[2]) in members.values():
            raise ValueError("Use distinct name=port entries, e.g. west=18080")
        members[match[1]] = int(match[2])

    def collect(alias):
        try:
            site = api(
                members[alias], "snapshot", variable="AG_" + alias.upper() + "_TOKEN"
            )
            if site["schema"] != "autonomyguard.site/v1" or not re.fullmatch(
                "[0-9a-f]{32}", site["installation"]
            ):
                raise ValueError("Incompatible snapshot")
            # Whitelist the public summary. Credentials and probe targets stay local.
            result = {k: site[k] for k in ("at", "cluster", "installation", "version")}
            keys = (
                "profile",
                "signature",
                "mode",
                "name",
                "target",
                "ended",
                "id",
                "firstFailure",
                "verified",
                "status",
            )
            result["results"] = [
                {k: row[k] for k in keys if k in row} for row in site["results"]
            ]
            return dict(alias=alias, **result)
        except (ValueError, TypeError, OSError, KeyError, AttributeError) as exc:
            print(
                alias,
                "unavailable",
                type(exc).__name__,
                "Check the port forward and AG_" + alias.upper() + "_TOKEN.",
                file=sys.stderr,
            )
            return dict(alias=alias, error="unavailable", results=[])

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        sites = list(pool.map(collect, members))
    ids = [site["installation"] for site in sites if not site.get("error")]
    if len(set(ids)) != len(ids):
        raise ValueError("The same installation was specified twice")
    names = sorted({row["profile"] for site in sites for row in site["results"]})
    if args.profile and args.profile not in names:
        names.append(args.profile)
    assessment = {pid: assess(sites, pid, args.max_age) for pid in names}
    report = dict(
        schema="autonomyguard.fleet/v1",
        created=datetime.now(timezone.utc).isoformat(),
        maxAge=args.max_age,
        sites=sites,
        assessment=assessment,
    )
    with open(args.out, "x") as f:
        json.dump(report, f, indent=2, allow_nan=False)
    print("Saved", args.out)
    for site in sites:
        print(site["alias"], site.get("cluster", "unavailable"))
        for row in site["results"]:
            print(" ", row["profile"], row["status"], row.get("ended", ""))
    for name, val in assessment.items():
        print(name, val)
    if args.profile:
        return {"pass": 0, "fail": 1, "incomplete": 2}[assessment[args.profile]]
    return 0 if len(ids) == len(sites) else 2


def resource_command(args):
    doc = api(args.port, "resources/refresh")
    if doc["state"] == "disabled":
        raise ValueError("Enable inventory in Helm and select application namespaces")
    for err in doc["errors"]:
        print("Partial inventory:", err, file=sys.stderr)
    labels = []
    for raw in args.label:
        k, sep, v = raw.partition("=")
        if not sep or not k:
            raise ValueError("Use exact --label key=value filters")
        labels.append((k, v))

    def matches(r):
        return (
            (not args.namespace or r["namespace"] in args.namespace)
            and (not args.kind or r["kind"].lower() in [k.lower() for k in args.kind])
            and (not args.name or r["name"] in args.name)
            and all(r["labels"].get(k) == v for k, v in labels)
        )

    rows = [r for r in doc["items"] if matches(r)]
    if args.cmd == "resources":
        print(json.dumps({**doc, "items": rows}, indent=2))
        return 2 if doc["errors"] else 0
    if doc["errors"]:
        raise ValueError("Resolve inventory errors before a bulk assessment")
    if not (args.all or args.namespace or args.kind or args.name or labels):
        raise ValueError("Choose filters or explicitly pass --all")
    if not rows:
        raise ValueError("No matching resources")
    if args.http_path:
        if args.http_path not in doc["httpPaths"] or any(
            not r.get("http") for r in rows
        ):
            raise ValueError(
                "Select eligible Services and a path in inventory.httpPaths"
            )
    width = 8 if args.http_path else doc["limit"]
    print(f"{len(rows)} resources selected")
    for row in rows:
        print(
            row["namespace"],
            row["kind"],
            row["name"],
            row["http"] + args.http_path if args.http_path else "",
        )
    if args.preview:
        return 0
    if len(rows) > width and not args.batches:
        raise ValueError(f"Select up to {width} or use --batches for sequential runs")
    if len(rows) > width and args.out:
        raise ValueError(
            "Omit --out for multiple windows. Each report gets its own unique file."
        )
    chunks = [rows[i : i + width] for i in range(0, len(rows), width)]
    status = 0
    for i, chunk in enumerate(chunks):
        print(f"Window {i + 1}/{len(chunks)}")
        status = max(
            status,
            run(
                args,
                selection=dict(
                    ids=[r["id"] for r in chunk],
                    duration=args.duration,
                    httpPath=args.http_path,
                ),
            ),
        )
    return status


def continuity_gate(review, profile, hours, max_age):
    """Evaluate an existing staging drill without starting an outage."""
    matches = [item for item in review["items"] if item["profile"] == profile]
    if len(matches) != 1 or matches[0]["mode"] != "staging":
        return 2, "Choose one configured staging profile"
    item = matches[0]
    if item["status"] not in ("pass", "fail"):
        return 2, "No conclusive, verified result for this profile"
    ended = datetime.fromisoformat(item["ended"].replace("Z", "+00:00"))
    age = (datetime.now(timezone.utc) - ended).total_seconds()
    if not -60 <= age <= max_age:
        return 2, "Evidence is stale or the clocks disagree"
    critical = [c for c in item["results"] if c["critical"]]
    if not critical or any(c["outcome"] == "unknown" for c in critical):
        return 2, "Incomplete required checks"
    if hours and (
        not item["maxGap"] or item["duration"] < hours * 3600
        or any(c["target"] < hours * 3600 for c in critical)
    ):
        return 2, "Set a sampling gap limit and a sufficient target on every required check"
    if item["status"] == "fail" or any(c["outcome"] == "fail" for c in critical):
        return 1, "Required target missed"
    if not all(c["outcome"] == "pass" and not c.get("samplingGap")
               and c["lastHealthy"] is not None and c["lastHealthy"] >= c["target"]
               for c in critical):
        return 2, "Insufficient evidence through the target"
    return 0, "Required targets met at sampled points"


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default=8080, type=int)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("inventory")
    sub.add_parser("guide")
    sub.add_parser("activity")
    review = sub.add_parser("continuity", help="Review existing outage evidence without starting a drill")
    review.add_argument("--out", type=Path, help="Save an internal HTML report for all configured outages")
    review.add_argument("--profile", help="Gate the latest matching staging result")
    review.add_argument("--require-hours", type=int, choices=range(1, 169), metavar="1-168")
    review.add_argument("--max-age", type=int, default=86400, help="Maximum age since completion in seconds")
    report = sub.add_parser("report", help="Save a redacted HTML summary")
    report.add_argument("id")
    report.add_argument("--out", type=Path, required=True)
    for command in ("resources", "assess"):
        pick = sub.add_parser(command)
        for option in ("namespace", "name", "kind", "label"):
            pick.add_argument("--" + option, action="append", default=[])
        if command == "assess":
            pick.add_argument(
                "--all",
                action="store_true",
                help="Include all in-scope resources when unfiltered",
            )
            pick.add_argument(
                "--preview", action="store_true", help="Print targets without starting"
            )
            pick.add_argument(
                "--batches",
                action="store_true",
                help="Split a large selection into successive windows",
            )
            pick.add_argument(
                "--duration", type=int, choices=[30, 60, 300, 900], default=60
            )
            pick.add_argument(
                "--http-path",
                default="",
                help="Use an approved Service GET path instead of status",
            )
            pick.add_argument("--out")
            pick.add_argument(
                "--gate", choices=("target", "regression", "observe"), default="observe"
            )
            pick.add_argument("--timeout", type=int, default=1200)
    sub.add_parser("runtime")
    sub.add_parser("snapshot")
    group = sub.add_parser("fleet")
    group.add_argument(
        "--member",
        action="append",
        required=True,
        help="name=local_port, requires AG_NAME_TOKEN",
    )
    group.add_argument("--out", default="fleet.json")
    group.add_argument(
        "--max-age", type=int, default=86400, help="Maximum evidence age in seconds"
    )
    group.add_argument("--profile", help="Gate the fleet on this exact profile ID")
    diff = sub.add_parser("diff")
    diff.add_argument("before", type=Path)
    diff.add_argument("after", type=Path)
    for mode in ("run", "fixture"):
        cmd = sub.add_parser(mode)
        if mode == "fixture":
            cmd.set_defaults(profile="fixture")
            cmd.add_argument("--kubeconfig", help="Path to one isolated lab kubeconfig")
            for opt in ("namespace", "context", "release"):
                cmd.add_argument("--" + opt, required=True)
        else:
            cmd.add_argument("profile")
        cmd.add_argument("--out")
        cmd.add_argument(
            "--gate", choices=("target", "regression", "observe"), default="observe"
        )
        cmd.add_argument("--timeout", type=int, default=610000)
    verify_cmd = sub.add_parser("verify")
    verify_cmd.add_argument("report", type=Path)
    verify_cmd.add_argument("--key", required=True, type=Path)
    export = sub.add_parser("export")
    export.add_argument("id")
    export.add_argument("--out")
    args = parser.parse_args()
    if args.cmd == "continuity":
        if args.max_age < 1 or (args.require_hours and not args.profile):
            parser.error("Use a positive max-age and specify --profile with --require-hours")
        if args.out:
            body = api(args.port, "continuity/report")
            with args.out.open("xb") as file:
                file.write(body)
            print("Saved internal report", args.out)
        if args.profile or not args.out:
            doc = api(args.port, "continuity")
            if not args.profile:
                print(json.dumps(doc, indent=2))
                return 0
            code, message = continuity_gate(doc, args.profile, args.require_hours, args.max_age)
            print(args.profile, message)
            return code
        return 0
    if args.cmd in ("resources", "assess"):
        return resource_command(args)
    if args.cmd == "fleet":
        return fleet(args)
    if args.cmd == "diff":
        before, after = [
            json.loads(path.read_bytes()) for path in (args.before, args.after)
        ]
        if before["namespace"] != after["namespace"] or any(
            d["state"] != "ready" for d in [before, after]
        ):
            raise ValueError(
                "two complete inventories from the same namespace are required"
            )

        def edges(d):
            return {
                (w["kind"], w["name"], t["kind"], t["name"])
                for w in d["workloads"]
                for t in w["targets"]
            }

        a, b = edges(before), edges(after)
        print(json.dumps({"added": sorted(b - a), "removed": sorted(a - b)}, indent=2))
        return 1 if b - a else 0
    if args.cmd == "verify":
        ok = verify(json.loads(args.report.read_bytes()), args.key.read_bytes())
        print("Verified" if ok else "Invalid evidence")
        return 0 if ok else 1
    if args.cmd == "report":
        if not re.fullmatch("[0-9a-f]{16}", args.id):
            raise ValueError("invalid ID")
        body = api(args.port, "runs/" + args.id + "/report")
        with args.out.open("xb") as f:
            f.write(body)
        print("Saved", args.out)
        return 0
    if args.cmd in ("status", "inventory", "runtime", "snapshot", "guide", "activity"):
        print(
            json.dumps(
                api(args.port, "overview" if args.cmd == "status" else args.cmd),
                indent=2,
            )
        )
        return 0
    if args.cmd == "export":
        if not re.fullmatch("[0-9a-f]{16}", args.id):
            raise ValueError("invalid ID")
        save(api(args.port, "runs/" + args.id + "/evidence"), args.out)
        return 0
    return run(args, Fixture(args) if args.cmd == "fixture" else None)


if __name__ == "__main__":

    def interrupt(*args):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupt)
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except (
        RuntimeError,
        ValueError,
        OSError,
        KeyError,
        StopIteration,
        subprocess.TimeoutExpired,
    ) as exc:
        print("Error:", exc, file=sys.stderr)
        sys.exit(2)
