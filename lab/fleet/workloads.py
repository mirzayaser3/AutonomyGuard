"""One disposable three-node Kind cluster with 200 independently served HTTP responses."""
import hashlib
import json
import os
import secrets
import signal
import subprocess as sp
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT / "scripts"))
import fleet

NS = "ag-lab-workloads"
IMAGE = "busybox:1.37.0"
CHART = ROOT / "dist/autonomyguard-1.0.1.tgz"
N = 200
CHECK = """
import concurrent.futures
import time
import urllib.request
def read(n):
    name = f"workload-{n:03d}"
    for i in range(10):
        try:
            with urllib.request.urlopen("http://" + name + ":8080/readyz",timeout=3) as r:
                if r.status == 200 and r.read(128).strip() == name.encode():
                    return True
        except OSError:
            pass
        time.sleep(2)
    return False
with concurrent.futures.ThreadPoolExecutor(8) as pool:
    passed = sum(pool.map(read,range(200)))
print(passed, "distinct HTTP responses verified", flush=True)
if passed != 200:
    raise SystemExit(1)
"""


def items(i):
    name = f"workload-{i:03d}"
    labels = {"tier":"fixture","app":name}
    container = dict(name="web", image=IMAGE, imagePullPolicy="Never",
                     command=["sh","-ec",f"echo {name} > /tmp/readyz; exec httpd -f -p 8080 -h /tmp"],
                     ports=[dict(containerPort=8080)],
                     readinessProbe=dict(httpGet=dict(path="/readyz",port=8080),periodSeconds=10),
                     resources=dict(requests=dict(cpu="1m",memory="2Mi"),limits=dict(memory="16Mi")),
                     securityContext=dict(readOnlyRootFilesystem=True,runAsNonRoot=True,
                         runAsUser=10001,allowPrivilegeEscalation=False,capabilities={"drop":["ALL"]}),
                     volumeMounts=[dict(name="web",mountPath="/tmp")])
    pod = dict(automountServiceAccountToken=False,enableServiceLinks=False,terminationGracePeriodSeconds=1,
               securityContext=dict(fsGroup=10001,seccompProfile=dict(type="RuntimeDefault")),
               containers=[container],volumes=[dict(name="web",emptyDir={"sizeLimit":"1Mi"})])
    return [
        dict(apiVersion="apps/v1",kind="Deployment",metadata=dict(name=name,labels=labels),
             spec=dict(replicas=1,selector=dict(matchLabels=labels),
                       template=dict(metadata=dict(labels=labels),spec=pod))),
        dict(apiVersion="v1",kind="Service",metadata=dict(name=name,labels=labels),
             spec=dict(selector=labels,ports=[dict(name="http",port=8080,targetPort=8080)]))]


def call(*args, data=None, timeout=360):
    return sp.run(args, input=data, text=True, stdout=sp.PIPE, check=True, timeout=timeout).stdout.strip()


def exercise(tmp):
    config = tmp/"config"
    os.environ["KUBECONFIG"] = str(config)
    name = "ag-many-" + secrets.token_hex(5)
    ctx = "kind-" + name
    kube = ["kubectl","--context="+ctx,"-n",NS]
    spec = tmp / "kind.yaml"
    spec.write_text("kind: Cluster\napiVersion: kind.x-k8s.io/v1alpha4\nnodes:\n- role: control-plane\n- role: worker\n- role: worker\n")
    if name in call("kind","get","clusters").split():
        raise RuntimeError("Unexpected cluster collision")
    try:
        call("kind","create","cluster","--name",name,"--image","kindest/node:v1.35.0",
             "--config",str(spec),"--kubeconfig",str(config),"--wait","180s")
        call("docker","pull",IMAGE)
        call("kind","load","docker-image",IMAGE,"--name",name)
        call("helm","install","guard",str(CHART),"--kube-context",ctx,"-n",NS,"--create-namespace",
             "--wait","--timeout","4m","--set","persistence.enabled=false")
        print("Creating 200 Deployments and 200 Services",flush=True)
        for start in range(0,N,25):
            batch=[obj for i in range(start,start+25) for obj in items(i)]
            call(*kube,"create","-f","-",data=json.dumps(dict(apiVersion="v1",kind="List",items=batch)))
        call(*kube,"wait","--for=condition=available","deployment","-l","tier=fixture",
             "--timeout=480s",timeout=510)
        # Reuse the installed lab's Python runtime. No access to user workloads.
        print(call(*kube,"exec","deploy/guard-ag","--","python","-B","-c",CHECK),flush=True)
        inv=tmp/"inventory.json"
        tokens=tmp/"tokens"
        tokens.mkdir()
        (tokens/ctx).write_text(call(*kube,"exec","deploy/guard-ag","--","cat","/data/access-token"))
        cli=[sys.executable,"-B",str(ROOT/"scripts/fleet.py")]
        call(*cli,"init","--match",ctx,"--namespace",NS,"--label","tier=fixture",
             "--minimum",str(N),"--agent-namespace",NS,"--out",inv)
        call(*cli,"scan",inv,"--out",tmp/"scan")
        call(*cli,"plan",inv,"--tokens",tokens,"--out",tmp/"plan")
        path=tmp/"plan/fleet.json"
        plan=json.loads(path.read_text())
        if len(plan["sites"][0]["targets"]) != N:
            raise RuntimeError("Selection count differs")
        print("PASS 200 independently backed Services discovered. Running two status windows.",flush=True)
        call(*cli,"run",inv,"--tokens",tokens,"--plan",path,
             "--approve",fleet.digest(plan),"--out",tmp/"run")
        site=json.loads((tmp/"run/fleet.json").read_text())["sites"][0]
        if len(site["runs"])!=2 or len(site["rows"])!=N or not all(r[1]=="pass" for r in site["rows"]):
            raise RuntimeError("Unexpected observation coverage")
        print("PASS 200 of 200 ready across two 30-second agent batches",flush=True)
    finally:
        call("kind","delete","cluster","--name",name,"--kubeconfig",str(config))


if __name__=="__main__":
    if sys.argv[1:] != ["--create-disposable-kind"]:
        sys.exit("Specify --create-disposable-kind to create and remove one three-node cluster")
    if hashlib.sha256(CHART.read_bytes()).hexdigest() != "ac1f23a0a17fe48534c88dbcbdd9c629d8be57a1418795cc80cf6f03ef4c4979":
        sys.exit("Unexpected Helm archive")
    def stop(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM,stop)
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="ag-many-") as directory:
        exercise(Path(directory))
