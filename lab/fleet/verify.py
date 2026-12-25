"""Integration check. Owns only the two randomly named clusters it creates."""
import contextlib
import hashlib
import json
import os
import secrets
import signal
import subprocess as sp
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import fleet

CHART = ROOT / "dist/autonomyguard-1.0.1.tgz"
NS = "ag-lab-fleet"


def cmd(*args, data=None, timeout=300):
    return sp.run(args, text=True, input=data, stdout=sp.PIPE, check=True, timeout=timeout).stdout.strip()


@contextlib.contextmanager
def cluster(config, tokens):
    name = "ag-fleet-" + secrets.token_hex(5)
    ctx = "kind-" + name
    kube = ["kubectl", "--context=" + ctx, "--kubeconfig", str(config), "-n", NS]
    if name in cmd("kind", "get", "clusters").split():
        raise RuntimeError("Unexpected cluster collision")
    try:
        print("Creating", name, flush=True)
        cmd("kind", "create", "cluster", "--name", name, "--kubeconfig", str(config),
            "--image", "kindest/node:v1.35.0", "--wait", "180s", timeout=420)
        cmd("helm", "install", "guard", str(CHART), "--kubeconfig", str(config),
            "--kube-context", ctx, "-n", NS, "--create-namespace", "--wait", "--timeout", "4m",
            "--set", "persistence.enabled=false", "--set", "inventory.httpPaths={/readyz}")
        raw = cmd(*kube, "exec", "deploy/guard-ag", "--", "cat", "/data/access-token")
        (tokens / ctx).write_text(raw)
        selector = json.loads(cmd(*kube, "get", "svc", "guard-ag", "-o", "json"))["spec"]["selector"]
        services = [dict(apiVersion="v1", kind="Service",
            metadata=dict(name=f"route-{i:03d}", labels={"test":"yes", "probe": "yes" if i == 0 else "no"}),
            spec=dict(selector=selector, ports=[dict(name="http", port=8080, targetPort=8080)]))
            for i in range(201)]
        cmd(*kube, "create", "-f", "-", data=json.dumps(dict(apiVersion="v1", kind="List", items=services)))
        yield ctx
    finally:
        print("Deleting", name, flush=True)
        cmd("kind", "delete", "cluster", "--name", name, "--kubeconfig", str(config))


def verify(home):
    tokens = home / "tokens"
    tokens.mkdir()
    configs = [home / f"cluster-{i}" for i in range(2)]
    os.environ["KUBECONFIG"] = os.pathsep.join(map(str, configs))
    with contextlib.ExitStack() as stack:
        contexts = [stack.enter_context(cluster(path, tokens)) for path in configs]
        inventory = home / "inventory.json"
        def invoke(*args, out, soft=False):
            p = sp.run([sys.executable, "-B", str(ROOT / "scripts/fleet.py"), *args, "--out", out],
                       timeout=380)
            if p.returncode and not soft:
                if (out / "fleet.json").exists():
                    print([(s["id"], s.get("error")) for s in json.loads(
                        (out / "fleet.json").read_text())["sites"]])
                raise RuntimeError("Fleet command failed: " + args[0])
            return p.returncode
        base = ["init", "--match", "kind-ag-fleet-*", "--namespace", NS, "--agent-namespace", NS]
        invoke(*base, "--label", "test=yes", "--minimum", "201", out=inventory)
        assert sorted(contexts) == sorted(s["context"] for s in json.loads(inventory.read_text())["sites"])
        for i in range(15):
            out = home / f"scan-{i}"
            if not invoke("scan", inventory, out=out, soft=True):
                break
            time.sleep(4)
        report = json.loads((out / "fleet.json").read_text())
        assert report["exit"] == 0 and len(report["sites"]) == 2 and all(
            len(s["rows"]) == 201 for s in report["sites"]), [(s["id"], s.get("error")) for s in report["sites"]]
        print("PASS 402 ready Service aliases across two independent Kind clusters", flush=True)
        probes = home / "one-per-cluster.json"
        invoke(*base, "--label", "probe=yes", out=probes)
        plan = home / "plan"
        invoke("plan", probes, "--tokens", tokens, "--http-path", "/readyz", out=plan)
        approved = fleet.digest(json.loads((plan / "fleet.json").read_text()))
        invoke("run", probes, "--plan", plan / "fleet.json", "--tokens", tokens,
               "--approve", approved, out=home / "observe")
        result = json.loads((home / "observe" / "fleet.json").read_text())
        assert len(result["sites"]) == 2 and all(
            s["rows"] == [[NS + "/route-000", "pass"]] for s in result["sites"])
        print("PASS reviewed 30-second HTTP observations on two installations", flush=True)
        # The selection profile contains the same stable namespace/kind/name on both sites.
        profile = "selection-" + fleet.digest(["http", "/readyz", 30, [NS + "/Service/route-000"]])[:16]
        invoke("collect", probes, "--tokens", tokens, "--profile", profile, out=home / "compare")
        print("PASS comparable evidence from two agents", flush=True)


if __name__ == "__main__":
    if sys.argv[1:] != ["--create-disposable-kind"]:
        sys.exit("Specify --create-disposable-kind to start and clean up two clusters")
    if hashlib.sha256(CHART.read_bytes()).hexdigest() != "ac1f23a0a17fe48534c88dbcbdd9c629d8be57a1418795cc80cf6f03ef4c4979":
        sys.exit("Unexpected Helm archive")
    def stop(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="ag-fleet-") as directory:
        verify(Path(directory))
