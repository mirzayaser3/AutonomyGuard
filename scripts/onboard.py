#!/usr/bin/env python3
"""Review and install fresh AutonomyGuard releases in explicit contexts. Never upgrade or delete."""
import argparse
import hashlib
import json
import os
import signal
import subprocess as sp
import sys
import tempfile
from pathlib import Path

import fleet

SHA = "ac1f23a0a17fe48534c88dbcbdd9c629d8be57a1418795cc80cf6f03ef4c4979"
CHART = Path(__file__).resolve().parents[1] / "dist/autonomyguard-1.0.1.tgz"


def settings(config, secret, paths, image):
    fleet.need(config["agentService"] == "guard-ag", "Installer supports the guard release only")
    fleet.need(fleet.string(secret, fleet.DNS), "Choose an existing keys Secret")
    fleet.need(isinstance(paths, list) and len(paths) <= 16 and all(
        fleet.string(p, r"/[A-Za-z0-9_/-]{0,119}") and "//" not in p for p in paths),
        "Use approved absolute GET paths")
    fleet.need(image == "" or fleet.string(image, r"sha256:[a-f0-9]{64}"), "Invalid image digest")
    return dict(existingSecret=secret, image={"digest":image},
                inventory={"namespaces":config["namespaces"], "httpPaths":paths},
                persistence={"enabled":True, "retain":True},
                relay={"enabled":False}, fixture={"enabled":False})


def execute(args):
    config = json.loads(args.inventory.read_text())
    sites = fleet.selection(config, fleet.contexts())
    chart = CHART.read_bytes()
    fleet.need(hashlib.sha256(chart).hexdigest() == SHA, "Chart integrity mismatch")
    ns = config["agentNamespace"]
    if args.action == "plan":
        options = settings(config, args.secret, args.http_path, args.image_digest)
        plan = dict(action="install-guard-1.0.1", created=fleet.now(), inventory=fleet.digest(config),
                    chart=SHA, namespace=ns, contexts=[s["context"] for s in sites], values=options)
        fleet.write(args.out, json.dumps(plan, indent=2))
        print("Review the installation plan", args.out, "and use --approve", fleet.digest(plan))
        return 0
    plan = json.loads(args.plan.read_text())
    fleet.need(1 <= args.workers <= 8 and fleet.digest(plan) == args.approve
               and plan["action"] == "install-guard-1.0.1" and plan["chart"] == SHA
               and plan["inventory"] == fleet.digest(config) and plan["namespace"] == ns
               and plan["contexts"] == [s["context"] for s in sites]
               and 0 <= fleet.age(plan["created"]) <= 3600, "Invalid or expired rollout plan")
    v = plan["values"]
    options = settings(config, v["existingSecret"], v["inventory"]["httpPaths"], v["image"]["digest"])
    fleet.need(v == options, "Unexpected Helm values")
    args.out.mkdir(mode=0o700,parents=True,exist_ok=False)
    detail = args.out / "sites"
    detail.mkdir(mode=0o700)
    fleet.write(args.plan.with_name(".used-" + args.approve), dict(started=fleet.now()))
    with tempfile.TemporaryDirectory(prefix="ag-rollout-") as directory:
        archive = Path(directory) / CHART.name
        archive.write_bytes(chart)

        def install(site):
            values = dict(options, clusterName=site["id"])
            cmd = ["helm","install","guard",str(archive),"--kube-context",site["context"],
                   "--namespace",ns,"--atomic","--timeout","5m","--wait","-f","-"]
            result = sp.run(cmd,input=json.dumps(values),text=True,
                            stdout=sp.DEVNULL,stderr=sp.DEVNULL,timeout=650)
            fleet.need(result.returncode == 0, "Install failed. Inspect release, storage and dependencies.")
            return dict(rows=[["guard","pass"]])

        # An error closes admission. Already running installations finish normally.
        items = fleet.execute(sites,install,args.workers,1,detail,canary=True)
    fleet.write(args.out/"rollout.json",dict(approvedPlan=args.approve,finished=fleet.now(),sites=items))
    code = fleet.verdict(items)
    print(dict(fleet.Counter(i["status"] for i in items)), args.out/"rollout.json")
    return 2 if fleet.STOP.is_set() else code


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action",required=True)
    for name in ("plan","install"):
        p = sub.add_parser(name)
        p.add_argument("inventory",type=Path)
        p.add_argument("--out",required=True,type=Path)
        if name == "plan":
            p.add_argument("--secret",required=True)
            p.add_argument("--http-path",action="append",default=[])
            p.add_argument("--image-digest",default="")
        else:
            p.add_argument("--plan",required=True,type=Path)
            p.add_argument("--approve",required=True)
            p.add_argument("--workers",type=int,default=3)
    for sig in (signal.SIGINT,signal.SIGTERM):
        signal.signal(sig, lambda *_: fleet.STOP.set())
    try:
        return execute(parser.parse_args())
    except fleet.Problem as e:
        print(e,file=sys.stderr)
    except (OSError,ValueError,TypeError,KeyError,sp.SubprocessError) as e:
        print("Check inventory, plan, credentials and output location.",type(e).__name__,file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
