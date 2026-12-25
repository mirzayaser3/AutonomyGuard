#!/usr/bin/env python3
"""Serve an inventory locally or synchronize it to one private Helm console."""
import argparse
import base64
import concurrent.futures
import fnmatch
import http.client
import json
import os
import secrets
import select
import signal
import subprocess as sp
import sys
import threading
import time
from pathlib import Path
from contextlib import contextmanager
from urllib.parse import urlencode

import fleet

CHART = Path(__file__).resolve().parents[1] / "charts/autonomyguard-console"
sys.path.insert(0, str(CHART / "app"))
import hub

RELEASE = "ag-console"


def workload(item, kind):
    spec, status = item.get("spec") or {}, item.get("status") or {}
    generation = item["metadata"].get("generation")
    if (item["metadata"].get("deletionTimestamp") or generation is None or
            status.get("observedGeneration", -1) < generation):
        return "unknown"
    if kind == "DaemonSet":
        desired = status.get("desiredNumberScheduled", 0)
        ready = status.get("numberReady", 0)
    else:
        desired = spec.get("replicas", 1)
        ready = status.get("readyReplicas", 0)
    return "unknown" if not desired else "ready" if ready >= desired else "degraded"


def pages(site, path):
    token, seen = "", set()
    for _ in range(500):
        fleet.need(not fleet.STOP.is_set(), "Stopping")
        query = urlencode({"limit": 100, "continue": token})
        doc = fleet.kubectl(["--context=" + site["name"], "--request-timeout=15s",
                             "get", "--raw=" + path + "?" + query], 22)
        yield from doc["items"]
        token = doc["metadata"].get("continue", "")
        if not token:
            return
        fleet.need(token not in seen, "Repeated page")
        seen.add(token)
    raise OverflowError()


def uid(item):
    return fleet.digest(item["metadata"]["uid"])[:32]


def services(site, scope):
    selected, ready, unclear = {}, set(), set()
    for svc in pages(site, "/api/v1/" + scope + "services"):
        m, spec = svc["metadata"], svc["spec"]
        key = (m["namespace"], m["name"])
        selected[key] = (m["uid"], uid(svc))
        if (m.get("deletionTimestamp") or not spec.get("selector") or
                spec.get("publishNotReadyAddresses") or spec.get("type") == "ExternalName"):
            unclear.add(key)
        if len(selected) > 10000:
            raise OverflowError()
    if selected:
        for sl in pages(site, "/apis/discovery.k8s.io/v1/" + scope + "endpointslices"):
            m = sl["metadata"]
            key = (m["namespace"], (m.get("labels") or {}).get("kubernetes.io/service-name"))
            if key not in selected or m.get("deletionTimestamp"):
                continue
            if not any(o.get("kind") == "Service" and o.get("uid") == selected[key][0]
                       for o in m.get("ownerReferences") or []):
                unclear.add(key)
                continue
            for ep in sl.get("endpoints") or []:
                c = ep.get("conditions") or {}
                if c.get("terminating"):
                    continue
                if c.get("ready") is True and ep.get("addresses"):
                    ready.add(key)
                elif c.get("ready") is None:
                    unclear.add(key)
    for (ns, name), (_, key) in selected.items():
        state = "unknown" if (ns, name) in unclear else "ready" if (ns, name) in ready else "degraded"
        yield [ns, "Service", name, key, state]


def scan(site, args, current):
    at = int(time.time())
    def result(rows, error=""):
        return dict(id=site["id"], name=site["name"], at=at, rows=rows, error=error)
    if current.get(site["name"]) != site["server"]:
        return result([], "changed")
    try:
        rows = []
        for namespace in args.namespace or [None]:
            scope = "namespaces/" + namespace + "/" if namespace else ""
            for kind in hub.KINDS[:3]:
                for item in pages(site, "/apis/apps/v1/" + scope + kind.lower() + "s"):
                    m = item["metadata"]
                    fleet.need(not namespace or namespace == m["namespace"], "Scope changed")
                    rows.append([m["namespace"], kind, m["name"], uid(item), workload(item, kind)])
                    if len(rows) > 10000:
                        raise OverflowError()
            if args.services:
                rows.extend(services(site, scope))
            if len(rows) > 10000:
                raise OverflowError()
            fleet.need(not namespace or all(row[0] in args.namespace for row in rows), "Scope changed")
        return result(sorted(rows))
    except OverflowError:
        return result([], "too large")
    except Exception:
        return result([], "unavailable")


def inventory(args):
    mapping = fleet.contexts()
    names = sorted(n for n in mapping if any(fnmatch.fnmatchcase(n, p) for p in args.match))
    fleet.need(1 <= len(names) <= 2000, "Select between 1 and 2,000 trusted contexts.")
    fleet.need(all(mapping[n] and hub.safe(n, r"[^\x00-\x1f\x7f]{1,512}") for n in names)
               and len({mapping[n] for n in names}) == len(names),
               "Insecure, invalid or duplicate cluster endpoint. Narrow the match.")
    return [dict(name=n, id=fleet.digest([n, mapping[n]])[:32], server=mapping[n]) for n in names]


def collect(args, sites):
    started = int(time.time())
    try:
        mapping = fleet.contexts()
    except Exception:
        mapping = {}
    data, count, size = [], 0, 0
    # Keep only a bounded window of futures, including when a cluster is slow.
    waiting = iter(sites)
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        active = set()
        while not fleet.STOP.is_set():
            while len(active) < args.workers:
                site = next(waiting, None)
                if site is None:
                    break
                active.add(pool.submit(scan, site, args, mapping))
            if not active:
                break
            done, active = concurrent.futures.wait(active, return_when=concurrent.futures.FIRST_COMPLETED)
            for future in done:
                result = future.result()
                count += len(result["rows"])
                size += len(json.dumps(result, separators=(",", ":")))
                fleet.need(count <= hub.MAX_ROWS and size <= hub.MAX_BYTES,
                           "Snapshot too big. Narrow scope or run separate consoles.")
                data.append(result)
    data.sort(key=lambda s: s["name"])
    if fleet.STOP.is_set():
        raise InterruptedError()
    doc = dict(version=1, started=started, sites=data)
    raw = json.dumps(doc, separators=(",", ":")).encode()
    fleet.need(len(raw) <= hub.MAX_BYTES and sum(len(s["rows"]) for s in data) <= hub.MAX_ROWS,
               "Snapshot too big. Narrow scope or run separate consoles.")
    print(f'{len(data)} clusters, {sum(len(s["rows"]) for s in data)} applications, '
          f'{sum(bool(s["error"]) for s in data)} unavailable', flush=True)
    return raw, all(s["rows"] and not s["error"] for s in data)


def sync(args, sites, publish):
    while not fleet.STOP.is_set():
        try:
            raw, complete = collect(args, sites)
            publish(raw)
            if args.once:
                return 0 if complete else 2
        except InterruptedError:
            break
        except ConnectionError:
            print("Tunnel lost. Restart the collector to reconnect.", file=sys.stderr)
            return 2
        except Exception as exc:
            print("Sync failed. Check scope, access, size, clock and tunnel.",
                  type(exc).__name__, file=sys.stderr, flush=True)
            if args.once:
                return 2
        fleet.STOP.wait(args.interval)
    return 0


@contextmanager
def bridge(args):
    """Use one explicitly selected management cluster. No spoke writes."""
    context, ns = args.hub_context, args.hub_namespace
    fleet.need(fleet.contexts().get(context), "Select a trusted HTTPS hub context.")
    kubectl = ["kubectl", "--context=" + context, "-n", ns]
    if args.install:
        sp.run(["helm", "install", RELEASE, str(CHART), "--kube-context", context,
                "--namespace", ns, "--create-namespace", "--atomic", "--wait", "--timeout", "4m"],
               check=True, timeout=520)
    # A runner may use only the publisher file, without permission to read the viewer key.
    if args.publisher_file:
        fleet.need(args.publisher_file.stat().st_mode & 0o007 == 0, "Protect the publisher file.")
        token = args.publisher_file.read_text().strip()
    else:
        data = fleet.kubectl([*kubectl[1:], "get", "secret", RELEASE + "-keys", "-o", "json"])["data"]
        token = base64.b64decode(data["publisher"]).decode().strip()
        if sys.stdout.isatty():
            view = base64.b64decode(data["viewer"]).decode().strip()
            fleet.need(hub.safe(view, r"[a-zA-Z0-9_-]{32,128}"), "Invalid viewer key.")
            print("Viewer key:", view)
    fleet.need(hub.safe(token, r"[a-zA-Z0-9_-]{32,128}"), "Invalid publisher key.")
    with sp.Popen([*kubectl, "port-forward", "--address=127.0.0.1", "svc/" + RELEASE,
                   f"{args.port}:8080"], stdout=sp.PIPE, stderr=sp.DEVNULL, stdin=sp.DEVNULL) as p:
        try:
            fleet.need(select.select([p.stdout], [], [], 30)[0] and
                       p.stdout.readline(256).startswith(f"Forwarding from 127.0.0.1:{args.port} ".encode()),
                       "Port-forward unavailable. Check permissions or choose another port.")
            threading.Thread(target=drain, args=(p.stdout,),
                             daemon=True).start()
            def publish(raw):
                if p.poll() is not None:
                    raise ConnectionError("Tunnel closed")
                conn = http.client.HTTPConnection("127.0.0.1", args.port, timeout=100)
                try:
                    conn.request("POST", "/api/inventory", raw,
                                 {"Content-Type": "application/json", "Authorization": "Bearer " + token})
                    fleet.need(conn.getresponse().status == 204, "Upload rejected")
                finally:
                    conn.close()
            yield publish
        finally:
            p.terminate()
            try:
                p.wait(4)
            except sp.TimeoutExpired:
                p.kill()


def drain(stream):
    while stream.read(4096):
        pass


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--match", action="append", required=True, help="Trusted context glob. Repeat to combine.")
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--namespace", action="append")
    scope.add_argument("--all-namespaces", action="store_true")
    parser.add_argument("--services", action="store_true", help="Also list Services and EndpointSlices")
    parser.add_argument("--workers", type=int, default=8, choices=range(1, 33), metavar="1..32")
    parser.add_argument("--interval", type=int, default=60, help="Seconds after each scan")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--hub-context", help="Forward to an existing ag-console Helm release")
    parser.add_argument("--hub-namespace", default="autonomyguard")
    parser.add_argument("--publisher-file", type=Path)
    parser.add_argument("--install", action="store_true", help="First Helm install into --hub-context")
    parser.add_argument("--once", action="store_true", help="Publish once for a scheduled job")
    parser.add_argument("--list", action="store_true", help="Preview context selection without scanning")
    args = parser.parse_args()
    if not args.hub_context and (args.install or args.once or args.publisher_file):
        parser.error("--install, --once and --publisher-file require --hub-context")
    if args.namespace and (len(set(args.namespace)) != len(args.namespace) or
                           not all(hub.safe(n, hub.DNS) for n in args.namespace)):
        parser.error("Use distinct namespace names.")
    if not (1024 <= args.port <= 65535 and 15 <= args.interval <= 3600 and hub.safe(args.hub_namespace, hub.DNS)):
        parser.error("Invalid port, interval or hub namespace.")
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: fleet.STOP.set())
    try:
        sites = inventory(args)
        if args.list:
            print("\n".join(s["name"] for s in sites))
            return 0
        url = f"http://127.0.0.1:{args.port}"
        if args.hub_context:
            with bridge(args) as publish:
                if not args.once:
                    print("Console", url, flush=True)
                return sync(args, sites, publish)
        fleet.need(sys.stdout.isatty(), "Start local mode in a private terminal to display the viewer key.")
        key = secrets.token_hex(24)
        store = hub.Store()
        with hub.HTTP(("127.0.0.1", args.port), store, key, secrets.token_hex(24),
                      max(300, args.interval * 3)) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            print("Console", url, "\nViewer key:", key, flush=True)
            try:
                return sync(args, sites, store.replace)
            finally:
                server.shutdown()
    except fleet.Problem as exc:
        print(exc, file=sys.stderr)
    except (OSError, ValueError, KeyError, TypeError, sp.SubprocessError) as exc:
        print("Check configuration, permissions and installed tools.", type(exc).__name__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
