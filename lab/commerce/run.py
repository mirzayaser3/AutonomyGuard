"""One disposable cluster, no external context, namespace or target arguments."""
import hashlib
import json
import os
import re
import secrets
import signal
import subprocess as sp
import sys
import tempfile
import time
from pathlib import Path
from contextlib import contextmanager

from stack import CASES, IMAGE, NS, objects, values

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import guard

CHART = ROOT / "dist/autonomyguard-1.0.1.tgz"
DIGEST = "ac1f23a0a17fe48534c88dbcbdd9c629d8be57a1418795cc80cf6f03ef4c4979"


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def command(*args, data=None, timeout=300, quiet=False):
    p = sp.run(args, input=data, text=True, stdout=sp.PIPE, stderr=sp.PIPE, timeout=timeout)
    if p.returncode:
        # Never log the body of a Secret or an exec response.
        raise RuntimeError(f"{args[0]} failed" + ("" if quiet else " " + p.stderr[-1200:]))
    return p.stdout.strip()


@contextmanager
def forward(k):
    with sp.Popen([*k, "port-forward", "--address=127.0.0.1", "svc/guard-ag", ":8080"],
                  text=True, stdout=sp.PIPE, stderr=sp.DEVNULL) as p:
        try:
            import select
            require(select.select([p.stdout], [], [], 30)[0], "Port forward timed out")
            match = re.search(r"127\.0\.0\.1:(\d+)", p.stdout.readline())
            require(match, "Port forward failed")
            yield int(match[1])
        finally:
            p.terminate()
            try:
                p.wait(8)
            except sp.TimeoutExpired:
                p.kill()


def check(doc, name):
    r = doc["report"]
    rows = [s for s in r["samples"] if s["phase"] == "isolated"]
    require(doc["verified"] and r["phase"] == "complete", f"{name}: {r['message']}")
    require(len(rows) >= 3 and rows[-1]["elapsed"] >= 12 and
            all(s["witness"].get("status") == 503 for s in rows), "Outage not witnessed")
    fails = CASES[name][-1]
    require(all(s["checks"][0]["status"] == (503 if fails else 200) and
                s["checks"][0]["ok"] is (not fails) and
                all(x["ok"] for x in s["checks"][1:]) for s in rows),
            "Unexpected user impact")
    require(r["status"] == ("fail" if fails else "pass") and
            r["latest"]["phase"] == "recovery" and r["latest"]["witness"]["ok"]
            and all(c["ok"] for c in r["latest"]["checks"]), "Recovery unconfirmed")
    result = dict(dependency=name, samples=len(rows), outcome=r["status"], recovered=True,
                  checks=[{k: row[k] for k in ("name", "lastHealthy", "firstFailure", "outcome")}
                          for row in r["results"]])
    print(json.dumps(result), flush=True)
    return result


def exercise(k, port, name, uid):
    require(name in CASES, "Unknown lab dependency")
    ident = guard.api(port, "runs", {"profile": "shop-" + name})["id"]
    deadline = time.monotonic() + 430
    down = False

    def scale(n):
        live = command(*k, "get", "deployment", name, "-o", "jsonpath={.metadata.uid}")
        require(uid and live == uid, "Lab Deployment changed")
        command(*k, "scale", "deployment", name, f"--replicas={n}", "--timeout=15s")

    try:
        while time.monotonic() < deadline:
            state = guard.api(port, "runs/" + ident)["report"]
            if state["status"] != "running":
                if state["phase"] != "complete":
                    raise RuntimeError(name + " " + state["message"])
                return check(guard.api(port, "runs/" + ident + "/evidence"), name)
            if state["phase"] == "await_isolation" and not down:
                down = True
                scale(0)
            elif state["phase"] == "await_recovery" and down:
                scale(1)
                down = False
            time.sleep(0.5)
        raise TimeoutError("Lab deadline exceeded")
    finally:
        if down:
            scale(1)


def run(home, cluster, dest):
    config = str(home / "config")
    context = "kind-" + cluster
    os.environ["KUBECONFIG"] = config
    k = ["kubectl", "--kubeconfig", config, "--context", context, "-n", NS]
    helm = ["--kubeconfig", config, "--kube-context", context, "-n", NS]
    require(cluster not in command("kind", "get", "clusters").split(), "Name already in use")
    print("Creating disposable cluster", cluster, flush=True)
    try:
        command("kind", "create", "cluster", "--name", cluster, "--kubeconfig", config,
                "--image", "kindest/node:v1.35.0", "--wait", "180s", timeout=420)
        require(command("kubectl", "--kubeconfig", config, "config", "current-context") == context,
                "Unexpected kubeconfig")
        command(*k, "create", "namespace", NS)
        image = "ag-shop:" + cluster
        command("docker", "build", "--tag", image, str(ROOT / "lab/commerce"))
        try:
            command("kind", "load", "docker-image", image, "--name", cluster)
        finally:
            command("docker", "image", "rm", image)
        items = list(objects())
        for obj in items:
            if obj["kind"] == "Deployment":
                container = obj["spec"]["template"]["spec"]["containers"][0]
                if container["image"] == IMAGE:
                    container["image"] = image
        command(*k, "create", "-f", "-", data=json.dumps(dict(
            apiVersion="v1", kind="List", items=items)), quiet=True)
        args = home / "values.json"
        args.write_text(json.dumps(values()))
        print("Installing Helm chart 1.0.1 and waiting for shop services", flush=True)
        command("helm", "install", "guard", str(CHART), *helm, "-f", str(args), "--wait",
                "--timeout", "5m", timeout=330)
        command(*k, "wait", "--for=condition=available", "--timeout=360s", "deploy", "--all", timeout=390)
        # Helm waits for the Deployment, while Service routing and DNS converge separately.
        command(*k, "wait", "endpointslice", "-l", "kubernetes.io/service-name=guard-ag",
                "--for=jsonpath={.endpoints[0].conditions.ready}=true", "--timeout=60s")
        for attempt in range(3):
            try:
                command("helm", "test", "guard", *helm, "--timeout", "90s")
                break
            except RuntimeError:
                print(command(*k, "logs", "guard-ag-test", "--tail=12"), flush=True)
                if attempt == 2:
                    raise
                time.sleep(5)
        os.environ["AG_TOKEN"] = command(*k, "exec", "deploy/guard-ag", "--", "cat",
                                        "/data/access-token", quiet=True)
        with forward(k) as port:
            # Exercise visibility of real Service objects across multiple API pages.
            limit = time.monotonic() + 90
            while True:
                doc = guard.api(port, "resources/refresh")
                routes = [x for x in doc["items"] if x["kind"] == "Service"
                          and x["labels"].get("lab-group") == "scale"]
                if doc["state"] == "ready" and len(routes) == 200 and all(x["ok"] for x in routes):
                    break
                require(time.monotonic() < limit, "Expected 200 ready test routes")
                time.sleep(4)
            print("Verified 200 Service aliases pointing to one storefront", flush=True)
            data = {"readyServiceAliases": len(routes), "drills": []}
            for name in CASES:
                uid = command(*k, "get", "deployment", name, "-o", "jsonpath={.metadata.uid}")
                print("Starting", name, flush=True)
                data["drills"].append(exercise(k, port, name, uid))
                dest.write_text(json.dumps(data, indent=2) + "\n")
    except Exception:
        if Path(config).exists():
            print(command(*k, "get", "pods", "--request-timeout=10s"), flush=True)
        raise
    finally:
        os.environ.pop("AG_TOKEN", None)
        print("Deleting disposable cluster", cluster, flush=True)
        command("kind", "delete", "cluster", "--name", cluster, "--kubeconfig", config)


if __name__ == "__main__":
    if sys.argv[1:] != ["--create-disposable-kind"]:
        sys.exit("Run with --create-disposable-kind to create, test and delete a fresh lab.")
    require(hashlib.sha256(CHART.read_bytes()).hexdigest() == DIGEST, "Wrong release package")
    def stop(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    os.umask(0o077)
    name = "ag-shop-" + secrets.token_hex(5)
    with tempfile.TemporaryDirectory(prefix="ag-kind-") as directory:
        run(Path(directory), name, Path.cwd() / (name + ".json"))
