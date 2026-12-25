"""Offline fixture for the fleet read path. No network, kubectl, credentials or real clusters."""
import argparse
import json
import os
import resource
import sys
import threading
import time
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT / "scripts"))
import fleet


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clusters", type=int, default=300)
    parser.add_argument("--services", type=int, default=500)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not (3 <= args.clusters <= 2000 and 3 <= args.services <= 10000
            and args.clusters * args.services <= 500000 and 1 <= args.workers <= 32):
        parser.error("Use 3 to 2,000 clusters, 3 to 10,000 services, at most 500,000 total and 1 to 32 workers")
    os.umask(0o077)
    args.out.mkdir(mode=0o700,parents=True,exist_ok=False)
    sites = [dict(id=f"fixture-{i:04d}",context=f"fixture-{i:04d}",serverHash=fleet.digest(i))
             for i in range(args.clusters)]
    cfg = dict(sites=sites, namespaces=["shop"], labels={"scope":"fixture"},
               minimum=args.services,agentNamespace="autonomyguard",agentService="guard-ag")
    inventory = args.out / "fixture.json"
    fleet.write(inventory,cfg)
    serving = {s["context"]:s["serverHash"] for s in sites}
    counters = dict(calls=0,active=0,peak=0)
    lock = threading.Lock()

    def fake(cmd, timeout):
        site = int(cmd[0].rsplit("-",1)[1])
        q = parse_qs(cmd[-1].split("?",1)[1])
        offset = int(q.get("continue",["0"])[0])
        last = min(offset+int(q["limit"][0]),args.services)
        with lock:
            counters["calls"]+=1
            counters["active"]+=1
            counters["peak"]=max(counters["peak"],counters["active"])
        try:
            time.sleep(.001)
            items = []
            for n in range(offset, last):
                uid = f"site{site}-item{n}"
                name = f"sku-{n:04d}"
                if "/services?" in cmd[-1]:
                    items.append(dict(metadata=dict(name=name,namespace="shop",uid=uid,
                                      labels={"scope":"fixture"}),spec=dict(selector={"app":name})))
                else:
                    ready = True
                    if site%20==1 and n==2:
                        ready=False
                    elif site%20==2 and n==1:
                        ready=None
                    items.append(dict(metadata=dict(namespace="shop",
                                      labels={"kubernetes.io/service-name":name},
                                      ownerReferences=[dict(kind="Service",uid=uid)]),
                                      endpoints=[dict(conditions=dict(ready=ready),addresses=["192.0.2.1"])]))
            return {"items":items,"metadata":{"continue":str(last) if last<args.services else ""}}
        finally:
            with lock:
                counters["active"]-=1

    test=argparse.Namespace(cmd="scan", inventory=inventory, workers=args.workers, stop_after=0,
                            out=args.out/"synthetic")
    start = time.monotonic()
    with patch.object(fleet,"contexts",return_value=serving), patch.object(fleet,"kubectl",fake):
        code=fleet.dispatch(test)
    seconds=round(time.monotonic()-start,3)
    report=json.loads((test.out/"fleet.json").read_text())
    report["synthetic"]=True
    (test.out/"fleet.json").write_text(json.dumps(report,separators=(",",":")))
    (test.out/"index.html").write_text(fleet.fleet_report.render(report))
    assert code==2 and len(report["sites"])==args.clusters
    for i,site in enumerate(report["sites"]):
        assert len(site["rows"])==args.services
        assert site["status"]=={1:"fail",2:"unknown"}.get(i%20,"pass")
    assert counters["peak"]<=args.workers and counters["calls"]==args.clusters*2*((args.services+199)//200)
    summary=dict(mode="synthetic API pages, no live clusters",clusters=args.clusters,
                 servicesPerCluster=args.services,signals=args.clusters*args.services,
                 pageCalls=counters["calls"],observedPeak=counters["peak"],seconds=seconds,
                 platform=sys.platform,peakRSS=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                 verdicts=dict(fleet.Counter(s["status"] for s in report["sites"])))
    fleet.write(args.out/"benchmark.json",summary)
    print(summary)


if __name__=="__main__":
    main()
