"""Install one console and collect from two disposable Kind clusters."""
import base64
import contextlib
import http.client
import json
import os
from pathlib import Path
import signal
import subprocess as sp
import sys
import tempfile
import time

from verify import cluster, cmd, NS, ROOT
sys.path.insert(0, str(ROOT / "scripts"))
import console


def verify(home):
    tokens = home / "tokens"
    tokens.mkdir()
    configs = [home / ("site-" + str(i)) for i in range(2)]
    os.environ["KUBECONFIG"] = os.pathsep.join(map(str, configs))
    with contextlib.ExitStack() as stack:
        contexts = [stack.enter_context(cluster(path, tokens)) for path in configs]
        for ctx in contexts:
            k = ["kubectl", "--context="+ctx, "-n", NS]
            cmd(*k, "create", "deployment", "checkout", "--image=registry.k8s.io/pause:3.10")
            cmd(*k, "expose", "deployment", "checkout", "--port=80")
            cmd(*k, "rollout", "status", "deployment/checkout", "--timeout=150s")
        # Use the same entry point as the one-command install. The release has no service account token.
        hub = contexts[0]
        base = [sys.executable, "-B", str(ROOT / "scripts/console.py"), "--match", "kind-ag-fleet-*",
                "--namespace", NS, "--hub-context", hub, "--services", "--once"]
        cmd(*base, "--install", timeout=600)
        print("PASS one-command Helm install and upload", flush=True)
        k = ["kubectl", "--context="+hub, "-n", "autonomyguard"]
        secret = json.loads(cmd(*k, "get", "secret", "ag-console-keys", "-o", "json"))
        viewer = base64.b64decode(secret["data"]["viewer"]).decode()
        def verify_inventory(expected):
            with sp.Popen([*k, "port-forward", "svc/ag-console", "18765:8080"],
                          stdout=sp.DEVNULL,stderr=sp.DEVNULL) as pf:
                try:
                    for _ in range(25):
                        try:
                            c = http.client.HTTPConnection("127.0.0.1",18765,timeout=4)
                            c.request("GET", "/api/inventory", headers={"Authorization":"Bearer "+viewer})
                            res = c.getresponse()
                            assert res.status==200
                            doc = json.loads(res.read())
                            assert {s["name"] for s in doc["sites"]}==set(contexts)
                            for site in doc["sites"]:
                                assert not site["error"]
                                checks = {(r[1], r[2]):r[4] for r in site["rows"]}
                                assert checks[("Deployment","checkout")]==expected[site["name"]]
                                assert ("Service","checkout") in checks
                            return
                        except OSError:
                            time.sleep(1)
                        finally:
                            c.close()
                    raise RuntimeError("No console response")
                finally:
                    pf.terminate()
        expected = dict.fromkeys(contexts,"ready")
        verify_inventory(expected)
        cmd(*k,"rollout","restart","deployment/ag-console")
        cmd(*k,"rollout","status","deployment/ag-console","--timeout=180s")
        verify_inventory(expected)
        print("PASS both clusters, matching app names and retained inventory after restart",flush=True)
        remote = ["kubectl","--context="+contexts[1],"-n",NS]
        cmd(*remote,"scale","deployment/checkout","--replicas=0")
        time.sleep(5)
        cmd(*base)
        expected[contexts[1]] = "unknown"
        verify_inventory(expected)
        print("PASS second scan distinguishes a scaled-down deployment on one cluster",flush=True)


if __name__ == "__main__":
    if sys.argv[1:] != ["--create-disposable-kind"]:
        sys.exit("Specify --create-disposable-kind to create and delete two lab clusters")
    def stop(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM,stop)
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="ag-console-") as directory:
        verify(Path(directory))
