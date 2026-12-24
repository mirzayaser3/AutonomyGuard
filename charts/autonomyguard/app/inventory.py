"""Namespaced metadata inventory. Do not retain environment values or API responses."""

import json
import re
import ssl
import urllib.parse
import urllib.request
from pathlib import Path

from engine import now

SA = Path("/var/run/secrets/kubernetes.io/serviceaccount")


def targets(item):
    spec = item["spec"]
    if item["kind"] == "CronJob":
        spec = spec["jobTemplate"]["spec"]
    pod = spec["template"]["spec"]
    found = set()

    def add(kind, name):
        if name:
            found.add((kind, str(name)[:255]))

    add("Service account", pod.get("serviceAccountName", "default"))
    for entry in pod.get("imagePullSecrets", []):
        add("Secret reference", entry.get("name"))
    for vol in pod.get("volumes", []):
        add("Secret reference", vol.get("secret", {}).get("secretName"))
        add("ConfigMap", vol.get("configMap", {}).get("name"))
        add("Volume claim", vol.get("persistentVolumeClaim", {}).get("claimName"))
        add("CSI driver", vol.get("csi", {}).get("driver"))
        for ref in vol.get("projected", {}).get("sources", []):
            for key, kind in [
                ("secret", "Secret reference"),
                ("configMap", "ConfigMap"),
            ]:
                add(kind, ref.get(key, {}).get("name"))
    for c in pod.get("initContainers", []) + pod.get("containers", []):
        image = c.get("image", "")
        head = image.split("/")[0]
        registry = (
            head
            if "/" in image and ("." in head or ":" in head or head == "localhost")
            else "docker.io"
        )
        add("Image registry", registry)
        for e in c.get("env", []):
            value = e.get("valueFrom", {})
            add("Secret reference", value.get("secretKeyRef", {}).get("name"))
            add("ConfigMap", value.get("configMapKeyRef", {}).get("name"))
            if re.match(r"^https?://", e.get("value", "")):
                try:
                    host = urllib.parse.urlsplit(e["value"]).hostname
                    if host and re.fullmatch(r"[a-z0-9.-]+", host):
                        add("Declared host", host)
                except ValueError:
                    pass
        for e in c.get("envFrom", []):
            add("Secret reference", e.get("secretRef", {}).get("name"))
            add("ConfigMap", e.get("configMapRef", {}).get("name"))
    return [{"kind": a, "name": b} for a, b in sorted(found)]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(path):
    ctx = ssl.create_default_context(cafile=str(SA / "ca.crt"))
    req = urllib.request.Request(
        "https://kubernetes.default.svc" + path,
        headers={"Authorization": "Bearer " + (SA / "token").read_text().strip()},
    )
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        NoRedirect(),
        urllib.request.HTTPSHandler(context=ctx),
    )
    with opener.open(req, timeout=4) as res:
        data = res.read(16 * 1024 * 1024 + 1)
        if len(data) > 16 * 1024 * 1024:
            raise ValueError("inventory page too large")
        return json.loads(data)


def discover(namespace=None, reader=fetch):
    info = dict(
        scanned=now(),
        namespace=namespace,
        workloads=[],
        policies=[],
        errors=[],
        state="disabled",
    )
    if not namespace:
        return info
    if not re.fullmatch(r"[a-z0-9][-a-z0-9]{0,62}", namespace):
        raise ValueError("invalid scope")
    for group, kind in [
        ("apps", "deployments"),
        ("apps", "statefulsets"),
        ("apps", "daemonsets"),
        ("batch", "cronjobs"),
        ("networking.k8s.io", "networkpolicies"),
    ]:
        try:
            path = f"/apis/{group}/v1/namespaces/{namespace}/{kind}?limit=100"
            token = ""
            for _ in range(10):
                page = reader(path + "&continue=" + urllib.parse.quote(token, safe=""))
                for item in page["items"]:
                    item.setdefault(
                        "kind",
                        {
                            "deployments": "Deployment",
                            "statefulsets": "StatefulSet",
                            "daemonsets": "DaemonSet",
                            "cronjobs": "CronJob",
                            "networkpolicies": "NetworkPolicy",
                        }[kind],
                    )
                    name = item["metadata"]["name"]
                    if kind == "networkpolicies":
                        spec = item["spec"]
                        info["policies"].append(
                            dict(name=name, types=spec.get("policyTypes", []))
                        )
                    else:
                        info["workloads"].append(
                            dict(name=name, kind=item["kind"], targets=targets(item))
                        )
                token = page.get("metadata", {}).get("continue", "")
                if not token:
                    break
            if token:
                info["errors"].append(kind + " inventory truncated")
        except Exception as ex:
            info["errors"].append(kind + " · " + type(ex).__name__)
    info["workloads"].sort(key=lambda w: (w["name"], w["kind"]))
    info["state"] = "partial" if info["errors"] else "ready"
    return info
