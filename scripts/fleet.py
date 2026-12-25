#!/usr/bin/env python3
"""Read Service readiness or coordinate AutonomyGuard observations across explicit contexts."""
import argparse
import concurrent.futures as futures
import fnmatch
import hashlib
import http.client
import json
import os
import re
import select
import signal
import stat
import subprocess as sp
import sys
import tempfile
import threading
import time
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import fleet_report

SCHEMA = "autonomyguard.operations/v1"
DNS = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
ID = r"[0-9a-f]{32}"
STOP = threading.Event()


class Problem(Exception):
    """Only these deliberately generic messages may appear in reports."""


def need(test, message):
    if not test:
        raise Problem(message)


def string(value, pattern):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def age(timestamp):
    return (datetime.now(timezone.utc) - datetime.fromisoformat(timestamp)).total_seconds()


def write(path, data):
    raw = data if isinstance(data, str) else json.dumps(data, separators=(",", ":"), allow_nan=False)
    with path.open("x", encoding="utf-8") as f:
        f.write(raw + "\n")


def kubectl(arguments, timeout=30):
    """Limit subprocesses, avoid shells and never retain credential-plugin output."""
    with tempfile.TemporaryFile() as output:
        p = sp.run(["kubectl", *arguments], stdout=output, stderr=sp.DEVNULL,
                   stdin=sp.DEVNULL, timeout=timeout)
        need(p.returncode == 0, "kubectl failed or access denied")
        need(output.tell() <= 32 * 1024 * 1024, "Response too large")
        output.seek(0)
        return json.load(output)


def contexts():
    cfg = kubectl(["config", "view", "-o", "json"])
    servers = {row["name"]: row["cluster"] for row in cfg.get("clusters") or []}
    result = {}
    for entry in cfg.get("contexts") or []:
        current = servers[entry["context"]["cluster"]]
        address = current.get("server", "")
        if current.get("insecure-skip-tls-verify") or urlsplit(address).scheme != "https":
            result[entry["name"]] = None
            continue
        result[entry["name"]] = digest(address.rstrip("/"))
    return result


def selection(config, mapping):
    need(set(config) == {"sites", "namespaces", "labels", "minimum", "agentNamespace",
                         "agentService"}, "Unexpected inventory fields")
    ns = config["namespaces"]
    need(isinstance(ns, list) and 1 <= len(ns) <= 32 and
         all(string(x, DNS) for x in ns) and len(ns) == len(set(ns)), "Invalid namespaces")
    labels = config["labels"]
    need(isinstance(labels, dict) and len(labels) <= 16 and all(
        string(k, r"(?:[a-z0-9][a-z0-9.-]{0,251}/)?[A-Za-z0-9][A-Za-z0-9_.-]{0,62}") and
        string(v, r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}") for k, v in labels.items()),
        "Invalid exact label selectors")
    need(type(config["minimum"]) is int and 1 <= config["minimum"] <= 10000 and
         all(string(config[k], DNS) for k in ("agentNamespace", "agentService")),
         "Set a positive minimum and valid agent names")
    sites = config["sites"]
    need(isinstance(sites, list) and 1 <= len(sites) <= 2000, "Select 1 to 2000 contexts")
    ids, servers = set(), set()
    for site in sites:
        need(set(site) == {"id", "context", "serverHash"} and string(site["id"], DNS)
             and string(site["context"], r"[^\x00-\x1f\x7f]{1,512}")
             and string(site["serverHash"], r"[a-f0-9]{64}"), "Invalid context entry")
        need(site["id"] not in ids and site["serverHash"] not in servers, "Duplicate cluster or ID")
        ids.add(site["id"])
        servers.add(site["serverHash"])
        need(mapping.get(site["context"]) == site["serverHash"],
             "Missing, changed or insecure kubeconfig context. Review inventory again.")
    return sites


def generate(args):
    mapping = contexts()
    names = sorted(n for n in mapping if fnmatch.fnmatchcase(n, args.match))
    need(all(mapping[n] for n in names), "The context pattern includes an insecure API server")
    sites = [dict(id=n if string(n, DNS) else "site-" + digest(n)[:16],
                  context=n, serverHash=mapping[n]) for n in names]
    labels = {}
    for label in args.label:
        k, sep, v = label.partition("=")
        need(sep and k not in labels, "Use distinct key=value labels")
        labels[k] = v
    result = dict(sites=sites, namespaces=args.namespace, labels=labels, minimum=args.minimum,
                  agentNamespace=args.agent_namespace, agentService=args.agent_service)
    selection(result, mapping)
    if args.partition_size:
        need(1 <= args.partition_size <= 2000, "Invalid partition size")
        args.out.mkdir(mode=0o700,parents=True,exist_ok=False)
        for i in range(0,len(sites),args.partition_size):
            write(args.out / f"part-{1+i//args.partition_size:04d}.json",
                  dict(result,sites=sites[i:i+args.partition_size]))
    else:
        write(args.out, result)
    print(f"Selected {len(sites)} HTTPS contexts. Review {args.out} before use.")


def pages(site, path, selector=""):
    token, seen = "", set()
    for _ in range(100):
        need(not STOP.is_set(), "Stopped")
        query = urlencode({"limit": 200, "continue": token, "labelSelector": selector})
        obj = kubectl(["--context=" + site["context"], "--request-timeout=15s",
                       "get", "--raw=" + path + "?" + query], 22)
        need(isinstance(obj["items"], list), "Bad Kubernetes response")
        yield from obj["items"]
        token = obj["metadata"].get("continue", "")
        if not token:
            return
        need(token not in seen, "Repeated continuation token")
        seen.add(token)
    raise Problem("Pagination limit reached. Narrow the namespaces.")


def scan(site, config):
    """Service readiness only. Read two paged collections per namespace."""
    rows = []
    selector = ",".join(k + "=" + v for k, v in sorted(config["labels"].items()))
    for ns in config["namespaces"]:
        services = {}
        for svc in pages(site, f"/api/v1/namespaces/{ns}/services", selector):
            m, spec = svc["metadata"], svc["spec"]
            name = m["name"]
            need(m["namespace"] == ns and string(name, DNS) and name not in services
                 and all((m.get("labels") or {}).get(k) == v for k, v in config["labels"].items()),
                 "Unexpected service identity or selector")
            unknown = bool(m.get("deletionTimestamp") or spec.get("publishNotReadyAddresses") or
                           spec.get("type") == "ExternalName" or not spec.get("selector"))
            services[name] = (m["uid"], unknown)
            need(len(rows) + len(services) <= 10000, "Too many services")
        if not services:
            continue
        ready, unclear = set(), set()
        for sl in pages(site, f"/apis/discovery.k8s.io/v1/namespaces/{ns}/endpointslices"):
            m = sl["metadata"]
            need(m["namespace"] == ns, "Unexpected slice namespace")
            name = (m.get("labels") or {}).get("kubernetes.io/service-name")
            if name not in services or m.get("deletionTimestamp"):
                continue
            if not any(o.get("kind") == "Service" and o.get("uid") == services[name][0]
                       for o in m.get("ownerReferences") or []):
                unclear.add(name)
                continue
            for endpoint in sl.get("endpoints") or []:
                c = endpoint.get("conditions") or {}
                if c.get("terminating") is True:
                    continue
                if c.get("ready") is True and endpoint.get("addresses"):
                    ready.add(name)
                elif c.get("ready") is None:
                    unclear.add(name)
        for name, (_, unknown) in sorted(services.items()):
            status = ("unknown" if unknown else "pass" if name in ready
                      else "unknown" if name in unclear else "fail")
            rows.append([ns + "/" + name, status])
    need(len(rows) >= config["minimum"], "Below minimum service count")
    return dict(rows=rows)


@contextmanager
def connection(site, config, tokens):
    """One local port-forward per active cluster, with no Secret or exec privileges."""
    file = tokens / site["id"]
    meta = file.stat()
    need(stat.S_ISREG(meta.st_mode) and meta.st_size <= 512 and meta.st_mode & 0o007 == 0,
         "Use a private token file")
    token = file.read_bytes().strip()
    need(re.fullmatch(rb"[!-~]{32,256}", token), "Invalid token file")
    cmd = ["kubectl", "--context=" + site["context"], "-n", config["agentNamespace"],
           "port-forward", "--address=127.0.0.1", "svc/" + config["agentService"], ":8080"]
    with sp.Popen(cmd, stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.DEVNULL) as p:
        try:
            need(select.select([p.stdout], [], [], 25)[0], "Port-forward timed out")
            match = re.match(rb"Forwarding from 127\.0\.0\.1:(\d+) -> 8080", p.stdout.readline(256))
            need(match, "Could not forward the agent service")
            port = int(match[1])
            # kubectl logs a line for every connection. A full pipe stalls long runs.
            def drain():
                while p.stdout.read(4096):
                    pass
            reader = threading.Thread(target=drain, daemon=True)
            reader.start()

            def api(path, body=None):
                need(p.poll() is None, "Port-forward ended")
                need(body is None or path == "assess", "Only observation allowed")
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=50)
                try:
                    c.request("GET" if body is None else "POST", "/api/" + path,
                              None if body is None else json.dumps(body),
                              {"Authorization": b"Bearer " + token, "Content-Type": "application/json"})
                    r = c.getresponse()
                    need(r.status in (200, 202), f"Agent HTTP {r.status}")
                    raw = r.read(32 * 1024 * 1024 + 1)
                    need(len(raw) <= 32 * 1024 * 1024, "Oversize agent response")
                    return json.loads(raw)
                finally:
                    c.close()
            yield api
        finally:
            p.terminate()
            try:
                p.wait(5)
            except sp.TimeoutExpired:
                p.kill()
                p.wait()
            if "reader" in locals():
                reader.join(2)


def snapshot(api):
    s = api("snapshot")
    need(s["schema"] == "autonomyguard.site/v1" and string(s["installation"], ID),
         "Installation unavailable")
    return s


def collect(api, profile, max_age):
    site = snapshot(api)
    matches = [r for r in site["results"] if r["profile"] == profile]
    need(len(matches) == 1, "Profile missing or ambiguous")
    r = matches[0]
    need(r.get("verified") is True and r.get("status") in ("pass", "fail") and
         string(r["signature"], r"[a-f0-9]{64}") and 0 <= age(r["ended"]) <= max_age,
         "Evidence missing, stale or unverified")
    return dict(installation=site["installation"], signature=r["signature"],
                ended=r["ended"], rows=[[profile, r["status"]]], firstFailure=r.get("firstFailure"))


def plan(api, config, path):
    installation = snapshot(api)["installation"]
    doc = api("resources/refresh")
    need(doc["state"] == "ready" and not doc["errors"], "Partial or disabled discovery")
    need(not path or path in doc["httpPaths"], "Path not allowed by agent")
    targets = []
    for r in doc["items"]:
        if r["kind"] != "Service" or r["namespace"] not in config["namespaces"]:
            continue
        if not all(r["labels"].get(k) == v for k, v in config["labels"].items()):
            continue
        need(string(r["id"], ID) and string(r["name"], DNS), "Invalid service record")
        need(not path or r.get("http"), "Ineligible HTTP route in selection")
        targets.append([r["namespace"] + "/" + r["name"], r["id"], r["http"] if path else ""])
    need(config["minimum"] <= len(targets) <= 10000, "Service count outside bounds")
    need(len({t[0] for t in targets}) == len({t[1] for t in targets}) == len(targets),
         "Duplicate service identity")
    return dict(installation=installation, targets=sorted(targets))


def assess(api, config, spec, approved, checkpoint):
    path, duration = spec["path"], spec["duration"]
    need(plan(api, config, path) == approved, "Changed selection or installation. Replan.")
    targets = approved["targets"]
    width = 8 if path else 100
    rows, runs = [], []
    for offset in range(0, len(targets), width):
        need(not STOP.is_set(), "Stopped")
        batch = targets[offset:offset + width]
        if offset:
            need(plan(api, config, path) == approved, "Changed during run. Replan.")
        body = dict(ids=[t[1] for t in batch], duration=duration, httpPath=path)
        checkpoint(dict(offset=offset, state="submitting", runs=runs))
        # Never retry a submission. A lost response could represent a running job.
        rid = api("assess", body)["id"]
        need(string(rid, r"[a-f0-9]{16}"), "Invalid run identifier")
        runs.append(rid)
        checkpoint(dict(offset=offset, state="submitted", runs=runs))
        deadline = time.monotonic() + duration + 120
        STOP.wait(max(0, duration - 2))
        while True:
            need(not STOP.is_set(), "Stopped")
            need(time.monotonic() < deadline, "Run timed out")
            doc = api("runs/" + rid)
            report = doc["report"]
            if report["status"] != "running":
                break
            STOP.wait(2)
        p = report["profile"]
        need(doc.get("verified") is True and report["phase"] == "complete" and
             report["id"] == rid and report["installation"] == approved["installation"] and
             p["mode"] == "observe" and p["duration"] == duration and
             p["source"] == ("http" if path else "status") and
             p["dependency"] == (path or "Kubernetes API"), "Incomplete or mismatched run")
        evidence = {r["resourceId"]: r["outcome"] for r in report["results"]}
        need(len(report["results"]) == len(batch) and set(evidence) == set(body["ids"]),
             "Wrong evidence coverage")
        rows.extend([name, evidence[uid]] for name, uid, _ in batch)
        checkpoint(dict(offset=offset, state="verified", runs=runs, rows=rows))
    return dict(installation=approved["installation"], rows=rows, runs=runs)


def execute(sites, worker, jobs, budget, out, canary=False):
    """Bound the number of active clusters. Never enqueue another wave after a trip."""
    results = {}
    pending = iter(sites)
    remaining = 500000
    bad = 0

    def one(site):
        try:
            result = worker(site)
            states = [value for _, value in result.get("rows", [])]
            need(all(v in ("pass", "fail", "unknown") for v in states), "Bad result")
            status = "unknown" if "unknown" in states else "fail" if "fail" in states else "pass"
        except Problem as ex:
            result, status = {"error": str(ex)}, "unknown"
        except Exception as ex:
            # Payloads, kubeconfig contexts, paths and tokens must not enter the output.
            result, status = {"error": type(ex).__name__}, "unknown"
        return dict(id=site["id"], status=status, finished=now(), **result)

    with futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        active = {}
        while not STOP.is_set() or active:
            slots = 1 if canary and not results else jobs
            while not STOP.is_set() and (not budget or bad < budget) and len(active) < slots:
                site = next(pending, None)
                if site is None:
                    break
                active[pool.submit(one, site)] = site
            if not active:
                break
            done, _ = futures.wait(active, timeout=1, return_when=futures.FIRST_COMPLETED)
            for task in done:
                active.pop(task)
                item = task.result()
                count = len(item.get("rows", item.get("targets", [])))
                if count > remaining:
                    item = dict(id=item["id"], status="unknown", error="Report exceeds 500000 rows. Partition the inventory.")
                    budget = 1
                else:
                    remaining -= count
                if item["status"] != "pass":
                    bad += 1
                    if canary and not results:
                        budget = 1
                results[item["id"]] = item
                write(out / (item["id"] + ".json"), item)
                if len(results) % 25 == 0:
                    print(f"{len(results)} of {len(sites)} clusters completed", flush=True)
    return [results.get(s["id"], dict(id=s["id"], status="unknown", error="Not started"))
            for s in sites]


def verdict(items, max_age=None):
    counts = Counter(i["installation"] for i in items if "installation" in i)
    signatures = {i["signature"] for i in items if "signature" in i}
    for item in items:
        issue = None
        if counts.get(item.get("installation"), 0) > 1:
            issue = "Repeated installation identity"
        if max_age is not None and "signature" in item:
            if len(signatures) != 1:
                issue = "Incompatible profile definitions"
            elif not 0 <= age(item["ended"]) <= max_age:
                issue = "Evidence expired during collection"
        if issue:
            item.update(status="unknown", error=issue)
    states = Counter(i["status"] for i in items)
    return 2 if not items or states["unknown"] else 1 if states["fail"] else 0


def validate_plan(saved, config, approval):
    need(string(approval, r"[a-f0-9]{64}") and approval == digest(saved), "Approval digest mismatch")
    need(saved["schema"] == SCHEMA and saved["command"] == "plan" and saved["exit"] == 0
         and saved["inventory"] == digest(config) and 0 <= age(saved["started"]) <= 3600,
         "Stale, incomplete or incompatible plan")
    need([s["id"] for s in saved["sites"]] == [s["id"] for s in config["sites"]] and
         all(s["status"] == "pass" and s["targets"] for s in saved["sites"]) and
         len({s["installation"] for s in saved["sites"]}) == len(saved["sites"]),
         "Plan coverage changed")
    path = saved["spec"]["path"]
    need((not path or (string(path, r"/[a-zA-Z0-9_/-]{0,119}") and "//" not in path))
         and saved["spec"]["duration"] in (30, 60, 300, 900), "Invalid plan settings")
    return {s["id"]: dict(installation=s["installation"], targets=s["targets"])
            for s in saved["sites"]}


def dispatch(args):
    if args.cmd == "init":
        generate(args)
        return 0
    config = json.loads(args.inventory.read_text())
    sites = selection(config, contexts())
    started, spec = now(), {}
    if args.cmd == "plan":
        spec = dict(path=args.http_path, duration=args.duration)
        need(not args.http_path or (string(args.http_path, r"/[a-zA-Z0-9_/-]{0,119}") and
                                    "//" not in args.http_path), "Invalid path")
    if args.cmd == "run":
        saved = json.loads(args.plan.read_text())
        approved = validate_plan(saved, config, args.approve)
        spec = saved["spec"]
    if args.cmd == "collect":
        need(string(args.profile, r"[a-z][a-z0-9-]{0,63}") and 1 <= args.max_age <= 604800,
             "Invalid profile or freshness window")
        spec = dict(profile=args.profile, maxAge=args.max_age)
    need(1 <= args.workers <= 32 and 0 <= args.stop_after <= 2000, "Invalid fan-out or stop budget")
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    detail = args.out / "sites"
    detail.mkdir(mode=0o700)
    if args.cmd == "run":
        (args.out / "journal").mkdir(mode=0o700)
        # Exclusive on the shared plan directory. A copied plan is a separate trust boundary.
        write(args.plan.with_name(".used-" + args.approve), dict(started=started))

    def worker(site):
        if args.cmd == "scan":
            return scan(site, config)
        with connection(site, config, args.tokens) as api:
            if args.cmd == "collect":
                return collect(api, args.profile, args.max_age)
            if args.cmd == "plan":
                return plan(api, config, args.http_path)

            def checkpoint(obj):
                with (args.out / "journal" / (site["id"] + ".jsonl")).open("a") as log:
                    log.write(json.dumps(obj) + "\n")
                    log.flush()
                    os.fsync(log.fileno())
            return assess(api, config, spec, approved[site["id"]], checkpoint)

    items = execute(sites, worker, args.workers, args.stop_after, detail, args.cmd == "run")
    code = verdict(items, args.max_age if args.cmd == "collect" else None)
    if STOP.is_set():
        code = 2
    report = dict(schema=SCHEMA, command=args.cmd, inventory=digest(config), started=started,
                  finished=now(), spec=spec, sites=items, exit=code)
    if args.cmd == "run":
        report["approvedPlan"] = args.approve
    write(args.out / "fleet.json", report)
    write(args.out / "index.html", fleet_report.render(report))
    print(dict(Counter(i["status"] for i in items)), args.out / "index.html")
    if args.cmd == "plan" and code == 0:
        print("Review the plan, then use --approve", digest(report))
    return code


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    init = sub.add_parser("init", help="Build an explicit inventory from trusted kubeconfig contexts")
    init.add_argument("--match", required=True, help="Context glob")
    init.add_argument("--namespace", action="append", required=True)
    init.add_argument("--label", action="append", default=[])
    init.add_argument("--minimum", type=int, default=1)
    init.add_argument("--partition-size", type=int, default=0, help="Write disjoint inventories into a new directory")
    init.add_argument("--agent-namespace", default="autonomyguard")
    init.add_argument("--agent-service", default="guard-ag")
    init.add_argument("--out", type=Path, required=True)
    for name, purpose in [
        ("scan", "Read Service and EndpointSlice readiness without an agent"),
        ("plan", "Review the exact services and approved GET routes on installed agents"),
        ("run", "Observe a reviewed plan, starting with the first cluster"),
        ("collect", "Compare existing evidence from the same profile across installations"),
    ]:
        cmd = sub.add_parser(name, help=purpose)
        cmd.add_argument("inventory", type=Path)
        cmd.add_argument("--out", type=Path, required=True, help="New private output directory")
        cmd.add_argument("--workers", type=int, default=8)
        cmd.add_argument("--stop-after", type=int, default=3 if name == "run" else 0,
                         help="Stop scheduling after N nonpassing sites. 0 disables the budget.")
        if name != "scan":
            cmd.add_argument("--tokens", type=Path, required=True)
        if name == "collect":
            cmd.add_argument("--profile", required=True)
            cmd.add_argument("--max-age", type=int, default=86400)
        if name == "plan":
            cmd.add_argument("--http-path", default="")
            cmd.add_argument("--duration", type=int, default=30, choices=[30, 60, 300, 900])
        if name == "run":
            cmd.add_argument("--plan", type=Path, required=True)
            cmd.add_argument("--approve", required=True)
    args = parser.parse_args()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: STOP.set())
    try:
        return dispatch(args)
    except Problem as e:
        print(e, file=sys.stderr)
    except (OSError, KeyError, TypeError, ValueError, sp.SubprocessError) as e:
        print("Check input, output directory and access.", type(e).__name__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
